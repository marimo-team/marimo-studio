---------------------------- MODULE LiveEdit ----------------------------
EXTENDS Naturals

\* One open document, one working preview. Each edit has distinct text.
\* The numbers label edits in typing order. Studio compares opaque revisions
\* for equality. Zero denotes the initial page or an empty work slot.
CONSTANTS MaxEdits, Invalid, Mutation
ASSUME /\ MaxEdits \in Nat \ {0}
       /\ Invalid \in 0..MaxEdits
       /\ Mutation \in {"none", "replaceDraft", "dropBuild", "lateFrame", "publishInvalid", "falseConflict"}

VARIABLES typed, draft, writing, disk, saved, lost,
          pending, building, completed, published, requested, loading, obsolete, shown

editor == <<typed, draft, writing, disk, saved, lost>>
builder == <<pending, building, completed>>
preview == <<published, requested, loading, obsolete, shown>>
vars == <<editor, builder, preview>>

Init ==
    /\ typed = 0 /\ draft = 0 /\ writing = 0 /\ disk = 0 /\ saved = 0
    /\ lost = FALSE
    /\ pending = FALSE /\ building = 0 /\ completed = 0
    /\ published = 0 /\ requested = 0 /\ loading = 0 /\ obsolete = 0 /\ shown = 0

\* Document.edit can run while writeDocument awaits its response.
Edit ==
    /\ typed < MaxEdits
    /\ typed' = typed + 1
    /\ draft' = typed + 1
    /\ UNCHANGED <<writing, disk, saved, lost, builder, preview>>

Save ==
    /\ writing = 0 /\ draft # saved
    /\ writing' = draft
    /\ UNCHANGED <<typed, draft, disk, saved, lost, builder, preview>>

\* A build can finish before the editor receives the HTTP response.
Commit ==
    /\ writing # 0 /\ disk # writing
    /\ disk' = writing
    /\ pending' = (Mutation # "dropBuild" \/ building = 0)
    /\ UNCHANGED <<typed, draft, writing, saved, lost, building, completed, preview>>

\* The disk update can reach the shell even when the PUT response is lost.
LoseResponse ==
    /\ writing # 0 /\ disk = writing /\ ~lost
    /\ lost' = TRUE
    /\ UNCHANGED <<typed, draft, writing, disk, saved, builder, preview>>

Acknowledge ==
    /\ writing # 0 /\ disk = writing
    /\ (~lost \/ Mutation # "falseConflict" \/ draft = disk)
    /\ lost' = FALSE
    /\ saved' = writing
    /\ writing' = 0
    /\ draft' = IF Mutation = "replaceDraft" THEN writing ELSE draft
    /\ UNCHANGED <<typed, disk, builder, preview>>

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

Work == Save \/ Commit \/ LoseResponse \/ Acknowledge \/ Build \/ Finish \/ Launch \/ Ready \/ Late
Next == Edit \/ Work
Spec == Init /\ [][Next]_vars /\ WF_vars(Work)

TypeOK ==
    /\ pending \in BOOLEAN /\ lost \in BOOLEAN
    /\ {draft, writing, disk, saved, building, completed, published, requested, loading, obsolete, shown}
        \subseteq 0..typed
    /\ typed \in 0..MaxEdits
DraftPreserved == draft = typed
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
