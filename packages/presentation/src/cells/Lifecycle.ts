/**
 * The lifecycle of one `<marimo-cell>` element, as pure data.
 *
 * `observe` reads what the element's target looks like in the notebook's state,
 * and `transition` folds that observation into the host's state and returns
 * the effects the element performs: what to render and which events to
 * dispatch. Neither touches the DOM.
 *
 * An element keeps the result it shows until its cell's next execution sets an
 * output, so a rerun shows `updating` over the previous result rather than
 * an empty element.
 *
 * @module
 */
import type { Freshness } from "@marimo-studio/notebook/Freshness";
import type * as Notebook from "@marimo-studio/notebook/Notebook";
import type * as S from "@marimo-team/host-protocol/Schemas";

import { forState } from "@marimo-studio/notebook/Freshness";
import * as State from "@marimo-studio/notebook/State";
import { Data } from "effect";
import { AsyncResult } from "effect/reactivity";

import type { Grant } from "../Grant.ts";
import type { Source } from "../Lens.ts";
import type { Problem } from "../problems.ts";
import type { Phase } from "../Readiness.ts";

import { shows } from "../Grant.ts";
import { describe } from "../problems.ts";
import { pending } from "../values/Target.ts";

type Media = typeof S.Media.Type;
type Console = typeof S.Console.Type;

/** Why an element shows an error instead of a result. */
export interface Failure extends Problem {
  /** The traceback the runtime rendered, when the cell raised. */
  readonly traceback: Media | null;
}

/** A result as the element shows it. */
export interface Shown {
  /** The cell whose execution this is, or null for a failure the host reports itself. */
  readonly cellId: string | null;
  readonly executionId: string | null;
  readonly media: Media | null;
  readonly console: ReadonlyArray<Console>;
  readonly failure: Failure | null;
}

/** What the element's target looks like in the notebook's current state. */
export type Observation = Data.TaggedEnum<{
  /** The notebook has not reached its first `ready`. */
  Connecting: {};
  /** The element cannot show its target. */
  Unavailable: { readonly failure: Failure };
  /**
   * The target has no cell, or the cell has no result and nothing runs. `ran`
   * tells whether any cell of the notebook has a result.
   */
  Missing: { readonly ran: boolean };
  /** The cell's next result is on its way: its execution has not set or cleared an output yet. */
  Pending: {
    readonly cellId: string;
    /** The execution on its way, or null before the host names it. */
    readonly executionId: string | null;
    /** What that execution has printed. */
    readonly console: ReadonlyArray<State.State["consoles"][string]>;
    /** The cell's previous result, or null when the host does not keep one. */
    readonly previous: Shown | null;
  };
  /** The cell's latest execution and what it shows so far. */
  Result: {
    readonly runtimeId: string | null;
    readonly shown: Shown;
    readonly completed: boolean;
    /** The execution's freshness, or null while it runs. */
    readonly freshness: Freshness | null;
  };
}>;
export const Observation = Data.taggedEnum<Observation>();

/** The element's lifecycle phase, as `data-state` reports it. */
export type HostState = Data.TaggedEnum<{
  Connecting: { readonly readied: boolean };
  Loading: { readonly readied: boolean };
  Updating: {
    readonly readied: boolean;
    readonly shown: Shown;
    readonly freshness: Freshness | null;
  };
  Ready: { readonly shown: Shown; readonly freshness: Freshness | null };
  Missing: { readonly readied: boolean; readonly ran: boolean };
  Failed: {
    readonly readied: boolean;
    readonly failure: Failure;
    readonly shown: Shown | null;
    readonly freshness: Freshness | null;
  };
}>;
export const HostState = Data.taggedEnum<HostState>();

const phases = {
  Connecting: "connecting",
  Loading: "loading",
  Updating: "updating",
  Ready: "ready",
  Missing: "missing",
  Failed: "error",
} as const satisfies Record<HostState["_tag"], Phase>;

export const phase = (state: HostState): Phase => phases[state._tag];

/** Whether the result the element shows is outdated, or null without one to compare. */
export const freshness = (state: HostState): Freshness | null =>
  "freshness" in state ? state.freshness : null;

export type Message = Data.TaggedEnum<{
  /** The target was observed in a new notebook state. */
  Observed: { readonly observation: Observation };
  /** The element's `name` changed, so it starts over with its new target. */
  Retargeted: {};
  /** The element left the document, which emptied it. */
  Released: {};
}>;
export const Message = Data.taggedEnum<Message>();

/** The fields of an element event, before the element adds the element's `name`. */
export interface Detail {
  readonly cellId?: string | undefined;
  readonly runtimeId?: string | undefined;
  readonly outputMime?: string | undefined;
  readonly code?: string | undefined;
  readonly message?: string | undefined;
  readonly hint?: string | undefined;
}

export type Effect = Data.TaggedEnum<{
  /** Show this result in place of what the element shows. */
  Render: { readonly shown: Shown };
  /** Empty the element. */
  Clear: {};
  Dispatch: {
    readonly type: "marimo-cell-ready" | "marimo-cell-updated" | "marimo-cell-error";
    readonly detail: Detail;
  };
}>;
export const Effect = Data.taggedEnum<Effect>();

/** An element's next state and the effects that take it there. */
export interface Step {
  readonly state: HostState;
  readonly effects: ReadonlyArray<Effect>;
}

