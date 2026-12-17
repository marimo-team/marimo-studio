----------------------------- MODULE HostStream -----------------------------
(***************************************************************************)
(* One page following one notebook stream of the marimo host, and the     *)
(* widget state that page shares with its controls.                       *)
(*                                                                         *)
(* The host keeps an event log of runtime records, forgets history, and    *)
(* starts and stops runtimes. The page follows the stream with            *)
(* `Client.follow` (packages/notebook/src/Client.ts): a fresh connection   *)
(* reads a snapshot, a connection with a cursor replays the events after   *)
(* it, and a cursor the host has forgotten answers `reset` and a snapshot. *)
(* `ready` ends every opening. `Widgets` (packages/notebook/src/Widgets.ts) *)
(* hears every applied event in order, reads the widget state of the      *)
(* runtime it follows, and hands each new subscriber the last read.        *)
(*                                                                         *)
(* A delivered event is applied by `Client.follow` and then by `Widgets`   *)
(* in one step. `Widgets` hears the same events in the same order through  *)
(* `Notebook.subscribe`, and nothing it does feeds back into the records,  *)
(* so the order of the two within one event changes no outcome here. The   *)
(* read loop and the host's answer are steps of their own, so a read can   *)
(* answer anywhere between two events.                                     *)
(*                                                                         *)
(* `Widgets` names when the page forgets the runtime it follows and the    *)
(* state it read: `"opening"` whenever the records start over, at `reset`  *)
(* and on a connection without a cursor, as the code does. `"reset"`       *)
(* forgets at `reset` only, and `"removed"` at `runtime.removed` only.     *)
(* `Resets = FALSE` is a host that replays what it kept after a cursor it  *)
(* has forgotten, in place of a `reset`. The model gives the notebook      *)
(* widget read permission throughout. Widget reads end when the runtime    *)
(* disappears from the page's records or the records start over.          *)
(***************************************************************************)
EXTENDS Naturals, Sequences

CONSTANTS
    MaxRuntimes,   \* distinct (notebook id, runtime id) pairs the page can follow
    MaxEvents,     \* events the host logs
    MaxDrops,      \* connections that end
    Widgets,       \* when Widgets forgets: "opening", "reset", or "removed"
    Replacements,  \* the reader host can be replaced
    Resets         \* the host resets a cursor it has forgotten

ASSUME
    /\ MaxRuntimes \in Nat \ {0}
    /\ MaxEvents \in Nat \ {0}
    /\ MaxDrops \in Nat
    /\ Widgets \in {"opening", "reset", "removed"}
    /\ Replacements \in BOOLEAN
    /\ Resets \in BOOLEAN

VARIABLES
    host,      \* the runtime the host runs, 0 for none
    started,   \* runtimes the host has started; runtime ids are 1..started
    log,       \* the host's event log, opening with the notebook record; an event's cursor is its index
    kept,      \* the host retains the events after this cursor
    replaced,  \* the reader host has been replaced once
    conn,      \* "up", "down", or waiting for the replacement catalog
    drops,     \* connections that ended
    inbox,     \* events the host sent on this connection and the page has not applied
    cursor,    \* the page's cursor, 0 when it has none
    ready,     \* the connection passed `ready`
    records,   \* the runtime the page's records hold, 0 for none
    followed,  \* the runtime `Widgets` follows, 0 for none
    synced,    \* the runtime of the widget state `Widgets` read, 0 for none
    wanted,    \* `Widgets` asked for a read
    reading    \* the runtime the read on its way asked about, 0 for none

vars == <<host, started, log, kept, replaced, conn, drops, inbox, cursor, ready, records,
          followed, synced, wanted, reading>>

Runtimes == 1..MaxRuntimes
\* `id` is the cursor an event carries, 0 for a snapshot record.
Event(kind, rt, id) == [kind |-> kind, rt |-> rt, id |-> id]
Latest == Len(log)

TypeOK ==
    /\ host \in {0} \cup Runtimes
    /\ started \in 0..MaxRuntimes
    /\ log \in Seq([kind : {"notebook", "runtime", "runtime.removed"}, rt : {0} \cup Runtimes])
    /\ kept \in 0..Latest
    /\ replaced \in BOOLEAN
    /\ conn \in {"up", "down", "missing"}
    /\ drops \in 0..MaxDrops
    /\ cursor \in 0..(IF conn = "missing" THEN MaxEvents ELSE Latest)
    /\ ready \in BOOLEAN
    /\ records \in {0} \cup Runtimes
    /\ followed \in {0} \cup Runtimes
    /\ synced \in {0} \cup Runtimes
    /\ wanted \in BOOLEAN
    /\ reading \in {0} \cup Runtimes

\* The records that describe the host's current state, then `ready` at the head.
Snapshot ==
    (IF host = 0 THEN <<>> ELSE <<Event("runtime", host, 0)>>)
        \o <<Event("ready", 0, Latest)>>

Replay(from) ==
    [i \in 1..(Latest - from) |-> Event(log[from + i].kind, log[from + i].rt, from + i)]
        \o <<Event("ready", 0, Latest)>>

\* What the host sends when a connection opens with `cursor`.
Opening ==
    CASE cursor = 0 -> Snapshot
      [] cursor >= kept -> Replay(cursor)
      [] ~Resets -> Replay(kept)
      [] OTHER -> <<Event("reset", 0, 0)>> \o Snapshot

Init ==
    /\ host = 0
    /\ started = 0
    /\ log = <<[kind |-> "notebook", rt |-> 0]>>
    /\ kept = 0
    /\ conn = "down"
    /\ replaced = FALSE
    /\ drops = 0
    /\ inbox = <<>>
    /\ cursor = 0
    /\ ready = FALSE
    /\ records = 0
    /\ followed = 0
    /\ synced = 0
    /\ wanted = FALSE
    /\ reading = 0

-----------------------------------------------------------------------------
(* Host *)

\* Log `kind` for runtime `rt` and send it on the open connection.
Publish(kind, rt) ==
    /\ log' = Append(log, [kind |-> kind, rt |-> rt])
    /\ inbox' = IF conn = "up" THEN Append(inbox, Event(kind, rt, Latest + 1)) ELSE inbox

Start ==
    /\ host = 0 /\ started < MaxRuntimes /\ Latest < MaxEvents
    /\ started' = started + 1
    /\ host' = started + 1
    /\ Publish("runtime", started + 1)
    /\ UNCHANGED <<replaced, kept, conn, drops, cursor, ready, records, followed, synced, wanted, reading>>

Stop ==
    /\ host # 0 /\ Latest < MaxEvents
    /\ host' = 0
    /\ Publish("runtime.removed", host)
    /\ UNCHANGED <<replaced, started, kept, conn, drops, cursor, ready, records, followed, synced,
                   wanted, reading>>

\* The host forgets its history, as when retention expires it.
Expire ==
    /\ kept < Latest
    /\ kept' = Latest
    /\ UNCHANGED <<replaced, host, started, log, conn, drops, inbox, cursor, ready, records,
                   followed, synced, wanted, reading>>

-----------------------------------------------------------------------------
(* Connection *)

Drop ==
    /\ conn = "up" /\ drops < MaxDrops
    /\ conn' = "down" /\ drops' = drops + 1
    /\ inbox' = <<>>
    /\ ready' = FALSE
    /\ UNCHANGED <<replaced, host, started, log, kept, cursor, records, followed, synced, wanted,
                   reading>>

\* A notebook stream for the old reader returns 404. Its replacement
\* has a fresh notebook id and an independent history.
Replace ==
    /\ conn = "down" /\ drops > 0 /\ Replacements /\ ~replaced
    /\ conn' = "missing" /\ replaced' = TRUE
    /\ host' = 0 /\ kept' = 0
    /\ log' = <<[kind |-> "notebook", rt |-> 0]>>
    /\ UNCHANGED <<started, drops, inbox, cursor, ready, records, followed, synced, wanted, reading>>

\* The catalog reaches ready with the replacement id. Start its snapshot
\* and notify Widgets that the notebook records have started over.
Rediscover ==
    /\ conn = "missing"
    /\ conn' = "up" /\ inbox' = Snapshot
    /\ cursor' = 0 /\ records' = 0
    /\ IF Widgets = "opening" THEN followed' = 0 /\ synced' = 0 /\ reading' = 0
         ELSE UNCHANGED <<followed, synced, reading>>
    /\ UNCHANGED <<host, started, log, kept, replaced, drops, ready, wanted>>

\* `connected(resuming)`: a connection without a cursor starts the records over.
Connect ==
    /\ conn = "down"
    /\ conn' = "up"
    /\ inbox' = Opening
    /\ ready' = FALSE
    /\ records' = IF cursor = 0 THEN 0 ELSE records
    /\ IF cursor = 0 /\ Widgets = "opening"
         THEN followed' = 0 /\ synced' = 0 /\ reading' = 0
         ELSE UNCHANGED <<followed, synced, reading>>
    /\ UNCHANGED <<replaced, host, started, log, kept, drops, cursor, wanted>>

-----------------------------------------------------------------------------
(* Page *)

\* `Widgets.handle` for runtime record `rt`. A runtime it did not follow
\* drops the state it read, and one it starts following asks for a read
\* once the connection is ready.
FollowRuntime(rt, isReady) ==
    /\ followed' = rt
    /\ synced' = IF followed # rt THEN 0 ELSE synced
    /\ reading' = IF followed # rt THEN 0 ELSE reading
    /\ wanted' = (wanted \/ (isReady /\ followed # rt))

Discard ==
    /\ followed' = 0 /\ synced' = 0 /\ reading' = 0 /\ UNCHANGED wanted

\* Apply the next event: `Client.follow` moves the cursor and the records,
\* then `Widgets.handle` hears it.
Deliver ==
    /\ conn = "up" /\ inbox # <<>>
    /\ LET e == Head(inbox)
           isReady == IF e.kind = "reset" THEN FALSE ELSE ready \/ e.kind = "ready"
           base == IF e.kind = "reset" THEN 0 ELSE cursor
       IN /\ inbox' = Tail(inbox)
          /\ ready' = isReady
          \* Resume after the last applied event, even before `ready`, once
          \* the connection replays from a cursor.
          /\ cursor' = IF e.id # 0 /\ (isReady \/ base # 0) THEN e.id ELSE base
          /\ records' = CASE e.kind = "reset" -> 0
                          [] e.kind = "runtime" -> e.rt
                          [] e.kind = "runtime.removed" /\ records = e.rt -> 0
                          [] OTHER -> records
          /\ CASE e.kind = "runtime" -> FollowRuntime(e.rt, isReady)
                [] e.kind = "runtime.removed" /\ followed = e.rt -> Discard
               [] e.kind = "reset" /\ Widgets # "removed" -> Discard
                [] e.kind = "ready" -> UNCHANGED <<followed, synced, reading>> /\ wanted' = TRUE
                [] OTHER -> UNCHANGED <<followed, synced, wanted, reading>>
    /\ UNCHANGED <<replaced, host, started, log, kept, conn, drops>>

\* The read loop takes a request and reads the runtime it follows.
Read ==
    /\ wanted /\ reading = 0
    /\ wanted' = FALSE
    /\ reading' = followed
    /\ UNCHANGED <<replaced, host, started, log, kept, conn, drops, inbox, cursor, ready, records,
                   followed, synced>>

\* The host answers with the state of the runtime it runs. The page keeps an
\* answer only for the runtime it still follows, and a refusal keeps the
\* state it had.
Answer ==
    /\ reading # 0
    /\ reading' = 0
    /\ synced' = IF followed = reading /\ host = reading THEN reading ELSE synced
    /\ UNCHANGED <<replaced, host, started, log, kept, conn, drops, inbox, cursor, ready, records,
                   followed, wanted>>

Quiet == UNCHANGED vars

Next ==
    \/ Start \/ Stop \/ Expire
    \/ Drop \/ Connect \/ Replace \/ Rediscover
    \/ Deliver \/ Read \/ Answer
    \/ Quiet

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* Contracts *)

\* A new subscriber starts from the state of a runtime the page's records
\* hold: never from one the stream no longer lists.
SyncedNamesListedRuntime == synced # 0 => synced = records

\* Once a connection is ready, the page's records describe the host as of
\* the cursor: a caught-up page holds the host's runtime.
CaughtUpRecordsMatchHost == ready /\ inbox = <<>> => records = host

=============================================================================
