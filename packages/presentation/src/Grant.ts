/**
 * What a page's grant shows of its notebook: the results of the cells its
 * hosts and `view.toml` name, and tracebacks with `code`.
 *
 * `layer` cuts the notebook's state once, before a host or the page API reads
 * it, so a view shows the same on a served, recorded, or in-browser page. A
 * host that runs the notebook in the page holds more than the page shows.
 *
 * @module
 */
import type * as State from "@marimo-studio/notebook/State";

import * as Notebook from "@marimo-studio/notebook/Notebook";
import { Effect, Layer } from "effect";
import { AsyncResult, Atom } from "effect/reactivity";

export interface Grant {
  /** The names of the cells whose results the page shows, or null for every cell. */
  readonly cells: ReadonlySet<string> | null;
  /** Whether the page shows tracebacks. */
  readonly code: boolean;
}

/** Whether the page shows the results of the cell named `name`. */
export const shows = ({ cells }: Grant, name: string): boolean => cells === null || cells.has(name);

/** The media type of the traceback marimo writes to a failing cell's console. */
const TRACEBACK = "application/vnd.marimo+traceback";

type Execution = State.State["executions"][string];

/** `execution` with an error text cut to what the page shows. */
const cutError = (execution: Execution, visible: boolean, code: boolean): Execution => {
  const { state } = execution;
  if (state.status !== "completed" || state.outcome.kind !== "failed") {
    return execution;
  }
  const { error } = state.outcome;
  const text = {
    message: visible ? error.message : "",
    traceback: visible && code ? error.traceback : null,
  };
  return {
    ...execution,
    state: { ...state, outcome: { kind: "failed", error: { ...error, ...text } } },
  };
};

const filter = <A>(records: Readonly<Record<string, A>>, keep: (record: A) => boolean) =>
  Object.fromEntries(Object.entries(records).filter(([, record]) => keep(record)));

/** `state` without the output, console, and error text the page does not show. */
const cut = (state: State.State, grant: Grant): State.State => {
  const names = new Map<string, string>(state.document?.cells.map((cell) => [cell.id, cell.name]));
  const visible = (execution: Execution | undefined) => {
    const name = names.get(execution?.cell_id ?? "");
    return name !== undefined && shows(grant, name);
  };
  const shown = (item: { readonly execution_id: string }) =>
    visible(state.executions[item.execution_id]);
  return {
    ...state,
    executions: Object.fromEntries(
      Object.entries(state.executions).map(([id, execution]) => [
        id,
        cutError(execution, visible(execution), grant.code),
      ]),
    ),
    outputs: filter(state.outputs, shown),
    consoles: filter(
      state.consoles,
      (item) =>
        shown(item) &&
        (grant.code || item.content.kind === "text" || item.content.media.mimetype !== TRACEBACK),
    ),
  };
};

/** The notebook in context, whose state holds what the page shows. */
export const layer = (grant: Grant): Layer.Layer<Notebook.Service, never, Notebook.Service> =>
  Layer.effect(
    Notebook.Service,
    Effect.map(Notebook.Service, (notebook) => {
      // A state that only reconnects keeps its identity, as hosts expect.
      const states = new WeakMap<State.State, State.State>();
      const cutOnce = (state: State.State) => {
        const known = states.get(state) ?? cut(state, grant);
        states.set(state, known);
        return known;
      };
      return Notebook.Service.of({
        ...notebook,
        state: Atom.map(notebook.state, AsyncResult.map(cutOnce)),
      });
    }),
  );
