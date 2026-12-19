---------------------------- MODULE ShownView ----------------------------
\* Which view the Studio shell shows while a person picks views and an agent
\* changes the workspace with the CLI.
\*
\* The shell (packages/studio/src/Shell.ts) shows the view the person chose
\* in `?view=` while it exists, else the view it opened, else the default
\* view. The workspace stream delivers its records at `Snapshot` and each CLI
\* change after that. The step that changes the records also decides the view
\* the shell opened: the one it held while that view exists, else the default
\* view. The catalog refuses to remove the default view, and the first view
\* an agent creates becomes the default.
\*
\* `seen` is the view the person looks at. It changes when the person picks a
\* view, when the shell shows its first view, when that view leaves the
\* workspace, and when the view `?view=` names appears.
\*
\* `Empty` starts the notebook without views. `Address` opens the shell with
\* `?view=` naming any view, present or not. `Mutation` replaces how the shell
\* decides the view it opened:
\* - "followDefault" never opens one, so a shell without `?view=` follows
\*   the default.
\* - "recordAfterRender" records the view it shows in a step of its own after
\*   the step that showed it, as an effect after a render does, and keeps a
\*   view that left the workspace.
CONSTANTS Views, Empty, Address, Mutation
ASSUME Empty \in BOOLEAN /\ Address \in BOOLEAN
ASSUME Mutation \in {"none", "followDefault", "recordAfterRender"}

None == "none"
First == CHOOSE v \in Views : TRUE

VARIABLES catalog, default, ready, chosen, opened, seen
vars == <<catalog, default, ready, chosen, opened, seen>>

Named(v, c) == IF v # None /\ v \in c THEN v ELSE None

\* The view the shell shows over catalog `c` with default `d`, once the stream
\* is ready (`r`), with `?view=` naming `ch` and the shell holding `o` open.
ShownIn(c, d, r, ch, o) ==
    IF ~r THEN None
    ELSE IF Named(ch, c) # None THEN ch
    ELSE IF Named(o, c) # None THEN o
    ELSE d

Shown == ShownIn(catalog, default, ready, chosen, opened)

\* The view the shell holds open after a step that leaves catalog `c`, default
\* `d`, and readiness `r`.
Open(c, d, r) ==
    CASE Mutation = "none" -> IF ~r \/ Named(opened, c) # None THEN opened ELSE d
      [] Mutation = "followDefault" -> None
      [] Mutation = "recordAfterRender" -> opened

\* The view the person looks at after a step they did not take.
Look(c, d, r, o) ==
    IF \/ seen = None
       \/ seen \notin c
       \/ Named(chosen, catalog) = None /\ Named(chosen, c) # None
    THEN ShownIn(c, d, r, chosen, o)
    ELSE seen

Init ==
    /\ catalog = IF Empty THEN {} ELSE Views
    /\ default = IF Empty THEN None ELSE First
    /\ ready = FALSE
    /\ chosen \in IF Address THEN Views \cup {None} ELSE {None}
    /\ opened = None /\ seen = None

\* The workspace stream delivers its snapshot and `ready`.
Snapshot ==
    LET o == Open(catalog, default, TRUE) IN
    /\ ~ready
    /\ ready' = TRUE
    /\ opened' = o
    /\ seen' = Look(catalog, default, TRUE, o)
    /\ UNCHANGED <<catalog, default, chosen>>

\* "recordAfterRender": an effect records the view the shell shows.
Record ==
    /\ Mutation = "recordAfterRender"
    /\ opened = None /\ Shown # None
    /\ opened' = Shown
    /\ UNCHANGED <<catalog, default, ready, chosen, seen>>

\* The person picks a view in the view menu.
Pick(v) ==
    /\ ready /\ v \in catalog
    /\ chosen' = v /\ seen' = v
    /\ UNCHANGED <<catalog, default, ready, opened>>

\* An agent's change leaves catalog `c` with default `d`.
Change(c, d) ==
    LET o == Open(c, d, ready) IN
    /\ catalog' = c /\ default' = d
    /\ opened' = o
    /\ seen' = Look(c, d, ready, o)
    /\ UNCHANGED <<ready, chosen>>

\* `marimo-studio view default v`.
CliDefault(v) ==
    /\ v \in catalog /\ v # default
    /\ Change(catalog, v)

\* `marimo-studio view create v`.
CliCreate(v) ==
    /\ v \notin catalog
    /\ Change(catalog \cup {v}, IF catalog = {} THEN v ELSE default)

\* `marimo-studio view remove v`. Renaming a view removes it and creates another.
CliRemove(v) ==
    /\ v \in catalog /\ v # default
    /\ Change(catalog \ {v}, default)

Next ==
    \/ Snapshot
    \/ Record
    \/ \E v \in Views : Pick(v) \/ CliDefault(v) \/ CliCreate(v) \/ CliRemove(v)
Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ catalog \subseteq Views
    /\ IF catalog = {} THEN default = None ELSE default \in catalog
    /\ ready \in BOOLEAN
    /\ {chosen, opened, seen} \subseteq Views \cup {None}

\* The shell shows the view the person looks at, so only the person, the
\* removal of that view, or the arrival of the view they named in `?view=`
\* changes it.
ShownFollowsPerson == Shown = seen
==========================================================================
