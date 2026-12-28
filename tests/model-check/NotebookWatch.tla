--------------------------- MODULE NotebookWatch ---------------------------
\* The notebook file under marimo's editor while Studio's CLI rewrites its
\* PEP 723 header. `view create`, `view default`, and a rename or removal of
\* the default view change one setting in the header, and Studio skips the
\* write when the bytes would not change. marimo's `--watch` reloads the
\* whole file when it changes on disk, replacing the editor's cells. Without
\* `--watch`, marimo re-reads only the header when it saves.
\*
\* Guard = TRUE is the mechanism Studio ships: before a header write the CLI
\* reads the notebook's document from a running marimo host and writes only
\* when `etag` equals `saved_etag`, that is when the editor holds no change
\* marimo has not saved. It waits for marimo's autosave and otherwise
\* refuses. The check and the write are one step here. The interleaving the
\* guard leaves open, an edit typed after the write and before marimo's
\* reload, is a separate step in the model.
EXTENDS Naturals

CONSTANTS MaxEdits, MaxHeader, Mode, Guard
ASSUME /\ Mode \in {"watch", "plain"}
       /\ Guard \in BOOLEAN

VARIABLES typed, editorCell, diskCell, header, reload
vars == <<typed, editorCell, diskCell, header, reload>>

Init ==
    /\ typed = 0 /\ editorCell = 0 /\ diskCell = 0 /\ header = 0
    /\ reload = FALSE

\* The human edits a cell in marimo's editor. The host's document changes,
\* and its saved etag stays behind until marimo saves.
HumanEdit ==
    /\ typed < MaxEdits
    /\ typed' = typed + 1 /\ editorCell' = typed + 1
    /\ UNCHANGED <<diskCell, header, reload>>

\* marimo saves the editor's cells, by autosave or by the human, and keeps
\* the header it finds on disk.
Save ==
    /\ editorCell # diskCell
    /\ diskCell' = editorCell
    /\ UNCHANGED <<typed, editorCell, header, reload>>

\* The agent changes a header setting with the CLI.
CliHeader ==
    /\ header < MaxHeader
    /\ Guard => editorCell = diskCell
    /\ header' = header + 1
    /\ reload' = (Mode = "watch")
    /\ UNCHANGED <<typed, editorCell, diskCell>>

\* marimo's file watcher loads the notebook from disk.
WatchReload ==
    /\ reload
    /\ editorCell' = diskCell
    /\ reload' = FALSE
    /\ UNCHANGED <<typed, diskCell, header>>

Next == HumanEdit \/ Save \/ CliHeader \/ WatchReload
Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ {typed, editorCell, diskCell} \subseteq 0..MaxEdits
    /\ header \in 0..MaxHeader /\ reload \in BOOLEAN

\* The newest cell text the human typed is in the editor or on disk.
CellEditNotLost == typed = 0 \/ editorCell = typed \/ diskCell = typed
=============================================================================
