------------------------------ MODULE Controls ------------------------------
(***************************************************************************)
(* Pages that set the same control of one runtime, and the value each      *)
(* page's control shows.                                                   *)
(*                                                                         *)
(* A page sends each value it sets through `Widgets.send`                  *)
(* (packages/notebook/src/Widgets.ts). The host accepts the request, the  *)
(* runtime applies accepted values in order, and every run the value      *)
(* causes ends with each page reading the widget state, because a value   *)
(* set through the host reaches other pages only as that run. A page can   *)
(* also read for its own reasons, as at `ready`. No message or read says   *)
(* which request a value came from, so a page compares values.             *)
(*                                                                         *)
(* `WidgetUpdates` (packages/outputs/src/internal/WidgetUpdates.ts) owns    *)
(* what one page's control shows. A value the page sets shows at once and  *)
(* stays pending. A read reporting a pending value or the value the page   *)
(* showed before them (`baseline`) is the runtime catching up. A read      *)
(* reporting another value came from another page: the page shows it once *)
(* the host answered its newest send, and holds it as `reported` until     *)
(* then. When the wait for confirmation ends, the page shows the last      *)
(* value read since its newest edit. `CONFIRM_WAIT` outlasts the runtime   *)
(* applying the values it accepted, so `Expire` waits for the runtime and  *)
(* the page's reads to settle.                                             *)
(*                                                                         *)
(* `Mutation` breaks one guard: `"holdForeign"` holds another page's value *)
(* until the wait ends, `"forgetReported"` keeps the page's own value when *)
(* the wait ends, and `"foreignBaseline"` takes a read of the baseline for *)
(* another page's value.                                                   *)
(***************************************************************************)
EXTENDS Naturals, Sequences

CONSTANTS
    Pages,     \* pages showing the control
    Values,    \* values a page can set; 0 is the runtime's first value
    MaxSets,   \* values the pages set in all
    Mutation   \* "none", "holdForeign", "forgetReported", or "foreignBaseline"

ASSUME
    /\ 0 \notin Values
    /\ MaxSets \in Nat \ {0}
    /\ Mutation \in {"none", "holdForeign", "forgetReported", "foreignBaseline"}

None == <<>>
Some(v) == <<v>>

VARIABLES
    kernel,    \* the value the runtime holds
    accepted,  \* values the host accepted and the runtime has not applied, oldest first
    sending,   \* per page, values sent and not yet accepted
    spent,     \* values the pages set in all
    sets,      \* per page, values set
    last,      \* per page, the value it set last, 0 before any
    answers,   \* per page, answers it received
    reads,     \* per page, read answers on their way, oldest first
    refreshed, \* per page, it read for its own reasons
    shown,     \* per page, the value its control shows
    edits,     \* per page, pending values, oldest first
    baseline,  \* per page, what it showed before its pending values
    answered,  \* per page, the host answered its newest send
    reported,  \* per page, the last value read since its newest edit, if any
    confirmed  \* per page, the last value read, none once a wait ends without one

vars == <<kernel, accepted, sending, spent, sets, last, answers, reads, refreshed, shown, edits,
          baseline, answered, reported, confirmed>>

Shown == Values \cup {0}

TypeOK ==
    /\ kernel \in Shown
    /\ spent \in 0..MaxSets
    /\ \A p \in Pages :
        /\ sets[p] \in 0..MaxSets
        /\ answers[p] \in 0..sets[p]
        /\ shown[p] \in Shown
        /\ baseline[p] \in Shown
        /\ reported[p] \in {None} \cup {Some(v) : v \in Shown}
        /\ confirmed[p] \in {None} \cup {Some(v) : v \in Shown}

Init ==
    /\ kernel = 0
    /\ accepted = <<>>
    /\ sending = [p \in Pages |-> <<>>]
    /\ spent = 0
    /\ sets = [p \in Pages |-> 0]
    /\ last = [p \in Pages |-> 0]
    /\ answers = [p \in Pages |-> 0]
    /\ reads = [p \in Pages |-> <<>>]
    /\ refreshed = [p \in Pages |-> FALSE]
    /\ shown = [p \in Pages |-> 0]
    /\ edits = [p \in Pages |-> <<>>]
    /\ baseline = [p \in Pages |-> 0]
    /\ answered = [p \in Pages |-> FALSE]
    /\ reported = [p \in Pages |-> None]
    /\ confirmed = [p \in Pages |-> Some(0)]

\* A value page p shows while the runtime applies its own edits.
CatchingUp(p, v) ==
    /\ edits[p] # <<>>
    /\ \/ (v = baseline[p] /\ Mutation # "foreignBaseline")
       \/ \E i \in 1..Len(edits[p]) : edits[p][i] = v

Last(s) == s[Len(s)]

-----------------------------------------------------------------------------
(* Runtime *)

\* The host accepts p's oldest unsent value and queues it for the runtime.
Accept(p) ==
    /\ sending[p] # <<>>
    /\ accepted' = Append(accepted, Head(sending[p]))
    /\ sending' = [sending EXCEPT ![p] = Tail(@)]
    /\ UNCHANGED <<kernel, spent, sets, last, answers, reads, refreshed, shown, edits, baseline,
                   answered, reported, confirmed>>

\* The runtime applies the oldest accepted value. The run it causes ends
\* with every page reading the state.
Apply ==
    /\ accepted # <<>>
    /\ kernel' = Head(accepted)
    /\ accepted' = Tail(accepted)
    /\ reads' = [p \in Pages |-> Append(reads[p], Head(accepted))]
    /\ UNCHANGED <<sending, spent, sets, last, answers, refreshed, shown, edits, baseline, answered,
                   reported, confirmed>>

-----------------------------------------------------------------------------
(* Page *)

\* `WidgetUpdates.begin`: page p sets v, shows it, and sends it.
Set(p, v) ==
    /\ spent < MaxSets
    /\ spent' = spent + 1
    /\ sets' = [sets EXCEPT ![p] = @ + 1]
    /\ last' = [last EXCEPT ![p] = v]
    /\ sending' = [sending EXCEPT ![p] = Append(@, v)]
    /\ shown' = [shown EXCEPT ![p] = v]
    /\ baseline' = [baseline EXCEPT ![p] = IF edits[p] = <<>> THEN shown[p] ELSE @]
    /\ edits' = [edits EXCEPT ![p] = Append(@, v)]
    /\ answered' = [answered EXCEPT ![p] = FALSE]
    /\ reported' = [reported EXCEPT ![p] = None]
    /\ UNCHANGED <<kernel, accepted, answers, reads, refreshed, confirmed>>

\* Page p reads for its own reasons, as at `ready`.
Refresh(p) ==
    /\ ~refreshed[p]
    /\ refreshed' = [refreshed EXCEPT ![p] = TRUE]
    /\ reads' = [reads EXCEPT ![p] = Append(@, kernel)]
    /\ UNCHANGED <<kernel, accepted, sending, spent, sets, last, answers, shown, edits, baseline,
                   answered, reported, confirmed>>

\* The host answers p's oldest accepted send. The answer to its newest send
\* shows another page's value it read meanwhile.
Answer(p) ==
    /\ answers[p] + Len(sending[p]) < sets[p]
    /\ answers' = [answers EXCEPT ![p] = @ + 1]
    /\ IF answers[p] + 1 = sets[p] /\ edits[p] # <<>>
       THEN /\ answered' = [answered EXCEPT ![p] = TRUE]
            /\ IF reported[p] # None /\ ~CatchingUp(p, reported[p][1]) /\ Mutation # "holdForeign"
               THEN /\ shown' = [shown EXCEPT ![p] = reported[p][1]]
                    /\ edits' = [edits EXCEPT ![p] = <<>>]
               ELSE UNCHANGED <<shown, edits>>
       ELSE UNCHANGED <<answered, shown, edits>>
    /\ UNCHANGED <<kernel, accepted, sending, spent, sets, last, reads, refreshed, baseline, reported,
                   confirmed>>

\* `WidgetUpdates.sync`: page p receives its oldest read answer.
Read(p) ==
    /\ reads[p] # <<>>
    /\ LET v == Head(reads[p])
           changed == Some(v) # confirmed[p]
       IN /\ reads' = [reads EXCEPT ![p] = Tail(@)]
          /\ confirmed' = [confirmed EXCEPT ![p] = Some(v)]
          /\ CASE edits[p] = <<>> ->
                    /\ shown' = [shown EXCEPT ![p] = IF changed THEN v ELSE @]
                    /\ UNCHANGED <<edits, reported>>
               \* The runtime reports the page's one pending value.
               [] Len(edits[p]) = 1 /\ changed /\ edits[p][1] = v ->
                    /\ edits' = [edits EXCEPT ![p] = <<>>]
                    /\ UNCHANGED <<shown, reported>>
               [] ~CatchingUp(p, v) /\ answered[p] /\ Mutation # "holdForeign" ->
                    /\ shown' = [shown EXCEPT ![p] = v]
                    /\ edits' = [edits EXCEPT ![p] = <<>>]
                    /\ UNCHANGED reported
               [] OTHER ->
                    /\ reported' = [reported EXCEPT ![p] = Some(v)]
                    /\ UNCHANGED <<shown, edits>>
    /\ UNCHANGED <<kernel, accepted, sending, spent, sets, last, answers, refreshed, baseline, answered>>

\* The wait for confirmation of p's newest edit ends.
Expire(p) ==
    /\ edits[p] # <<>> /\ answered[p]
    /\ accepted = <<>> /\ reads[p] = <<>>
    /\ edits' = [edits EXCEPT ![p] = <<>>]
    /\ IF reported[p] # None /\ reported[p] # Some(Last(edits[p])) /\ Mutation # "forgetReported"
       THEN /\ shown' = [shown EXCEPT ![p] = reported[p][1]]
            /\ UNCHANGED confirmed
       ELSE /\ confirmed' = [confirmed EXCEPT ![p] = None]
            /\ UNCHANGED shown
    /\ UNCHANGED <<kernel, accepted, sending, spent, sets, last, answers, reads, refreshed, baseline,
                   answered, reported>>

Next ==
    \/ Apply
    \/ \E p \in Pages :
        \/ \E v \in Values : Set(p, v)
        \/ Accept(p) \/ Answer(p) \/ Refresh(p) \/ Read(p) \/ Expire(p)

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* Contracts *)

\* Nothing is on its way: every send is answered and applied, and every read answered.
Settled ==
    /\ accepted = <<>>
    /\ \A p \in Pages : sending[p] = <<>> /\ answers[p] = sets[p] /\ reads[p] = <<>>

\* Once settled, a page shows the runtime's value, unless that value is one
\* of its own pending values, which its wait resolves.
Prompt == Settled => \A p \in Pages : shown[p] = kernel \/ CatchingUp(p, kernel)

\* Once settled and every wait has ended, every page shows the runtime's value.
Converged == Settled /\ (\A p \in Pages : edits[p] = <<>>) => \A p \in Pages : shown[p] = kernel

\* While no other page sets the control, a page shows the value it set last.
OwnValueStays ==
    \A p \in Pages :
        (sets[p] > 0 /\ \A q \in Pages \ {p} : sets[q] = 0) => shown[p] = last[p]

=============================================================================
