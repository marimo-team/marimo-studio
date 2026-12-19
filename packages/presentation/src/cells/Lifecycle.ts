/**
 * The lifecycle of one `<marimo-cell>` host, as pure data.
 *
 * `observe` reads what the host's target looks like in the notebook's state,
 * and `transition` folds that observation into the host's state and returns
 * the effects the element performs: what to render and which events to
 * dispatch. Neither touches the DOM.
 *
 * A host keeps the result it shows until its cell's next execution sets an
 * output, so a rerun shows `stale` over the previous result rather than an
 * empty host.
 *
 * @module
 */
import type * as Notebook from "@marimo-studio/notebook/Notebook";
import type * as S from "@marimo-team/host-protocol/Schemas";

import * as State from "@marimo-studio/notebook/State";
import { Data } from "effect";
import { AsyncResult } from "effect/reactivity";

import type { Source } from "../Lens.ts";
import type { Problem } from "../problems.ts";
import type { Phase } from "../Readiness.ts";

import { describe } from "../problems.ts";
import { pending } from "../values/Target.ts";

type Media = typeof S.Media.Type;
type Console = typeof S.Console.Type;

/** Why a host shows an error instead of a result. */
export interface Failure extends Problem {
  /** The traceback the runtime rendered, when the cell raised. */
  readonly traceback: Media | null;
}

/** A result as the host shows it. */
export interface Shown {
  /** The cell whose execution this is, or null for a failure the host reports itself. */
  readonly cellId: string | null;
  readonly executionId: string | null;
  readonly media: Media | null;
  readonly console: ReadonlyArray<Console>;
  readonly failure: Failure | null;
}

/** What the host's target looks like in the notebook's current state. */
export type Observation = Data.TaggedEnum<{
  /** The notebook has not reached its first `ready`. */
  Connecting: {};
  /** The host cannot show its target. */
  Unavailable: { readonly failure: Failure };
  /** The target has no cell, or the cell has no result and nothing runs. */
  Missing: {};
  /** The cell's next result is on its way: its execution has not set an output yet. */
  Pending: { readonly cellId: string };
  /** The cell's latest execution and what it shows so far. */
  Result: {
    readonly runtimeId: string | null;
    readonly shown: Shown;
    readonly completed: boolean;
  };
}>;
export const Observation = Data.taggedEnum<Observation>();

/** The host's lifecycle phase, as `data-state` reports it. */
export type HostState = Data.TaggedEnum<{
  Connecting: { readonly readied: boolean };
  Loading: { readonly readied: boolean };
  Stale: { readonly readied: boolean; readonly shown: Shown };
  Ready: { readonly shown: Shown };
  Missing: { readonly readied: boolean };
  Failed: { readonly readied: boolean; readonly failure: Failure; readonly shown: Shown | null };
}>;
export const HostState = Data.taggedEnum<HostState>();

const phases = {
  Connecting: "connecting",
  Loading: "loading",
  Stale: "stale",
  Ready: "ready",
  Missing: "missing",
  Failed: "error",
} as const satisfies Record<HostState["_tag"], Phase>;

export const phase = (state: HostState): Phase => phases[state._tag];

export type Message = Data.TaggedEnum<{
  /** The target was observed in a new notebook state. */
  Observed: { readonly observation: Observation };
  /** The host's `name` changed, so it starts over with its new target. */
  Retargeted: {};
  /** The host left the document, which emptied it. */
  Released: {};
}>;
export const Message = Data.taggedEnum<Message>();

/** The fields of a host event, before the element adds the host's `name`. */
export interface Detail {
  readonly cellId?: string | undefined;
  readonly runtimeId?: string | undefined;
  readonly outputMime?: string | undefined;
  readonly code?: string | undefined;
  readonly message?: string | undefined;
  readonly hint?: string | undefined;
}

export type Effect = Data.TaggedEnum<{
  /** Show this result in place of what the host shows. */
  Render: { readonly shown: Shown };
  /** Empty the host. */
  Clear: {};
  Dispatch: {
    readonly type: "marimo-cell-ready" | "marimo-cell-updated" | "marimo-cell-error";
    readonly detail: Detail;
  };
}>;
export const Effect = Data.taggedEnum<Effect>();

/** A host's next state and the effects that take it there. */
export interface Step {
  readonly state: HostState;
  readonly effects: ReadonlyArray<Effect>;
}