export const initial: HostState = HostState.Connecting({ readied: false });

const shownOf = (state: HostState): Shown | null => {
  switch (state._tag) {
    case "Updating":
    case "Ready":
      return state.shown;
    case "Failed":
      return state.shown;
    default:
      return null;
  }
};

/** The cell whose output the element shows, as Lens names it, or null while it shows none. */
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
  freshness: Freshness | null = null,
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
    state: HostState.Failed({ readied: readiedOf(state), failure, shown: visible, freshness }),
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
          shown === null
            ? HostState.Connecting({ readied })
            : HostState.Updating({ readied, shown, freshness: null }),
        effects: [],
      };
    case "Unavailable":
      return fail(state, observation.failure, null);
    case "Missing":
      return {
        state: HostState.Missing({ readied, ran: observation.ran }),
        effects: shown === null ? [] : [Effect.Clear()],
      };
    case "Pending": {
      const { cellId, executionId, console, previous } = observation;
      const held = previous ?? shown;
      if (held === null && console.length === 0) {
        return { state: HostState.Loading({ readied }), effects: [] };
      }
      // What the execution prints takes the place of the previous console. The
      // previous output stays until the execution sets or clears its own.
      const next: Shown =
        held !== null && console.length === 0
          ? held
          : { cellId, executionId, media: held?.media ?? null, console, failure: null };
      return {
        state: HostState.Updating({
          readied,
          shown: next,
          freshness: held === null ? null : { kind: "outdated", reason: "replaced" },
        }),
        effects: render(shown, next),
      };
    }
    case "Result": {
      const { shown: next, freshness } = observation;
      const context: Detail = {
        cellId: next.cellId ?? undefined,
        runtimeId: observation.runtimeId ?? undefined,
      };
      if (!observation.completed) {
        return {
          state: HostState.Updating({ readied, shown: next, freshness }),
          effects: render(shown, next),
        };
      }
      if (next.failure !== null) {
        return fail(state, next.failure, next, freshness, context);
      }
      const changed = !sameShown(shown, next);
      const entering = state._tag !== "Ready";
      return {
        state: HostState.Ready({ shown: next, freshness }),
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

/**
 * Why marimo skipped the cell `cellId`: marimo's message and the name of the
 * cell it blames, as marimo's editor shows them.
 */
const skipped = (
  state: State.State,
  cellId: string,
  { message, related }: Extract<Outcome, { readonly kind: "skipped" }>,
): string => {
  const blamed = related.find((item) => item.cell_id !== cellId)?.cell_id;
  const name = state.document?.cells.find((cell) => cell.id === blamed)?.name ?? "_";
  return name === "_" || name === "" ? message : `${message}: ${name}`;
};

const outcomeFailure = (state: State.State, cellId: string, outcome: Outcome): Failure | null => {
  switch (outcome.kind) {
    case "succeeded":
      return null;
    case "failed": {
      const { name, message, traceback } = outcome.error;
      return {
        code: "execution-failed",
        message: [name, message].filter(Boolean).join(": "),
        traceback,
      };
    }
    case "cancelled":
      return {
        code: "execution-cancelled",
        message: "The cell's execution was cancelled.",
        traceback: null,
      };
    case "skipped":
      return {
        code: "execution-skipped",
        message: skipped(state, cellId, outcome),
        traceback: null,
      };
  }
};

/** What an element for `name` shows, given the notebook's state. */
export function observe(input: {
  readonly result: AsyncResult.AsyncResult<State.State, Notebook.StreamError>;
  readonly name: string | null;
  /** The name as the element writes it, such as `lab:summary`. */
  readonly reference: string;
  /** What of the notebook the page shows. */
  readonly grant: Grant;
}): Observation {
  const { result, name, reference, grant } = input;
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
  // A page receives the executions of every cell, whichever cells it shows.
  const missing = () => Observation.Missing({ ran: State.hasRun(state) });
  if (cell === undefined) {
    return missing();
  }
  if (!shows(grant, name)) {
    return Observation.Unavailable({
      failure: {
        code: "projection-target-not-allowed",
        message: `This view does not show the cell ${reference}.`,
        hint: "List the cell in cells in view.toml.",
        traceback: null,
      },
    });
  }
  const shownBy = (execution: State.State["executions"][string]): Shown => ({
    cellId: cell.id,
    executionId: execution.id,
    media: State.output(state, execution.id)?.media ?? null,
    console: State.console(state, execution.id),
    failure:
      execution.state.status === "completed"
        ? outcomeFailure(state, cell.id, execution.state.outcome)
        : null,
  });
  const execution = State.latestExecution(state, cell.id);
  if (execution === undefined) {
    // A host may remove the cell's execution before the next one appears,
    // while its run is already queued or running.
    return pending(state)
      ? Observation.Pending({ cellId: cell.id, executionId: null, console: [], previous: null })
      : missing();
  }
  const completed = execution.state.status === "completed";
  if (!completed && State.output(state, execution.id) === undefined) {
    const previous = State.result(state, cell.id);
    return Observation.Pending({
      cellId: cell.id,
      executionId: execution.id,
      console: State.console(state, execution.id),
      previous: previous === undefined ? null : shownBy(previous),
    });
  }
  return Observation.Result({
    runtimeId: execution.runtime_id,
    completed,
    freshness: forState(state)(execution),
    shown: shownBy(execution),
  });
}
