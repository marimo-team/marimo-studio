# Tests

Studio's tests assert behavior through the boundary a consumer uses: a port,
an HTTP route, a stream, a command, a file, a browser page, or an installed
package. This page maps each suite to what it protects and how to run it.

| Suite                        | Where                                                                                       | Run                                              |
| ---------------------------- | ------------------------------------------------------------------------------------------- | ------------------------------------------------ |
| Python unit and contract     | `packages/marimo-studio/tests/` except `distribution/`                                      | `node scripts/test-python.ts --profile standard` |
| Protocol conformance         | `packages/marimo-studio/tests/protocol`, `protocols/studio`                                 | `node scripts/protocol.ts check`                 |
| Live, on pinned marimo hosts | Tests marked `marimo_host`                                                                  | `node scripts/test-python.ts --profile live`     |
| Frontend unit and contract   | `packages/*/tests/`, `apps/browser/tests/`, `apps/e2e/unit/`, `scripts/`                    | `pnpm test:frontend`                             |
| TLA+ model checks            | [Live editing, builds, shown view, grants, streams, controls, header writes](#model-checks) | `pnpm --filter @marimo-studio/model-check test`  |
| Frontend models              | `packages/*/tests/*.system.ts`, `packages/*/tests/*.tear.ts`                                | `pnpm test:tear`                                 |
| Browser acceptance           | `apps/e2e/tests/*.spec.ts`                                                                  | `pnpm e2e`                                       |
| Distribution                 | `packages/marimo-studio/tests/distribution/`                                                | `pnpm package`                                   |

## Python profiles

`node scripts/test-python.ts` selects tests by pytest marker, declared in the
root `pyproject.toml`. Paths and pytest flags after `--` are forwarded, so
`node scripts/test-python.ts -- packages/marimo-studio/tests/gateway -x` runs
one directory.

| Profile            | Selects                                                                       |
| ------------------ | ----------------------------------------------------------------------------- |
| `all` (default)    | Everything, under `pixi run`, after fetching TeX packages                     |
| `standard`         | Everything without native processes, Deno, pixi tools, or the marimo checkout |
| `supported-python` | `supported_python`, the contracts promised on every supported Python          |
| `native`           | `native_process`, process ownership                                           |
| `deno`             | `deno`, the Deno-backed providers                                             |
| `pixi`             | `pixi`, Quarto and LaTeX                                                      |
| `protocol`         | `marimo_checkout`, tests that read the pinned checkout                        |
| `live`             | `marimo_host`, tests against hosts of the pinned marimo release               |

`--parallel` spreads tests over up to eight workers. `--python 3.13` runs in a
frozen, isolated environment for that version.

## Contract kits

Every port ships a kit beside it that each adapter's test subclasses:

| Kit                     | Defined in                                  | Run by                                                                                          |
| ----------------------- | ------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `UpstreamHostContract`  | `tests/upstream/support.py`                 | `tests/upstream/test_fake_host.py`, `tests/upstream/test_live.py`, `tests/gateway/test_live.py` |
| `ValueReaderContract`   | `tests/capabilities/values_support.py`      | `tests/capabilities/test_values.py`, `tests/capabilities/test_live.py`                          |
| `WidgetChannelContract` | `tests/capabilities/widgets_support.py`     | `tests/capabilities/test_widgets.py`, `tests/capabilities/test_widgets_live.py`                 |
| `check_provider`        | `view_providers/testing.py`                 | `tests/providers/test_builtin_contract.py` and third-party providers                            |
| `contract` (`Notebook`) | `packages/notebook/src/testing/Contract.ts` | `packages/notebook/tests/Notebook.test.ts`, `Browser.test.ts`, `Snapshot.test.ts`               |
| `contract` (streams)    | `packages/notebook/src/testing/Stream.ts`   | `packages/notebook/tests/Notebook.test.ts`, `packages/studio/tests/Workspace.test.ts`           |

The architecture check keeps runtime code from importing a `testing` module,
so the wheel never imports pytest. Fakes, such as `FakeHost`, never enter a
composition root.

## Live profile

The live profile starts real marimo hosts with
`uv run --no-project --with marimo==<marimo.version> marimo`
(`packages/marimo-studio/tests/live_support.py`), each with a private
`XDG_STATE_HOME`, and checks that no process it started outlives a test. It
needs `pnpm bootstrap`. It covers the upstream kit, the gateway, the
capabilities, renders, the `open`, `serve`, `view export`, and runtime
validation commands, and Studio inside `marimo edit`. CI runs the `protocol`
profile through `pnpm lint` and the live profile in the `live` job of `ci.yml`. Run the live profile locally
before handing off a change to those areas.

`tests/gateway/test_live.py::test_the_gateway_passes_the_conformance_tests_the_reference_host_passes`
runs marimo's host conformance suite from the checkout, with the tests of
the experimental `analysis` objects the gateway relays, against marimo's own
host and against the gateway, and
requires the two sets of passing tests to be equal. It leaves out
`test_edit_atomicity_and_conflicts`, which reads the frames after `ready` as
its edit's own and so races marimo's background analysis of a new notebook on
every host:

```sh
suite=packages/marimo-studio/tests/gateway/test_live.py  # Gateway tests

node scripts/test-python.ts \
  --profile live \
  -- "$suite" \
  -k conformance  # Compare Studio with the reference host
```

## Browser acceptance

`pnpm e2e` builds, then runs Playwright in Chromium.
Each worker starts `marimo-studio open` on `apps/e2e/fixtures/notebook.py`
with the pinned marimo and reads its links from `--json`. Proxies and static
servers listen on port 0.

| Spec                                            | Covers                                                                                                                                                   |
| ----------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `cells.spec.ts`                                 | Cell outputs, reruns, errors, duplicate and missing hosts                                                                                                |
| `values.spec.ts`                                | Selectors, declared values, JSON, Arrow, accept lists, readiness, undeclared names                                                                       |
| `outputs.spec.ts`                               | marimo's renderer, read-only outputs, relative URLs                                                                                                      |
| `controls.spec.ts`                              | Sliders, anywidget, table search, across pages, reruns, and reloads                                                                                      |
| `page-api.spec.ts`                              | `connect`, `run`, refused operations                                                                                                                     |
| `reconnect.spec.ts`                             | Resume by cursor                                                                                                                                         |
| `renders.spec.ts`                               | Typst PDFs, rerenders, regions                                                                                                                           |
| `shell.spec.ts`                                 | Views, Source saves, conflicts, failed builds, view creation, layouts                                                                                    |
| `origins.spec.ts`                               | Per-view origin isolation                                                                                                                                |
| `export.spec.ts`, `states.spec.ts`              | Exported folders from a static server, recorded state swaps                                                                                              |
| `in-browser.spec.ts`                            | Pyodide outputs, values, controls, and `run()`                                                                                                           |
| `serve-keep.spec.ts`, `serve-strip.spec.ts`     | `serve` behind a proxy with and without a path prefix                                                                                                    |
| `proxied-keep.spec.ts`, `proxied-strip.spec.ts` | Studio in `marimo edit` behind a proxy that drops cookies and rewrites `Origin` and `Host`, below a kept and a stripped prefix, framed by another origin |
| `providers.spec.ts`                             | Each built-in provider's default starter on every host                                                                                                   |

`providers.spec.ts` creates one view per built-in provider on
`apps/e2e/fixtures-starters/notebook.py` and checks it through `open`, a
recorded export, and a browser-host export. Its tests carry the `@providers`
tag. A provider whose starter is unavailable in the environment, such as
LaTeX without Tectonic, is skipped with the reason `marimo-studio starters`
gives. Run the matrix alone with every provider tool from pixi:

```sh
pixi run pnpm \
  --filter @marimo-studio/e2e \
  e2e \
  --grep @providers  # Run the provider matrix
```

## Distribution

`pnpm package` builds the wheel and source distribution, rebuilds the wheel
from the source distribution and requires the two to match, and runs
`packages/marimo-studio/tests/distribution/` against the archives and fresh
installed environments. The standard suite skips that folder, and
`scripts/package.ts` stops pytest's conftest loading at it, so the fixtures
of `tests/conftest.py` stay out of the installed environments.
[Releasing](releasing.md) lists the phases.

## Property and state-machine tests

An example test checks the cases its author thought of. A property test states
a contract for every input, and [Hypothesis](https://hypothesis.readthedocs.io/)
generates inputs and shrinks a failure to its smallest form. Use one where a
contract spans many inputs or many interleavings:

| Shape                                          | Write                                                                                    | Example                                             |
| ---------------------------------------------- | ---------------------------------------------------------------------------------------- | --------------------------------------------------- |
| A rule over a value: a rewrite, parser, budget | `@given` with a generator of realistic inputs and the rule written out as the oracle     | `tests/gateway/test_grants_properties.py`           |
| An owner whose callers interleave              | A `PortalMachine` (`tests/machines.py`) with one rule per caller action and `invariant`s | `tests/upstream/test_process_per_reader_machine.py` |
| A byte stream read in chunks                   | `@given` over the stream and its chunking, compared with the frames sent                 | `tests/upstream/test_frames_properties.py`          |

`PortalMachine` keeps one event loop alive for a Hypothesis
`RuleBasedStateMachine`. `enter` opens the owner on that loop, `soon` starts
a caller that holds the owner across rules, and `settle` runs every woken task
until each one waits again. Make one rule one step of the code between two
awaits, and model at least two callers wherever the owner serves more than
one. Hold slow exits open with an event the machine releases in a rule of
its own, so a stop that takes a while is a state the machine reaches.

TypeScript packages use Effect's own `Arbitrary` module. A model test
declares its commands as a tagged `Schema` union, draws a command list from
`Schema.Array(Command)`, and runs it against the module through the fake
server or host, as an `it.prop` or `it.effect.prop` of `@effect/vitest`:

| Contract                                                                   | Test                                                            |
| -------------------------------------------------------------------------- | --------------------------------------------------------------- |
| An author's draft changes only by their own action, and conflicts resolve  | `packages/studio/tests/Document.test.ts`                        |
| A new widget subscriber starts from a read and a bounded replay            | `packages/notebook/tests/Widgets.test.ts`                       |
| Every `ready()` call resolves once the page settles in `ready`             | `packages/presentation/tests/readiness.test.ts`                 |
| A connection reports down, lost, recovered, and idle as its history says   | `packages/presentation/tests/connection-lifecycle.test.ts`      |
| Hosts sharing a value read each retry on their own                         | `packages/presentation/tests/value-reads.test.ts`               |
| One Lens dock, of the stream's runtime, read while a Lens can appear       | `packages/presentation/tests/dock-lifecycle.test.ts`            |
| A render host shows its record's ready bundle, one event per entry         | `packages/presentation/tests/render-lifecycle.test.ts`          |
| A record lists exactly the operations the page reaches                     | `packages/hosts/tests/access.test.ts`                           |
| A stream resumed at any cursor reaches the state one connection reaches    | `packages/notebook/tests/State.properties.test.ts`              |
| Workspace events reduce purely, idempotently, and ignore unknown names     | `packages/studio/tests/State.properties.test.ts`                |
| The ranges the editor changes turn its text into the version on disk       | `packages/studio/tests/changedRanges.test.ts`                   |
| A cell host shows its state's result and fires each event once             | `packages/presentation/tests/cell-lifecycle-properties.test.ts` |
| A page reloads once, after its view publishes a new revision               | `packages/presentation/tests/revisions-properties.test.ts`      |
| The Preview frame on screen shows the place the user last left             | `packages/presentation/tests/preview-scroll-properties.test.ts` |
| The media store keeps the newest handles within its byte and count budgets | `packages/hosts/tests/MediaStore.test.ts`                       |
| Control values select the state marimo-export resolves                     | `packages/hosts/tests/Snapshot.test.ts`                         |
| Workspace records survive encoding                                         | `packages/protocol/tests/workspace/roundtrip.test.ts`           |

Draw inputs the way production meets them. An `operations` list comes from
what the upstream host offers, and a subset draws each member with even odds,
so large subsets appear as often as small ones. Before keeping a property
that found a bug, run it against the code without the fix and confirm it
fails with the counterexample it reported.

## Model checks

Run the [TLA+](https://lamport.azurewebsites.net/tla/tla.html) models when
changing how Studio saves edits, builds and publishes views, picks the view
the shell shows, replaces a preview, narrows a grant after a failed build,
follows a notebook stream, shows a control's value, or writes a notebook's
header beside marimo's editor. The
[tla](https://github.com/aidenybai/tla-ts) checker runs on Node and explores
every order of actions within each model's bounds. `pnpm test:frontend`
runs every model in `tests/model-check/` in CI.

```console
pnpm --filter @marimo-studio/model-check test
```

### Live editing

A save can reach disk before the browser receives its response. If the
author keeps typing and the response gets lost, the next read may contain
the earlier draft, even after a save of a newer draft lost its response as
well. Studio must recognize that write and save the newer draft against the
revision it just read.

[`LiveEdit.tla`](../tests/model-check/LiveEdit.tla) separates the steps
that can overlap. Keep each action aligned with its owner.

| Actions                                                           | Owner                                                                                                                                                   |
| ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Edit`, `Save`, `LoseResponse`, `Acknowledge`, `Refuse`, `Reread` | [Document](../packages/studio/src/Document.ts) keeps the draft while a write or a later read confirms the saved text.                                   |
| `Reload`                                                          | [SourceEditor](../packages/studio/src/ui/SourceEditor.tsx) takes a version from disk outside its undo history, which keeps the author's edits undoable. |
| `Withdraw`, `Relist`                                              | [Shell](../packages/studio/src/Shell.ts) keeps the tab of a pending draft whose record left, through `State.hold` and `State.sourceDocuments`.          |
| `AgentWrite`, `AgentRemove`                                       | A second writer, such as a coding agent, writes, removes, or renames the file.                                                                          |
| `Commit`                                                          | [Authoring](../packages/marimo-studio/src/marimo_studio/_workspace_api/authoring.py) writes the file and requests a refresh before answering.           |
| `Build`, `Finish`                                                 | [Development](../packages/marimo-studio/src/marimo_studio/_workspace_api/development.py) coalesces changes and retains the last publication on failure. |
| `Launch`, `Ready`, `Late`                                         | [Preview](../packages/studio/src/Preview.ts) keeps the visible frame until its current replacement announces itself.                                    |

Run the three-edit model directly to see the state count or a failing trace.

```console
pnpm --filter @marimo-studio/model-check model:live-edit
```

The [test](../tests/model-check/live-edit.test.ts) explores up to seven
distinct edits with a valid page throughout, an invalid intermediate edit,
or an invalid final edit, and three edits with up to two agent actions,
which reaches a write and a removal interleaved with lost answers,
conflicts, builds, and frames. `DraftNeverHidden` requires a pending draft
to keep its tab, and `OwnEditsUndoable` requires every edit the author typed
to stay undoable. `Converges` requires the last edit to reach disk, or to
stand as a conflict on screen, and the preview to show the last successful
publication once work settles. It assumes finite edits and agent actions,
and services that eventually respond or report a lost response. The replay
drives an agent's removal as a deletion and as a rename. The model treats the autosave delay as a choice
of when to start a write. [Document tests](../packages/studio/tests/Document.test.ts)
cover the clock, undo, and competing disk edits.

When adding a race, use `reach` to find an execution that reaches it. Replay
the trace against the owning transitions and check the draft and visible
revision after each step. Break the relevant guard with a model constant
and require the specific invariant or progress property to fail. Drive the
same failure through [the browser](../apps/e2e/tests/shell.spec.ts) when
the order of network replies or frame loads matters.

### Builds under continuous edits

[`BuildProgress.tla`](../tests/model-check/BuildProgress.tla) models the
development loop's builds of one view and the startup build of `serve`
while edits never stop. Booleans stand for "changed since", so unbounded
edits stay finite. Every source is valid. `FailedMeansInvalid` and
`ServeSurvivesEdits` hold because a build publishes the snapshot it copied,
`PublishedWhole` because it builds that snapshot and not the live project,
and the property `PublishesWhileEditing` requires builds to keep publishing.
`Mutation = "discardChanged"` discards a build whose sources changed and
violates the first three, and `"liveInputs"` violates `PublishedWhole`.
[Build tests](../packages/marimo-studio/tests/artifacts/test_build_lifecycle.py)
and [development tests](../packages/marimo-studio/tests/workspace_api/test_development.py)
check the same contracts on the Python owners.

### The view the shell shows

[`ShownView.tla`](../tests/model-check/ShownView.tla) models a person
picking views while an agent creates, removes, and renames views and
changes the default with the CLI, in a notebook that starts with views or
without, and with or without a view in `?view=`. `Snapshot` delivers the
workspace stream's records, and the step that applies each change also
decides the view the shell holds open. `seen` is the view the person looks
at, and `ShownFollowsPerson` requires the shell to show it. Only the
person's pick, the removal of that view, or the arrival of the view
`?view=` names changes `seen`. `Mutation = "followDefault"` never holds a
view open, and `"recordAfterRender"` records it in a step after the one
that showed it, as an effect after a render does, so a default change
between the two moves the person. The
[test](../tests/model-check/shown-view.test.ts) requires both mutations to
fail and replays traces through the shell's atoms with
`packages/studio/tests/atoms.ts`, checking the shown view after each step.

Run a module on its own with the checker:

```console
pnpm --filter @marimo-studio/model-check exec \
  tla BuildProgress.tla -config BuildProgress.cfg -noTE
```

### Grants after a failed build

[`Grants.tla`](../tests/model-check/Grants.tla) models a page's grant while
an agent rewrites `view.toml` under `open`: writes that the build may fail
on, a manifest Studio cannot read, builds that publish or keep the last
publication, and the page's open streams. `GrantWithinDisk` and
`StreamsWithinDisk` require that once a build settles, neither a request nor
an open stream holds a capability the file on disk withholds.
`FailureKeepsNamed` requires a failed build whose file names every published
capability to keep the grant. Each action names the code it stands for,
`_build_sync`, `_narrowing`, `served_grant`, and `ViewOrigin._stream_grant`.
The [test](../tests/model-check/grants.test.ts) checks the model, reaches
a narrowed page and its reopened stream, and requires each broken variant,
set through `Mutation`, to violate the invariant it names.
[`test_failed_build_grant.py`](../packages/marimo-studio/tests/gateway/test_failed_build_grant.py)
drives the same edits through a view's origin.

### Notebook streams

`HostStream.tla` models a page that follows a notebook stream: the host's
retained log, `reset`, and runtimes that start and stop, `Client.follow`'s
cursor and records, and the widget state `Widgets` reads and replays. Its
contracts are that a new widget subscriber starts from the state of a
runtime the page's records hold, and that a caught-up page holds the host's
runtime. The test checks three things:

- The model as the code behaves satisfies every invariant in `HostStream.cfg`.
- Witness scenarios are reachable, so a pass is not vacuous. A witness adds
  `Witness == ~(scenario)` and expects the checker to violate it.
- Each broken variant, set through a constant such as `Widgets = "reset"`,
  violates the invariant it names, with a path the test asserts.

Each action names the code it stands for. When a change touches
`packages/notebook/src/Client.ts`, `Notebook.ts`, `State.ts`, or
`Widgets.ts`, follow the [`verify-host-stream`](../.agents/skills/verify-host-stream/SKILL.md)
skill to bring the model in line and check it again. `pnpm --filter
@marimo-studio/model-check model` runs the checker on its own and prints a
counterexample as a numbered list of states.

### Header writes beside marimo's editor

[`NotebookWatch.tla`](../tests/model-check/NotebookWatch.tla) models a
notebook open in marimo's editor while `view create`, `view default`, or a
rename or removal of the default view rewrites its script header. `Mode`
picks marimo with or without `--watch`, and `Guard` the check Studio ships,
which writes only while the host's `etag` equals its `saved_etag`.
`CellEditNotLost` requires every cell edit to survive. The
[test](../tests/model-check/notebook-watch.test.ts) shows that without
`--watch` nothing is lost, that without the check `--watch` reloads over an
unsaved edit, and that with the check only an edit typed between Studio's
write and marimo's reload is lost, which Studio cannot close because marimo
owns its watcher.

### Controls

Two pages can set one control at nearly the same time. marimo applies the
values in order, and each page learns the result only by reading the widget
state after the run a value causes. No read says which request its value
came from, so a page compares values with its own pending edits.

[`Controls.tla`](../tests/model-check/Controls.tla) models the pages' sends,
the host's answers, the runtime applying values in order, the reads after
each run, and `WidgetUpdates`, which decides what each page's control shows.
`Converged` requires every page to show the runtime's value once nothing is
on its way and every wait has ended. `Prompt` requires it before the waits
end too, unless the runtime's value is one of the page's own pending
values. `OwnValueStays` keeps a page that alone sets the control on its
newest value while the runtime catches up.

[`controls.test.ts`](../tests/model-check/controls.test.ts) checks the
model, replays checker traces through each page's `WidgetUpdates`, and
breaks one guard per `Mutation` value. The model's pages all show the
control. Which pages read a control at all is a rule with no timing, and
`gateway/test_disclosure_properties.py` checks it beside the other content
a grant names. Run the checker on its own with:

```console
pnpm --filter @marimo-studio/model-check exec tla Controls.tla -config Controls.cfg -noTE
```

## Frontend models

[tear](https://github.com/anomalyco/tear) explores a TypeScript module the
way its callers meet it. A model test lists the steps callers can take, and
tear picks them, schedules the module's fibers, answers its HTTP requests,
and moves time, then checks the model's invariants after every step. Use one
where callers overlap through requests, retries, or timers, so the order of
their steps decides the outcome:

```console
pnpm test:tear
```

| Contract                                                                                                                         | Model                                           |
| -------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------- |
| A command keeps its key across an uncertain answer within its retry window, and a mutation sends one request at a time           | `packages/notebook/tests/Client.system.ts`      |
| The page enters `ready` only once its hosts settle and its current connection is live, and a replaced connection reports nothing | `packages/presentation/tests/readiness.tear.ts` |

tear runs model tests in [Bun](https://bun.sh/), a JavaScript runtime that
pixi installs with the other system tools, so `pnpm test:tear` runs each
package's `test:tear` script through `pixi run`. A `*.system.ts` model drives
an Effect module through `effectHost` from `@anomaly/tear/host/effect`, which
builds the module's layer over tear's HTTP client and clock. A `*.tear.ts`
model drives a class through `host` from `@anomaly/tear/mbt`.

A failure prints the steps that broke an invariant and a replay token. Rerun
that trial from the package folder:

```sh
model=tests/readiness.tear.ts     # File containing the model
test_name=presentation-readiness  # Failing test
token=REPLAY_TOKEN                # Paste the token from the failure

pixi run pnpm exec tear test "$model" \
  --test "$test_name" \
  --replay "$token"
```

## Write a test

- Assert supported behavior through the consumer's boundary. One contract per
  test, named for the behavior.
- Wait on observable readiness: `anyio.Event`, a stream's `ready`, an
  element's `data-state`, Effect `Deferred` or `Queue`. No sleeps.
- Inject time: Python owners take a clock callable, such as `Receipts(clock=...)`,
  and TypeScript uses `TestClock`.
- A new adapter runs its port's kit. A new upstream-facing behavior gets a
  live case.
