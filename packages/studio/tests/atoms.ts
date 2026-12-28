/**
 * The shell's atoms over workspace records a test sets, without a server.
 *
 * @module
 */
import { Effect, Layer, Option, Stream } from "effect";
import { AsyncResult, Atom, AtomRegistry } from "effect/reactivity";

import type * as State from "../src/State.ts";

import * as Shell from "../src/Shell.ts";
import * as Workspace from "../src/Workspace.ts";

export interface Atoms {
  /** Replace the records the workspace stream holds. */
  readonly records: (records: State.State) => void;
  /** The name of the view the shell shows, or null before it shows one. */
  readonly shown: () => string | null;
  /** Choose `view` in `?view=`, as the view menu does. */
  readonly choose: (view: string) => void;
  /** Open view `view`'s Code pane, and read the path of the document it shows. */
  readonly source: (view: string) => () => string | null;
  readonly dispose: () => void;
}

export function atoms(): Atoms {
  const state = Atom.make<AsyncResult.AsyncResult<State.State, Workspace.StreamError>>(
    AsyncResult.initial(),
  );
  // The atoms these tests read reach only the workspace's records.
  const unused = Effect.die(new Error("The test workspace answers no commands."));
  const service: Workspace.Interface = {
    state,
    current: Effect.succeed(Option.none()),
    changes: Stream.empty,
    sources: unused,
    addSource: () => unused,
    openSource: () => unused,
    providers: unused,
    starters: unused,
    createView: () => unused,
    updateView: () => unused,
    deleteView: () => unused,
    launchView: () => unused,
    readDocument: () => unused,
    writeDocument: () => unused,
  };
  const shell = Shell.make(Layer.succeed(Workspace.Service, service));
  const registry = AtomRegistry.make();
  const mounted = [registry.mount(shell.shown)];
  const shown = () => {
    const result = registry.get(shell.shown);
    return AsyncResult.isSuccess(result) ? (result.value?.name ?? null) : null;
  };
  return {
    records: (records) => registry.set(state, AsyncResult.success(records)),
    shown,
    choose: (view) => registry.set(shell.chosen, view),
    source: (view) => {
      mounted.push(registry.mount(shell.tab(view)));
      return () => registry.get(shell.tab(view));
    },
    dispose: () => {
      for (const unmount of mounted) {
        unmount();
      }
      registry.dispose();
    },
  };
}
