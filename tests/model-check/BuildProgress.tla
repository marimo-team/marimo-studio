--------------------------- MODULE BuildProgress ---------------------------
EXTENDS Naturals

\* The builds of one view while its sources keep changing, and the startup
\* build of `marimo-studio serve` over the same project.
\*
\* Edits are unbounded, so the checker can follow a person who never stops
\* typing. Booleans stand for "changed since", which keeps the state space
\* finite. Every source is valid, so any failure is spurious.
\*
\* The development loop (_workspace_api/development.py) builds while a
\* change is pending. The watcher reports a change after it lands
\* (`Notice`). A build captures a snapshot of the project, builds it, and
\* publishes it (_views/build.py). A change after the snapshot starts the
\* next build, which runs in the same loop when the watcher reported it
\* before the build ended. The loop reports one record per run of builds:
\* the outcome of the last one.
\*
\* `Mutation` breaks one guard:
\*   "discardChanged"  a build whose sources changed while it ran is
\*                     discarded as failed
\*   "liveInputs"      a build reads the live project instead of a snapshot
CONSTANT Mutation
ASSUME Mutation \in {"none", "discardChanged", "liveInputs"}

VARIABLES phase, changed, unseen, pending, outcome, published, mixed, serve, serveChanged
vars == <<phase, changed, unseen, pending, outcome, published, mixed, serve, serveChanged>>

Init ==
    /\ phase = "idle" /\ changed = FALSE /\ unseen = FALSE /\ pending = TRUE
    /\ outcome = "none" /\ published = FALSE /\ mixed = FALSE
    /\ serve = "starting" /\ serveChanged = FALSE

\* A person or an agent saves a source file of the view project.
Edit ==
    /\ changed' = (changed \/ phase = "building")
    /\ unseen' = TRUE
    /\ serveChanged' = (serveChanged \/ serve = "starting")
    /\ UNCHANGED <<phase, pending, outcome, published, mixed, serve>>

\* The watcher reports the change, and the loop marks the view pending.
Notice ==
    /\ unseen
    /\ unseen' = FALSE /\ pending' = TRUE
    /\ UNCHANGED <<phase, changed, outcome, published, mixed, serve, serveChanged>>

\* Development.request_build starts the loop for a pending view.
Start ==
    /\ phase = "idle" /\ pending
    /\ phase' = "building" /\ pending' = FALSE /\ changed' = FALSE /\ published' = FALSE
    /\ UNCHANGED <<unseen, outcome, mixed, serve, serveChanged>>

\* A build ends. It publishes unless it was discarded. A pending change runs
\* the next build in the same loop, and otherwise the loop reports.
Finish ==
    /\ phase = "building"
    /\ LET kept == ~(changed /\ Mutation = "discardChanged")
       IN /\ published' = kept
          /\ mixed' = (mixed \/ (kept /\ changed /\ Mutation = "liveInputs"))
          /\ IF pending
             THEN /\ pending' = FALSE /\ changed' = FALSE
                  /\ UNCHANGED <<phase, outcome>>
             ELSE /\ phase' = "idle"
                  /\ outcome' = IF kept THEN "published" ELSE "failed"
                  /\ UNCHANGED <<pending, changed>>
    /\ UNCHANGED <<unseen, serve, serveChanged>>

\* serve builds every view once before it answers readers.
ServeFinish ==
    /\ serve = "starting"
    /\ serve' = IF serveChanged /\ Mutation = "discardChanged" THEN "exited" ELSE "running"
    /\ UNCHANGED <<phase, changed, unseen, pending, outcome, published, mixed, serveChanged>>

Next == Edit \/ Notice \/ Start \/ Finish \/ ServeFinish
Spec == Init /\ [][Next]_vars
        /\ WF_vars(Notice) /\ WF_vars(Start) /\ WF_vars(Finish) /\ WF_vars(ServeFinish)

TypeOK ==
    /\ phase \in {"idle", "building"}
    /\ {changed, unseen, pending, published, mixed, serveChanged} \subseteq BOOLEAN
    /\ outcome \in {"none", "published", "failed"}
    /\ serve \in {"starting", "running", "exited"}

\* Every source is valid, so no build reports a failure.
FailedMeansInvalid == outcome # "failed"
\* serve keeps running when the project changes during its startup build.
ServeSurvivesEdits == serve # "exited"
\* A publication holds one state of the project.
PublishedWhole == ~mixed
\* Builds keep publishing while edits keep arriving.
PublishesWhileEditing == []<>published
=============================================================================
