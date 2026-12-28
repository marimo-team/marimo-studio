---------------------------- MODULE LiveEdit ----------------------------
EXTENDS Naturals

\* One open document, one working preview. Each edit has distinct text.
\* The numbers label texts: 1..MaxEdits are the author's edits in typing
\* order, and the texts after them are an agent's writes. Studio compares
\* opaque revisions for equality. Zero denotes the initial page or an empty
\* work slot, and None the base of a draft whose file left the workspace.
\*
\* A second writer, the agent, writes the file or removes it (with `rm`, or
\* `mv` to another path) up to MaxAgent times. The shell lists a document
\* while the workspace stream does, and shows its tab. The editor keeps the
\* author's edits in its undo history.
CONSTANTS MaxEdits, MaxAgent, Invalid, Mutation
ASSUME /\ MaxEdits \in Nat \ {0}
       /\ MaxAgent \in Nat
       /\ Invalid \in 0..MaxEdits
       /\ Mutation \in {"none", "replaceDraft", "dropBuild", "lateFrame", "publishInvalid",
                        "falseConflict", "lastLost", "dropDirtyTab", "resetHistory"}

None == MaxEdits + MaxAgent + 1
Texts == 0..(MaxEdits + MaxAgent)
AgentText(i) == MaxEdits + i

\* `unconfirmed` holds the texts of writes whose answer was lost. Any of them
\* may stand on disk. A write and its If-Match name the draft's base, `saved`.
\* `committed` says the write in flight reached disk. `latest` is the text the
\* author last saw become the draft: their own edit, or a version on disk the
\* editor took while it held no unsaved edits. `undo` counts the author's
\* edits that the editor's history can still undo.
VARIABLES typed, draft, writing, committed, disk, saved, unconfirmed, conflict, latest, undo,
          present, agent, listed, tab,
          pending, building, completed, published, requested, loading, obsolete, shown

editor == <<typed, draft, writing, committed, disk, saved, unconfirmed, conflict, latest, undo>>
files == <<present, agent>>
catalog == <<listed, tab>>
builder == <<pending, building, completed>>
preview == <<published, requested, loading, obsolete, shown>>
vars == <<editor, files, catalog, builder, preview>>

Init ==
    /\ typed = 0 /\ draft = 0 /\ writing = 0 /\ committed = FALSE /\ disk = 0 /\ saved = 0
    /\ unconfirmed = {} /\ conflict = FALSE /\ latest = 0 /\ undo = 0
    /\ present = TRUE /\ agent = 0 /\ listed = TRUE /\ tab = TRUE
    /\ pending = FALSE /\ building = 0 /\ completed = 0
    /\ published = 0 /\ requested = 0 /\ loading = 0 /\ obsolete = 0 /\ shown = 0

\* Document.dirty: the draft may hold edits that are not on disk.
Dirty == draft # saved \/ unconfirmed # {}

\* Document.pending: the shell keeps the document's model, and its tab.
Pending == Dirty \/ conflict \/ writing # 0

\* Document.edit can run while writeDocument awaits its response. The author
\* types in a document whose tab is on screen.
Edit ==
    /\ typed < MaxEdits /\ tab
    /\ typed' = typed + 1
    /\ draft' = typed + 1
    /\ latest' = typed + 1
    /\ undo' = undo + 1
    /\ UNCHANGED <<writing, committed, disk, saved, unconfirmed, conflict, files, catalog,
                   builder, preview>>

\* A save after a lost answer either resends that write or sends a newer draft.
Save ==
    /\ writing = 0 /\ ~conflict /\ draft # saved /\ saved # None
    /\ writing' = draft
    /\ committed' = FALSE
    /\ UNCHANGED <<typed, draft, disk, saved, unconfirmed, conflict, latest, undo, files, catalog,
                   builder, preview>>

\* A build can finish before the editor receives the HTTP response.
Commit ==
    /\ writing # 0 /\ ~committed /\ present /\ disk = saved
    /\ disk' = writing
    /\ committed' = TRUE
    /\ pending' = (Mutation # "dropBuild" \/ building = 0)
    /\ UNCHANGED <<typed, draft, writing, saved, unconfirmed, conflict, latest, undo, files,
                   catalog, building, completed, preview>>