export const initial: HostState = HostState.Connecting({ readied: false });

const shownOf = (state: HostState): Shown | null => {
  switch (state._tag) {
    case "Stale":
    case "Ready":
      return state.shown;
    case "Failed":
      return state.shown;
    default:
      return null;
  }
};

/** The cell whose output the host shows, as Lens names it, or null while it shows none. */
export const source = (state: HostState): Source | null => {
  const cellId = shownOf(state)?.cellId ?? null;
  return cellId === null ? null : { cellId, selector: null, output: true };
};

const readiedOf = (state: HostState): boolean => state._tag === "Ready" || state.readied;

const sameMedia = (a: Media | null, b: Media | null) =>
  a === b || (a !== null && b !== null && a.mimetype === b.mimetype && a.data === b.data);

const sameFailure = (a: Failure | null, b: Failure | null) =>
  a === b ||
  (a !== null &&
    b !== null &&
    a.code === b.code &&
    a.message === b.message &&
    sameMedia(a.traceback, b.traceback));

const sameShown = (a: Shown | null, b: Shown | null) =>
  a === b ||
  (a !== null &&
    b !== null &&
    a.executionId === b.executionId &&
    sameMedia(a.media, b.media) &&
    sameFailure(a.failure, b.failure) &&
    a.console.length === b.console.length &&
    a.console.every((entry, index) => entry === b.console[index]));

const render = (previous: Shown | null, next: Shown): ReadonlyArray<Effect> =>
  sameShown(previous, next) ? [] : [Effect.Render({ shown: next })];

const failureDetail = (failure: Failure, context: Detail = {}): Detail => ({
  ...context,
  code: failure.code,
  message: failure.message,
  hint: failure.hint,
});

const fail = (
  state: HostState,
  failure: Failure,
  shown: Shown | null,
  context: Detail = {},
): Step => {
  const entering = state._tag !== "Failed" || !sameFailure(state.failure, failure);
  const visible: Shown = shown ?? {
    cellId: null,
    executionId: null,
    media: null,
    console: [],
    failure,
  };
  return {
    state: HostState.Failed({ readied: readiedOf(state), failure, shown: visible }),
    effects: [
      ...render(shownOf(state), visible),
      ...(entering
        ? [Effect.Dispatch({ type: "marimo-cell-error", detail: failureDetail(failure, context) })]
        : []),
    ],
  };
};

/** Fold one message into the host's state. */
export function transition(state: HostState, message: Message): Step {
  if (message._tag === "Retargeted") {
    return { state: initial, effects: shownOf(state) === null ? [] : [Effect.Clear()] };
  }
  if (message._tag === "Released") {
    return { state: HostState.Connecting({ readied: readiedOf(state) }), effects: [] };
  }
  const observation = message.observation;
  const shown = shownOf(state);
  const readied = readiedOf(state);
  switch (observation._tag) {
    case "Connecting":
      return {
        state:
          shown === null ? HostState.Connecting({ readied }) : HostState.Stale({ readied, shown }),
        effects: [],
      };
    case "Unavailable":
      return fail(state, observation.failure, null);
    case "Missing":
      return {
        state: HostState.Missing({ readied }),
        effects: shown === null ? [] : [Effect.Clear()],
      };
    case "Pending":
      return {
        state:
          shown === null ? HostState.Loading({ readied }) : HostState.Stale({ readied, shown }),
        effects: [],
      };
    case "Result": {
      const next = observation.shown;
      const context: Detail = {
        cellId: next.cellId ?? undefined,
        runtimeId: observation.runtimeId ?? undefined,
      };
      if (!observation.completed) {
        return { state: HostState.Stale({ readied, shown: next }), effects: render(shown, next) };
      }
      if (next.failure !== null) {
        return fail(state, next.failure, next, context);
      }
      const changed = !sameShown(shown, next);
      const entering = state._tag !== "Ready";
      return {
        state: HostState.Ready({ shown: next }),
        effects: [
          ...render(shown, next),
          ...(entering || changed
            ? [
                Effect.Dispatch({
                  type: readied ? "marimo-cell-updated" : "marimo-cell-ready",
                  detail: { ...context, outputMime: next.media?.mimetype },
                }),
              ]
            : []),
        ],
      };
    }
  }
}

type Outcome = typeof S.ExecutionOutcome.Type;
type ExecutionError = Extract<Outcome, { readonly kind: "failed" }>["error"];

