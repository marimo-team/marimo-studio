---------------------------- MODULE ShownView ----------------------------
\* Which view the Studio shell shows while a person picks views and an agent
\* changes the workspace with the CLI.
\*
\* The shell (packages/studio/src/Shell.ts) shows the view the person chose
\* in `?view=` while it exists, else the view it showed first, else the
\* default view. The first render records the view it shows (`Render`).
\* An agent creates and removes views and changes the default. The catalog
\* refuses to remove the default view.
\*
\* `Mutation = "followDefault"` drops the first view the shell showed, so a
\* shell without `?view=` follows the default.
CONSTANTS Views, Mutation
ASSUME Mutation \in {"none", "followDefault"}

None == "none"
First == CHOOSE v \in Views : TRUE

VARIABLES catalog, default, chosen, opened, picked
vars == <<catalog, default, chosen, opened, picked>>

Named(v) == IF v # None /\ v \in catalog THEN v ELSE None
Shown ==
    IF Named(chosen) # None THEN chosen
    ELSE IF Named(opened) # None THEN opened
    ELSE default

Init ==
    /\ catalog = Views /\ default = First
    /\ chosen = None /\ opened = None /\ picked = None

\* The shell renders the workspace's first state and records what it shows.
Render ==
    /\ picked = None
    /\ opened' = IF Mutation = "followDefault" THEN None ELSE Shown
    /\ picked' = Shown
    /\ UNCHANGED <<catalog, default, chosen>>

\* The person picks a view in the view menu.
Pick(v) ==
    /\ picked # None /\ v \in catalog
    /\ chosen' = v /\ picked' = v
    /\ UNCHANGED <<catalog, default, opened>>

\* `marimo-studio view default v`.
CliDefault(v) ==
    /\ v \in catalog
    /\ default' = v
    /\ UNCHANGED <<catalog, chosen, opened, picked>>

\* `marimo-studio view create v`.
CliCreate(v) ==
    /\ v \notin catalog
    /\ catalog' = catalog \cup {v}
    /\ UNCHANGED <<default, chosen, opened, picked>>

\* `marimo-studio view remove v`.
CliRemove(v) ==
    /\ v \in catalog /\ v # default
    /\ catalog' = catalog \ {v}
    /\ UNCHANGED <<default, chosen, opened, picked>>

Next ==
    \/ Render
    \/ \E v \in Views : Pick(v) \/ CliDefault(v) \/ CliCreate(v) \/ CliRemove(v)
Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ catalog \subseteq Views /\ default \in catalog
    /\ {chosen, opened, picked} \subseteq Views \cup {None}

\* Only the person moves the shell to another view, while the view they
\* look at exists.
ShownFollowsHuman == picked # None /\ picked \in catalog => Shown = picked
==========================================================================
