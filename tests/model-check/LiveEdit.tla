---------------------------- MODULE LiveEdit ----------------------------
EXTENDS Naturals

\* One open document, one working preview. Each edit has distinct text.
\* The numbers label edits in typing order. Studio compares opaque revisions
\* for equality. Zero denotes the initial page or an empty work slot.
CONSTANTS MaxEdits, Invalid, Mutation
ASSUME /\ MaxEdits \in Nat \ {0}
       /\ Invalid \in 0..MaxEdits
       /\ Mutation \in {"none", "replaceDraft", "dropBuild", "lateFrame", "publishInvalid",
                        "falseConflict", "lastLost"}

\* `unconfirmed` holds the texts of writes whose answer was lost. Any of them
\* may stand on disk. A write and its If-Match name the draft's base, `saved`.
VARIABLES typed, draft, writing, disk, saved, unconfirmed, conflict,
          pending, building, completed, published, requested, loading, obsolete, shown

editor == <<typed, draft, writing, disk, saved, unconfirmed, conflict>>
builder == <<pending, building, completed>>
preview == <<published, requested, loading, obsolete, shown>>
vars == <<editor, builder, preview>>

Init ==
    /\ typed = 0 /\ draft = 0 /\ writing = 0 /\ disk = 0 /\ saved = 0
    /\ unconfirmed = {} /\ conflict = FALSE
    /\ pending = FALSE /\ building = 0 /\ completed = 0
    /\ published = 0 /\ requested = 0 /\ loading = 0 /\ obsolete = 0 /\ shown = 0

\* Document.edit can run while writeDocument awaits its response.
Edit ==
    /\ typed < MaxEdits
    /\ typed' = typed + 1
    /\ draft' = typed + 1
    /\ UNCHANGED <<writing, disk, saved, unconfirmed, conflict, builder, preview>>

\* A save after a lost answer either resends that write or sends a newer draft.
Save ==
    /\ writing = 0 /\ ~conflict /\ draft # saved
    /\ writing' = draft
    /\ UNCHANGED <<typed, draft, disk, saved, unconfirmed, conflict, builder, preview>>

\* A build can finish before the editor receives the HTTP response.
Commit ==
    /\ writing # 0 /\ disk = saved
    /\ disk' = writing
    /\ pending' = (Mutation # "dropBuild" \/ building = 0)
    /\ UNCHANGED <<typed, draft, writing, saved, unconfirmed, conflict, building, completed, preview>>

\* Whether a version on disk holds the author's own text. Every text on disk
\* is one, because the author is the only writer.
Own(text) == text = draft \/ (Mutation # "falseConflict" /\ text \in unconfirmed)

\* A version that holds the author's text becomes the draft's base. Any
\* other is a conflict, which stops autosave until the author resolves it.
Reconcile(text) ==
    IF Own(text)
    THEN /\ saved' = text /\ unconfirmed' = {} /\ UNCHANGED conflict
    ELSE /\ conflict' = TRUE /\ UNCHANGED <<saved, unconfirmed>>

\* The gateway has answered: the write committed, or it met a newer file.
\* The disk update can reach the shell even when that answer is lost. A
\* resent write gets its answer, so each text is lost at most once.
LoseResponse ==
    /\ writing # 0 /\ (disk = writing \/ disk # saved) /\ writing \notin unconfirmed
    /\ unconfirmed' = IF Mutation = "lastLost" THEN {writing} ELSE unconfirmed \cup {writing}
    /\ writing' = 0
    /\ UNCHANGED <<typed, draft, disk, saved, conflict, builder, preview>>

\* The request never reached the gateway, as while Studio's server is away.
\* Studio sends the draft again once its server answers.
LoseRequest ==
    /\ writing # 0 /\ disk = saved /\ writing \notin unconfirmed
    /\ unconfirmed' = unconfirmed \cup {writing}
    /\ writing' = 0
    /\ UNCHANGED <<typed, draft, disk, saved, conflict, builder, preview>>

Acknowledge ==
    /\ writing # 0 /\ disk = writing
    /\ saved' = writing
    /\ writing' = 0
    /\ unconfirmed' = {}
    /\ draft' = IF Mutation = "replaceDraft" THEN writing ELSE draft
    /\ UNCHANGED <<typed, disk, conflict, builder, preview>>

\* The gateway refuses a write whose If-Match no longer names the file, and
\* answers with the version on disk.
Refuse ==
    /\ writing # 0 /\ disk # saved /\ disk # writing
    /\ writing' = 0
    /\ Reconcile(disk)
    /\ UNCHANGED <<typed, draft, disk, builder, preview>>

\* The workspace stream reports a revision other than the draft's base, and
\* the editor reads the file.
Reread ==
    /\ writing = 0 /\ ~conflict /\ unconfirmed # {} /\ disk # saved
    /\ Reconcile(disk)
    /\ UNCHANGED <<typed, draft, writing, disk, builder, preview>>

\* Development.request_build coalesces changes while the provider runs.
Build ==
    /\ pending /\ building = 0
    /\ building' = disk
    /\ pending' = FALSE
    /\ UNCHANGED <<editor, completed, preview>>

Finish ==
    /\ building # 0
    /\ completed' = building
    /\ building' = 0
    /\ IF building = Invalid /\ Mutation # "publishInvalid"
       THEN UNCHANGED preview
       ELSE /\ published' = building
            /\ requested' = building
            /\ loading' = 0
            /\ obsolete' = IF loading # 0 THEN loading ELSE obsolete
            /\ UNCHANGED shown
    /\ UNCHANGED <<editor, pending>>

Launch ==
    /\ requested # 0
    /\ loading' = requested
    /\ requested' = 0
    /\ UNCHANGED <<editor, builder, published, obsolete, shown>>

\* Preview.shown checks the frame key. Skipping that check lets a late
\* signal reveal the replacement while the replacement is still loading.
Ready ==
    /\ loading # 0
    /\ shown' = loading
    /\ loading' = 0
    /\ UNCHANGED <<editor, builder, published, requested, obsolete>>

Late ==
    /\ obsolete # 0
    /\ shown' = IF Mutation = "lateFrame" /\ loading # 0 THEN loading ELSE shown
    /\ obsolete' = 0
    /\ UNCHANGED <<editor, builder, published, requested, loading>>

Work == Save \/ Commit \/ LoseResponse \/ LoseRequest \/ Acknowledge \/ Refuse \/ Reread
        \/ Build \/ Finish \/ Launch \/ Ready \/ Late
Next == Edit \/ Work
Spec == Init /\ [][Next]_vars /\ WF_vars(Work)

TypeOK ==
    /\ pending \in BOOLEAN /\ conflict \in BOOLEAN /\ unconfirmed \subseteq 1..typed
    /\ {draft, writing, disk, saved, building, completed, published, requested, loading, obsolete, shown}
        \subseteq 0..typed
    /\ typed \in 0..MaxEdits
DraftPreserved == draft = typed
OwnWritesAgree == ~conflict
PublishedValid == Invalid = 0 \/ published # Invalid
CurrentFrameOnly ==
    /\ loading # 0 => (loading = published /\ shown # loading)
    /\ requested = 0 /\ loading = 0 => shown = published

\* With finite edits and responsive services, the last edit settles as a
\* visible page or a failed build with the last publication still visible.
Settled == saved = typed /\ completed = typed /\ shown = published
           /\ (typed = Invalid \/ shown = typed)
Converges == <>[]Settled
==========================================================================