\* Whether a version on disk holds the author's own text. Only the author
\* writes the texts 1..MaxEdits, so a version with one of them is the
\* draft or a write whose answer was lost.
Own(text) == text = draft \/ (Mutation # "falseConflict" /\ text \in unconfirmed)

\* A version that holds the author's text becomes the draft's base. Any
\* other is a conflict, which stops autosave until the author resolves it.
Reconcile(text) ==
    IF Own(text)
    THEN /\ saved' = text /\ unconfirmed' = {} /\ UNCHANGED conflict
    ELSE /\ conflict' = TRUE /\ UNCHANGED <<saved, unconfirmed>>

\* The gateway has answered: the write committed, or it met a newer file or
\* none. The disk update can reach the shell even when that answer is lost.
\* A resent write gets its answer, so each text is lost at most once.
LoseResponse ==
    /\ writing # 0 /\ (committed \/ ~present \/ disk # saved) /\ writing \notin unconfirmed
    /\ unconfirmed' = IF Mutation = "lastLost" THEN {writing} ELSE unconfirmed \cup {writing}
    /\ writing' = 0
    /\ UNCHANGED <<typed, draft, committed, disk, saved, conflict, latest, undo, files, catalog,
                   builder, preview>>

\* The request never reached the gateway, as while Studio's server is away.
\* Studio sends the draft again once its server answers.
LoseRequest ==
    /\ writing # 0 /\ ~committed /\ present /\ disk = saved /\ writing \notin unconfirmed
    /\ unconfirmed' = unconfirmed \cup {writing}
    /\ writing' = 0
    /\ UNCHANGED <<typed, draft, committed, disk, saved, conflict, latest, undo, files, catalog,
                   builder, preview>>

\* A resent write whose text already stands on disk is answered from its
\* receipt.
Acknowledge ==
    /\ writing # 0 /\ (committed \/ (present /\ disk = writing))
    /\ saved' = writing
    /\ writing' = 0
    /\ unconfirmed' = {}
    /\ draft' = IF Mutation = "replaceDraft" THEN writing ELSE draft
    /\ UNCHANGED <<typed, committed, disk, conflict, latest, undo, files, catalog, builder, preview>>

\* The gateway refuses a write whose If-Match no longer names the file, and
\* answers with the version on disk, or with none for a removed file.
Refuse ==
    /\ writing # 0 /\ ~committed
    /\ ~present \/ (disk # saved /\ disk # writing)
    /\ writing' = 0
    /\ IF present
       THEN Reconcile(disk)
       ELSE /\ conflict' = TRUE /\ UNCHANGED <<saved, unconfirmed>>
    /\ UNCHANGED <<typed, draft, committed, disk, latest, undo, files, catalog, builder, preview>>

\* The workspace stream reports a revision other than the draft's base, and
\* the editor reads the file. A draft with unsaved edits stays.
Reread ==
    /\ writing = 0 /\ ~conflict /\ present /\ listed /\ disk # saved /\ Dirty
    /\ Reconcile(disk)
    /\ UNCHANGED <<typed, draft, writing, committed, disk, latest, undo, files, catalog, builder,
                   preview>>

\* An editor without unsaved edits takes the version on disk. The editor
\* changes the range that differs outside its history, which keeps the
\* author's edits undoable.
Reload ==
    /\ writing = 0 /\ ~conflict /\ present /\ listed /\ disk # saved /\ ~Dirty
    /\ draft' = disk /\ saved' = disk /\ latest' = disk
    /\ undo' = IF Mutation = "resetHistory" THEN 0 ELSE undo
    /\ UNCHANGED <<typed, writing, committed, disk, unconfirmed, conflict, files, catalog, builder,
                   preview>>

\* An agent writes the file, or writes it again after removing it.
AgentWrite ==
    /\ agent < MaxAgent
    /\ agent' = agent + 1
    /\ disk' = AgentText(agent + 1)
    /\ present' = TRUE
    /\ pending' = TRUE
    /\ UNCHANGED <<typed, draft, writing, committed, saved, unconfirmed, conflict, latest, undo,
                   catalog, building, completed, preview>>

\* An agent removes the file or renames it. The build that follows fails
\* and keeps the last publication, so the preview stays.
AgentRemove ==
    /\ agent < MaxAgent /\ present
    /\ agent' = agent + 1
    /\ present' = FALSE
    /\ UNCHANGED <<editor, catalog, builder, preview>>

\* The workspace stream drops the document's record. Commands reach the
\* document one at a time, so a write in flight answers first. A pending
\* draft keeps its tab and loses its base, and a clean document leaves.
\* Only the author discards a draft.
Withdraw ==
    /\ listed /\ ~present /\ writing = 0
    /\ listed' = FALSE
    /\ IF Pending
       THEN /\ conflict' = TRUE /\ saved' = None /\ unconfirmed' = {}
            /\ tab' = (Mutation # "dropDirtyTab")
       ELSE /\ tab' = FALSE /\ UNCHANGED <<saved, unconfirmed, conflict>>
    /\ UNCHANGED <<typed, draft, writing, committed, disk, latest, undo, files, builder, preview>>

\* The stream lists the document again. A pending draft compares itself with
\* the version on disk, and a document without one opens it.
Relist ==
    /\ ~listed /\ present /\ writing = 0
    /\ listed' = TRUE /\ tab' = TRUE
    /\ IF Pending
       THEN /\ conflict' = TRUE
            /\ UNCHANGED <<draft, saved, latest, undo>>
       ELSE /\ draft' = disk /\ saved' = disk /\ latest' = disk
            /\ undo' = IF Mutation = "resetHistory" THEN 0 ELSE undo
            /\ UNCHANGED conflict
    /\ UNCHANGED <<typed, writing, committed, disk, unconfirmed, files, builder, preview>>

\* Development.request_build coalesces changes while the provider runs.
Build ==
    /\ pending /\ building = 0 /\ present
    /\ building' = disk
    /\ pending' = FALSE
    /\ UNCHANGED <<editor, files, catalog, completed, preview>>

\* A build publishes the snapshot it captured at `Build`. A change since
\* then is pending and starts the next build.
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
    /\ UNCHANGED <<editor, files, catalog, pending>>

Launch ==
    /\ requested # 0
    /\ loading' = requested
    /\ requested' = 0
    /\ UNCHANGED <<editor, files, catalog, builder, published, obsolete, shown>>

\* Preview.shown checks the frame key. Skipping that check lets a late
\* signal reveal the replacement while the replacement is still loading.
Ready ==
    /\ loading # 0
    /\ shown' = loading
    /\ loading' = 0
    /\ UNCHANGED <<editor, files, catalog, builder, published, requested, obsolete>>

Late ==
    /\ obsolete # 0
    /\ shown' = IF Mutation = "lateFrame" /\ loading # 0 THEN loading ELSE shown
    /\ obsolete' = 0
    /\ UNCHANGED <<editor, files, catalog, builder, published, requested, loading>>

Agent == AgentWrite \/ AgentRemove
Work == Save \/ Commit \/ LoseResponse \/ LoseRequest \/ Acknowledge \/ Refuse \/ Reread
        \/ Reload \/ Withdraw \/ Relist \/ Build \/ Finish \/ Launch \/ Ready \/ Late
Next == Edit \/ Agent \/ Work
Spec == Init /\ [][Next]_vars /\ WF_vars(Work)

TypeOK ==
    /\ pending \in BOOLEAN /\ conflict \in BOOLEAN /\ committed \in BOOLEAN
    /\ present \in BOOLEAN /\ listed \in BOOLEAN /\ tab \in BOOLEAN
    /\ unconfirmed \subseteq 1..typed
    /\ saved \in Texts \cup {None}
    /\ {draft, writing, disk, latest, building, completed, published, requested, loading, obsolete,
        shown} \subseteq Texts
    /\ typed \in 0..MaxEdits /\ agent \in 0..MaxAgent /\ undo \in 0..typed

\* The draft changes only by the author's edits, or by taking a version on
\* disk while it holds none of theirs.
DraftPreserved == draft = latest
\* A conflict stands only for another writer's version, or a removed file.
OwnWritesAgree == conflict => (~present \/ disk > MaxEdits)
\* A draft the author has not let go of keeps its tab.
DraftNeverHidden == Pending => tab
\* Every edit the author typed stays undoable.
OwnEditsUndoable == undo = typed
PublishedValid == Invalid = 0 \/ published # Invalid
CurrentFrameOnly ==
    /\ loading # 0 => (loading = published /\ shown # loading)
    /\ requested = 0 /\ loading = 0 => shown = published

\* With finite edits and responsive services, the author's last edit reaches
\* disk or stands as a conflict on screen, and the preview shows the last
\* successful build of the file on disk. With the author as the only writer
\* that is their last edit, or the publication before an invalid one.
Settled ==
    /\ shown = published
    /\ IF conflict THEN tab ELSE saved = draft /\ unconfirmed = {}
    /\ present /\ ~conflict => /\ saved = disk /\ completed = disk
                               /\ (disk = Invalid \/ shown = disk)
Converges == <>[]Settled
==========================================================================
