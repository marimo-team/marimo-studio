/**
 * The lifecycle of a page's notebook connection, as pure data.
 *
 * `transition` folds what the notebook stream reports and the clock into one
 * state. `report` names the state's connection state and diagnostic for the
 * page's readiness, and `deadline` the time at which the state changes
 * unless the stream reports first. It touches no DOM and reads no clock.
 *
 * A connection is `Connecting` until the stream's first `ready`, then
 * `Live`. When the stream ends or fails, the client reconnects on its own
 * and the connection is `Interrupted`, which the page does not announce, so
 * a quick reconnect goes unnoticed. After `NOTICE_AFTER` without the stream
 * it is `Reconnecting`, and after `LOST_AFTER` it is `Lost`. The page keeps
 * its last results throughout, and the next `ready` makes it `Live` again.
 * A refusal of Studio's token by the notebook's host does not pass with
 * time, so it is `Lost` at once. A stream that fails for good, such as one
 * whose session expired, is `Failed`, and stays so.
 *
 * On a host the page does not control, a live notebook without a runtime
 * shows no results. It is `Idle` for `NOTICE_AFTER`, since Studio may be
 * starting that runtime, then `Stopped` until a runtime appears.
 *
 * @module
 */
import { Data } from "effect";

import type { ConnectionState, Diagnostic } from "../Readiness.ts";

/** A failure as the page describes it. */
export interface Failure {
  readonly code: string;
  readonly message: string;
  readonly hint?: string | undefined;
}

/**
 * Milliseconds without the stream, or without a runtime, before the page
 * says so. The stream client's first reconnects come after 250, 500, and
 * 1000 ms, so a connection that drops once is back before then.
 */
export const NOTICE_AFTER = 3000;

/**
 * Milliseconds without the stream before the connection is lost. A host
 * that restarts, or a server whose network drops for a moment, comes back
 * within it. The stream client keeps reconnecting every 10 s after it.
 */
export const LOST_AFTER = 30_000;

/** Failure codes that pass only when someone acts. */
const lasting: ReadonlySet<string> = new Set(["host-unauthorized"]);

export type State = Data.TaggedEnum<{
  /** No `ready` yet, and no failure. */
  Connecting: {};
  /** The stream is caught up and the notebook has a runtime, or need not have one. */
  Live: {};
  /** Live since `since` without a runtime. `runnable`: the page may run cells. */
  Idle: { readonly since: number; readonly runnable: boolean };
  /** Live without a runtime for `NOTICE_AFTER` or longer. */
  Stopped: { readonly since: number; readonly runnable: boolean };
  /** No stream since `since`, after `failure` or a clean end. */
  Interrupted: { readonly since: number; readonly failure: Failure | null };
  /** No stream for `NOTICE_AFTER` or longer. */
  Reconnecting: { readonly since: number; readonly failure: Failure | null };
  /** No stream for `LOST_AFTER` or longer, or a lasting failure. */
  Lost: { readonly since: number; readonly failure: Failure | null };
  /** The stream ended for good with `failure`. */
  Failed: { readonly failure: Failure };
}>;
export const State = Data.taggedEnum<State>();

export type Message = Data.TaggedEnum<{
  /**
   * The stream is caught up at `at`. `running`: the notebook has a runtime
   * that is not ended, or the page need not report one. `runnable`: the
   * page may run cells.
   */
  Ready: { readonly at: number; readonly running: boolean; readonly runnable: boolean };
  /** The stream is not caught up at `at`, after `failure`, or with none yet. */
  Down: { readonly at: number; readonly failure: Failure | null };
  /** The stream ended for good. */
  Ended: { readonly failure: Failure };
  /** The clock reads `at`. */
  Tick: { readonly at: number };
}>;
export const Message = Data.taggedEnum<Message>();

export const initial: State = State.Connecting();

const fresh = (at: number, failure: Failure | null): State =>
  failure !== null && lasting.has(failure.code)
    ? State.Lost({ since: at, failure })
    : State.Interrupted({ since: at, failure });

const down = (state: State, at: number, failure: Failure | null): State => {
  switch (state._tag) {
    case "Failed":
      return state;
    case "Connecting":
      return failure === null ? state : fresh(at, failure);
    case "Live":
    case "Idle":
    case "Stopped":
      return fresh(at, failure);
    case "Interrupted":
    case "Reconnecting":
    case "Lost": {
      const kept = { since: state.since, failure: failure ?? state.failure };
      if (kept.failure !== null && lasting.has(kept.failure.code)) {
        return State.Lost(kept);
      }
      return State[state._tag](kept);
    }
  }
};

const ready = (state: State, at: number, running: boolean, runnable: boolean): State => {
  if (state._tag === "Failed") {
    return state;
  }
  if (running) {
    return State.Live();
  }
  if (state._tag === "Idle" || state._tag === "Stopped") {
    return State[state._tag]({ since: state.since, runnable });
  }
  return State.Idle({ since: at, runnable });
};

const tick = (state: State, at: number): State => {
  switch (state._tag) {
    case "Idle":
      return at - state.since >= NOTICE_AFTER
        ? State.Stopped({ since: state.since, runnable: state.runnable })
        : state;
    case "Interrupted":
    case "Reconnecting": {
      const { since, failure } = state;
      if (at - since >= LOST_AFTER) {
        return State.Lost({ since, failure });
      }
      return at - since >= NOTICE_AFTER ? State.Reconnecting({ since, failure }) : state;
    }
    default:
      return state;
  }
};

/** Fold one message into the connection's state. */
export function transition(state: State, message: Message): State {
  switch (message._tag) {
    case "Ready":
      return tick(ready(state, message.at, message.running, message.runnable), message.at);
    case "Down":
      return tick(down(state, message.at, message.failure), message.at);
    case "Ended":
      return State.Failed({ failure: message.failure });
    case "Tick":
      return tick(state, message.at);
  }
}

/** When `state` changes on its own, or null when only the stream changes it. */
export function deadline(state: State): number | null {
  switch (state._tag) {
    case "Idle":
    case "Interrupted":
      return state.since + NOTICE_AFTER;
    case "Reconnecting":
      return state.since + LOST_AFTER;
    default:
      return null;
  }
}

/** A diagnostic of the page's notebook connection, without its source. */
export type Report = readonly [ConnectionState, Omit<Diagnostic, "source"> | null];

/** The connection state and diagnostic the page's readiness shows for `state`. */
export function report(state: State): Report {
  switch (state._tag) {
    case "Connecting":
      return ["connecting", null];
    case "Live":
    case "Idle":
      return ["live", null];
    case "Stopped":
      return [
        "live",
        {
          code: "no-runtime",
          message: "The notebook is not running.",
          hint: state.runnable
            ? "Run its cells from this page, or start it in its host's editor."
            : "Start it in its host's editor.",
          severity: "warning",
          scope: "runtime",
        },
      ];
    case "Interrupted":
      return ["interrupted", null];
    case "Reconnecting":
      return [
        "reconnecting",
        {
          code: state.failure?.code ?? "connection-lost",
          message: "This page lost its connection to the notebook and is reconnecting.",
          severity: "warning",
          scope: "runtime",
        },
      ];
    case "Lost":
      return [
        "failed",
        {
          code: state.failure?.code ?? "connection-lost",
          message: "This page lost its connection to the notebook.",
          hint:
            state.failure?.hint ??
            "The page reconnects on its own once the notebook answers. Reload it if it stays disconnected.",
          severity: "error",
          scope: "runtime",
        },
      ];
    case "Failed":
      return ["failed", { ...state.failure, severity: "error", scope: "runtime" }];
  }
}
