---
name: verify-host-stream
description: >-
  Check a change to how a Studio page follows the marimo host's notebook
  stream against the HostStream TLA+ model. Use when a change touches
  cursors, reset, reconnects, the notebook records, Notebook.subscribe, or
  the widget state Widgets reads and replays, in packages/notebook.
---

# Verify the host stream

`tests/model-check/HostStream.tla` models one page following one notebook
stream of the marimo host. It checks two contracts in every order of steps
within its bounds:

- **`SyncedNamesListedRuntime`**: a new widget subscriber starts from the
  state of a runtime the page's records hold. A break hands controls the
  state of a runtime that stopped, so they show values the notebook no longer
  has.
- **`CaughtUpRecordsMatchHost`**: a ready page that applied every event it
  received holds the host's runtime. A break leaves a page showing results
  of a runtime that ended, or missing one that started.

## Does the change touch the model?

The model stands for the code below. Each row names the action or
definition in `HostStream.tla` and the code it describes.

| Model                                 | Code                                                                                                                                                                                                                                                       |
| ------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Opening` (snapshot, replay, `reset`) | The host protocol's event streams ([spec](https://github.com/marimo-team/marimo/blob/main/protocols/host/spec.md)). The gateway forwards `reset` and `ready` untouched (`relay` in `packages/marimo-studio/src/marimo_studio/_gateway/protocol/frames.py`) |
| `Connect`                             | `resume` in `packages/notebook/src/Client.ts` (`connected(cursor !== undefined)`) and `follow`'s `connected`, which starts the records over and calls `restarted`                                                                                          |
| `Deliver`, cursor and `ready`         | `resume` in `Client.ts`: `reset` clears the cursor, and an event moves it once ready or once the connection replays from a cursor                                                                                                                          |
| `Deliver`, records                    | `reduce` in `packages/notebook/src/State.ts` for `runtime`, `runtime.removed`, and `reset`                                                                                                                                                                 |
| `Deliver`, widgets                    | `handle` and `transition.forgot` in `packages/notebook/src/Widgets.ts`, and the `restarted` entry of `Notebook.Applied` in `packages/notebook/src/Notebook.ts`                                                                                             |
| `Read`, `Answer`                      | `read` and `transition.read` in `Widgets.ts`, which one fiber runs for each request in `requests`                                                                                                                                                          |
| `Drop`                                | A connection that ends, which `resume` reopens after a backoff                                                                                                                                                                                             |
| `Replace`, `Rediscover`               | `Notebook.make` retries a missing notebook through the catalog. At its `ready`, a new notebook id restarts the cursor, records, and widgets before its snapshot opens.                                                                                     |
| `Start`, `Stop`, `Expire`             | The marimo host starting and stopping runtimes and forgetting history                                                                                                                                                                                      |

Sync commit: `e9a7328fff64817c64badb412719bef512b65648`. At that commit the
model described the code above. To see what changed since:

```console
git diff --stat e9a7328fff64817c64badb412719bef512b65648 -- \
  packages/notebook/src/Client.ts packages/notebook/src/Notebook.ts \
  packages/notebook/src/State.ts packages/notebook/src/Widgets.ts \
  packages/marimo-studio/src/marimo_studio/_gateway/protocol/frames.py
```

A change outside these files needs no model check. A change inside them
needs one when it moves a step of the table: what starts the records over,
when the cursor moves, what `Widgets` forgets or reads, or how the gateway
relays `reset` and `ready`.

## Check the change

1. Read the changed code and the matching actions in `HostStream.tla`.
   Change the model so that each action again does what its code does.
   Keep one action to one step of the code between two awaits or two
   events. Never change an invariant to make a check pass.
2. Run the checks:

   ```console
   pnpm --filter @marimo-studio/model-check test
   ```

   The test runs the model as the code behaves, the witness scenarios, and
   the broken variants. `pnpm --filter @marimo-studio/model-check model`
   runs the checker alone and prints a counterexample state by state.

3. Read a violation with the pstack `/statechart` skill, or the `tla` skill
   from tla-ts, which tells the shortest path in plain words. Map each step
   to the table above.

## Tell a bug from a modeling error

A violation is a bug when every step of its path is something the code and
the host can do. Write it as numbered steps in the code's terms, then add a
test through the code that reproduces it before the fix. The Widgets
regression tests in `packages/notebook/tests/Widgets.test.ts` show the
shape: each drives one path of the model through the fake host.

A violation is a modeling error when a step does something the code cannot,
such as an event the host never sends in that order, or two steps the code
runs without an await between them. Fix the action, then rerun.

A witness that stops being reachable means the model lost a behavior it
had. Find the action that no longer fires before trusting a pass.

## Keep the model in step

After a change that the model describes again, move the sync commit in this
file to the commit that holds both, and only after the checks pass there.
When a change adds a step that no action covers, add the action and a row
to the table. When a change adds a contract, add the invariant to
`HostStream.cfg`, a broken variant to `host-stream.test.ts` that violates
it, and a sentence for it under the contracts above.

The model leaves out the document and cell records, run filters, and widget
messages between reads. It bounds the host to 2 runtimes, 5 logged events,
2 dropped connections, and one reader replacement. A pass covers that model within those bounds.