/**
 * An exception as `Name: message`. A page receives the message of a cell it
 * does not show as empty, so the name stands alone then.
 */
const errorText = (error: ExecutionError) => {
  const name = error.name ?? "";
  if (error.message === "") {
    return name === "" ? "an exception" : name;
  }
  return name === "" ? error.message : `${name}: ${error.message}`;
};

/** Where the author reads an exception the page received without its message. */
const WITHHELD_HINT = "Open the notebook in marimo to read the full error.";

/**
 * Why a skipped cell did not run, from the cells its outcome names: the
 * cell's name when it has one, and its exception when its latest execution
 * raised one.
 */
const skipped = (
  state: State.State,
  cellId: string | null,
  outcome: Extract<Outcome, { readonly kind: "skipped" }>,
): Pick<Failure, "message" | "hint"> => {
  for (const related of outcome.related) {
    if (related.cell_id === cellId) {
      continue;
    }
    const name = state.document?.cells.find((cell) => cell.id === related.cell_id)?.name;
    const named = name !== undefined && name !== "" && name !== "_";
    const who = named ? `cell “${name}”` : "an earlier cell";
    const execution = State.latestExecution(state, related.cell_id);
    const cause =
      execution?.state.status === "completed" && execution.state.outcome.kind === "failed"
        ? execution.state.outcome.error
        : null;
    if (cause !== null) {
      return {
        message: `This cell did not run because ${who} raised ${errorText(cause)}.`,
        hint: cause.message === "" ? WITHHELD_HINT : undefined,
      };
    }
    if (named && outcome.message !== "") {
      return { message: `${outcome.message} (${who}).` };
    }
  }
  return { message: outcome.message === "" ? "This cell did not run." : outcome.message };
};

const outcomeFailure = (
  state: State.State,
  cellId: string | null,
  outcome: Outcome,
): Failure | null => {
  switch (outcome.kind) {
    case "succeeded":
      return null;
    case "failed":
      return {
        code: "execution-failed",
        message: errorText(outcome.error),
        hint: outcome.error.message === "" ? WITHHELD_HINT : undefined,
        traceback: outcome.error.traceback,
      };
    case "cancelled":
      return {
        code: "execution-cancelled",
        message: "The cell's execution was cancelled.",
        traceback: null,
      };
    case "skipped":
      return { code: "execution-skipped", ...skipped(state, cellId, outcome), traceback: null };
  }
};

/** What a host for `name` shows, given the notebook's state. */
export function observe(input: {
  readonly result: AsyncResult.AsyncResult<State.State, Notebook.StreamError>;
  readonly name: string | null;
}): Observation {
  const { result, name } = input;
  if (name === null || name === "") {
    return Observation.Unavailable({
      failure: {
        code: "cell-name-missing",
        message: "A <marimo-cell> needs the name of a notebook cell.",
        traceback: null,
      },
    });
  }
  if (AsyncResult.isFailure(result) && !result.waiting) {
    return Observation.Unavailable({
      failure: { ...describe(result.cause), traceback: null },
    });
  }
  const value = AsyncResult.value(result);
  if (value._tag === "None") {
    return Observation.Connecting();
  }
  const state = value.value;
  const cell = State.cell(state, name);
  if (cell === undefined) {
    return Observation.Missing();
  }
  const execution = State.latestExecution(state, cell.id);
  if (execution === undefined) {
    // A rerun removes the cell's execution before the next one appears, while
    // its run is already queued or running.
    return pending(state) ? Observation.Pending({ cellId: cell.id }) : Observation.Missing();
  }
  const output = State.output(state, execution.id);
  const completed = execution.state.status === "completed";
  const logs = State.console(state, execution.id);
  // The next result has not arrived while the execution runs with a cleared
  // output, as marimo clears it at the start, or while a rerun has removed
  // the output of the execution it is about to remove.
  const replacing = output === undefined && pending(state);
  if ((output?.media ?? null) === null && logs.length === 0 && (!completed || replacing)) {
    return Observation.Pending({ cellId: cell.id });
  }
  return Observation.Result({
    runtimeId: execution.runtime_id,
    completed,
    shown: {
      cellId: cell.id,
      executionId: execution.id,
      media: output?.media ?? null,
      console: logs,
      failure:
        execution.state.status === "completed"
          ? outcomeFailure(state, cell.id, execution.state.outcome)
          : null,
    },
  });
}
