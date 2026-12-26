/**
 * Follow one value for page code, as `notebook.follow` does.
 *
 * A follower runs the lifecycle a `mo-value` element runs and reads through the
 * same shared reads, so it reports the states such an element shows in
 * `data-state`. It holds the page's connection until it is stopped.
 *
 * @module
 */
import { DATA_ACCEPT } from "@marimo-studio/protocol/experimental/ValueNames";
import { Effect } from "effect";

import type { MarimoValue, ValueOptions, ValueState } from "../api.ts";
import type { Fail, Problem } from "../problems.ts";
import type { Resolved } from "../Sources.ts";
import type { Decoded } from "./Decode.ts";
import type { Target } from "./Target.ts";

import { ARROW, ARROW_LIMIT, copy, JSON_LIMIT, JSON_TYPE } from "./Decode.ts";
import * as Driver from "./Driver.ts";
import * as Lifecycle from "./Lifecycle.ts";
import * as Reads from "./Reads.ts";
import { rootOf } from "./Target.ts";

/** What a read in `codec` asks for: without one, what a `mo-value` element reads. */
const request = (codec: ValueOptions["codec"]): Pick<Reads.Read, "accept" | "limit"> => {
  if (codec === undefined) {
    return { accept: DATA_ACCEPT, limit: ARROW_LIMIT };
  }
  return codec === "arrow-ipc-v1"
    ? { accept: [ARROW], limit: ARROW_LIMIT }
    : { accept: [JSON_TYPE], limit: JSON_LIMIT };
};

const reasonOf = ({ freshness }: ValueState) =>
  freshness?.kind === "outdated" ? freshness.reason : freshness?.kind;

const same = (a: ValueState, b: ValueState): boolean =>
  a.status === b.status &&
  a.value === b.value &&
  a.revision?.executionId === b.revision?.executionId &&
  a.revision?.update === b.revision?.update &&
  reasonOf(a) === reasonOf(b) &&
  a.error?.code === b.error?.code &&
  a.error?.message === b.error?.message;

/**
 * Call `listener` with the state of the value `resolved` names, first in a later
 * task and then whenever it changes, until the returned function stops it.
 */
export function follow(options: {
  /** The notebook and name of the value, or why the page has none. */
  readonly resolved: Resolved;
  readonly codec: ValueOptions["codec"];
  readonly listener: (state: ValueState) => void;
  readonly fail: Fail;
}): () => void {
  const { resolved, listener, fail } = options;
  let stopped = false;
  if ("failure" in resolved) {
    const { failure } = resolved;
    queueMicrotask(() => {
      if (!stopped) {
        listener({ status: "error", error: fail(failure) });
      }
    });
    return () => {
      stopped = true;
    };
  }
  const { source, target: name } = resolved;
  const variable = rootOf(source.declared, name);
  const { accept, limit } = request(options.codec);
  const lease = source.connection.hold();
  let state: Lifecycle.State = Lifecycle.initial;
  let value: MarimoValue = null;
  let reported: ValueState = { status: "connecting" };

  const report = (next: ValueState) => {
    if (stopped || same(next, reported)) {
      return;
    }
    reported = next;
    try {
      listener(next);
    } catch (cause) {
      globalThis.reportError(cause);
    }
  };
  const failed = (problem: Problem) => report({ status: "error", error: fail(problem) });

  const perform = (effects: ReadonlyArray<Driver.Visible<Decoded>>) => {
    for (const effect of effects) {
      if (effect._tag === "Show") {
        value = copy(effect.payload);
      }
    }
    const { shown, failed: failure } = state;
    const status = Lifecycle.phase(state);
    if (status === "error") {
      if (failure !== null) {
        failed(failure.failure);
      }
    } else if (status === "ready" || status === "updating") {
      if (shown !== null) {
        const { executionId, update } = shown.key;
        report({
          status,
          value,
          revision: { executionId, update },
          freshness: Lifecycle.freshness(state),
        });
      }
    } else {
      report({ status });
    }
  };

  const invalid: Target | null =
    variable.kind === "invalid" ? { kind: "unavailable", failure: variable } : null;
  lease.run(
    Reads.Service.use((reads) =>
      Driver.follow<Decoded>({
        root: variable.kind === "root" ? variable.root : "",
        override: (target) => invalid ?? target,
        fold: (message) => {
          const step = Lifecycle.transition(state, message);
          state = step.state;
          return step.effects;
        },
        read: (key) => reads.value({ key, name, accept, limit }),
        perform: (effects) => Effect.sync(() => perform(effects)),
      }),
    ),
    failed,
  );
  return () => {
    stopped = true;
    lease.release();
  };
}
