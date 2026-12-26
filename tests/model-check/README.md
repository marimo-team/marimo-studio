# Model checks

[TLA+](https://lamport.azurewebsites.net/tla/tla.html) models of the places where
Studio's steps can overlap. [Tests](../../development_docs/testing.md#model-checks)
says when to run them.

## Live editing

A save can reach disk before the browser receives its response. If the
author keeps typing and the response gets lost, the next read may contain
the earlier draft, even after a save of a newer draft lost its response as
well. Studio must recognize that write and save the newer draft against the
revision it just read. After a failed save the shell sends the draft again
every five seconds, once it has read a file whose revision changed.

[`LiveEdit.tla`](./LiveEdit.tla) separates the steps
that can overlap. Keep each action aligned with its owner.

| Actions                                                                          | Owner                                                                                                                                                      |
| -------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Edit`, `Save`, `LoseResponse`, `LoseRequest`, `Acknowledge`, `Refuse`, `Reread` | [Document](../../packages/studio/src/Document.ts) keeps the draft while a write or a later read confirms the saved text.                                   |
| `Reload`                                                                         | [SourceEditor](../../packages/studio/src/ui/SourceEditor.tsx) takes a version from disk outside its undo history, which keeps the author's edits undoable. |
| `Withdraw`, `Relist`                                                             | [Shell](../../packages/studio/src/Shell.ts) keeps the tab of a pending draft whose record left, through `State.hold` and `State.sourceDocuments`.          |
| `AgentWrite`, `AgentRemove`                                                      | A second writer, such as a coding agent, writes, removes, or renames the file.                                                                             |
| `Commit`                                                                         | [Authoring](../../packages/marimo-studio/src/marimo_studio/_workspace_api/authoring.py) writes the file and requests a refresh before answering.           |
| `Build`, `Finish`                                                                | [Development](../../packages/marimo-studio/src/marimo_studio/_workspace_api/development.py) coalesces changes and retains the last publication on failure. |
| `Launch`, `Ready`, `Late`                                                        | [Preview](../../packages/studio/src/Preview.ts) keeps the visible frame until its current replacement announces itself.                                    |

Run the three-edit model directly to see the state count or a failing trace.

```console
pnpm --filter @marimo-studio/model-check model:live-edit
```

The [test](./live-edit.test.ts) explores up to seven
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
of when to start a write. [Document tests](../../packages/studio/tests/Document.test.ts)
cover the clock, undo, and competing disk edits.

When adding a race, use `reach` to find an execution that reaches it. Replay
the trace against the owning transitions and check the draft and visible
revision after each step. Break the relevant guard with a model constant
and require the specific invariant or progress property to fail. Drive the
same failure through [the browser](../../apps/e2e/tests/shell.spec.ts) when
the order of network replies or frame loads matters.

## Builds under continuous edits

[`BuildProgress.tla`](./BuildProgress.tla) models the
development loop's builds of one view and the startup build of `serve`
while edits never stop. Booleans stand for "changed since", so unbounded
edits stay finite. Every source is valid. `FailedMeansInvalid` and
`ServeSurvivesEdits` hold because a build publishes the copy it made,
`PublishedWhole` because it builds that copy and not the live project,
and the property `PublishesWhileEditing` requires builds to keep publishing.
`Mutation = "discardChanged"` discards a build whose sources changed and
violates the first three, and `"liveInputs"` violates `PublishedWhole`.
[Build tests](../../packages/marimo-studio/tests/artifacts/test_build_lifecycle.py)
and [development tests](../../packages/marimo-studio/tests/workspace_api/test_development.py)
check the same contracts on the Python owners.

## The view the shell shows

[`ShownView.tla`](./ShownView.tla) models a person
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
[test](./shown-view.test.ts) requires both mutations to
fail and replays traces through the shell's atoms with
`packages/studio/tests/atoms.ts`, checking the shown view after each step.

Run a module on its own with the checker:

```console
pnpm --filter @marimo-studio/model-check exec \
  tla BuildProgress.tla -config BuildProgress.cfg -noTE
```

## Grants after a failed build

[`Grants.tla`](./Grants.tla) models a page's grant while
an agent rewrites `view.toml` under `open`: writes that the build may fail
on, a manifest Studio cannot read, builds that publish or keep the last
publication, and the page's open streams. `GrantWithinDisk` and
`StreamsWithinDisk` require that once a build settles, neither a request nor
an open stream holds a capability the file on disk withholds.
`FailureKeepsNamed` requires a failed build whose file names every published
capability to keep the grant. Each action names the code it stands for,
`_build_sync`, `_narrowing`, `served_grant`, and `ViewOrigin._stream_grant`.
The [test](./grants.test.ts) checks the model, reaches
a narrowed page and its reopened stream, and requires each broken variant,
set through `Mutation`, to violate the invariant it names.
[`test_failed_build_grant.py`](../../packages/marimo-studio/tests/gateway/test_failed_build_grant.py)
drives the same edits through a view's origin.

## Notebook streams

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
`Widgets.ts`, follow the [`verify-host-stream`](../../.agents/skills/verify-host-stream/SKILL.md)
skill to bring the model in line and check it again. `pnpm --filter
@marimo-studio/model-check model` runs the checker on its own and prints a
counterexample as a numbered list of states.

## Controls

Two pages can set one control at nearly the same time. marimo applies the
values in order, and each page learns the result only by reading the widget
state after the run a value causes. No read says which request its value
came from, so a page compares values with its own pending edits.

[`Controls.tla`](./Controls.tla) models the pages' sends,
the host's answers, the runtime applying values in order, the reads after
each run, and `WidgetUpdates`, which decides what each page's control shows.
`Converged` requires every page to show the runtime's value once nothing is
on its way and every wait has ended. `Prompt` requires it before the waits
end too, unless the runtime's value is one of the page's own pending
values. `OwnValueStays` keeps a page that alone sets the control on its
newest value while the runtime catches up.

[`controls.test.ts`](./controls.test.ts) checks the
model, replays checker traces through each page's `WidgetUpdates`, and
breaks one guard per `Mutation` value. Run the checker on its own with:

```console
pnpm --filter @marimo-studio/model-check exec tla Controls.tla -config Controls.cfg -noTE
```
