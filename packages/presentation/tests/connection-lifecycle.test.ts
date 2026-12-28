import { describe, it } from "@effect/vitest";
import { Schema } from "effect";
import { expect } from "vite-plus/test";

import * as Lifecycle from "../src/connection/Lifecycle.ts";

/**
 * What the stream and the clock do to a page's connection: the stream
 * catches up with or without a runtime, goes down after a failure of a
 * kind the gateway or the browser reports, or ends for good, and time
 * passes in steps around the lifecycle's deadlines.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Ready", { running: Schema.Boolean, runnable: Schema.Boolean }),
  Schema.TaggedStruct("Down", {
    failure: Schema.Literals([
      "none",
      "host-unavailable",
      "host-unauthorized",
      "connection-failed",
    ]),
  }),
  Schema.TaggedStruct("End", {}),
  Schema.TaggedStruct("Advance", {
    millis: Schema.Literals([250, 1000, 2999, 3000, 10_000, 27_000, 30_000]),
  }),
]);
type Command = typeof Command.Type;

const failureOf = (code: string): Lifecycle.Failure | null =>
  code === "none" ? null : { code, message: `failed: ${code}` };

/**
 * The connection as the page reports it, worked out from the history
 * alone: how long the stream has been down and why, and how long the
 * notebook has run without a runtime.
 */
interface Oracle {
  ended: boolean;
  everReady: boolean;
  downSince: number | null;
  /** The latest failure while down. */
  failure: string | null;
  /** Whether the connection was lost during this outage, which only `ready` ends. */
  lost: boolean;
  idleSince: number | null;
  runnable: boolean;
}

const expected = (oracle: Oracle, now: number): Lifecycle.Report[0] => {
  if (oracle.ended) {
    return "failed";
  }
  if (oracle.downSince === null) {
    return oracle.everReady ? "live" : "connecting";
  }
  const down = now - oracle.downSince;
  if (oracle.lost || oracle.failure === "host-unauthorized" || down >= Lifecycle.LOST_AFTER) {
    oracle.lost = true;
    return "failed";
  }
  return down >= Lifecycle.NOTICE_AFTER ? "reconnecting" : "interrupted";
};

/**
 * Drive the lifecycle as the connection does: each stream report carries
 * the clock, and the owner delivers a tick at every deadline that passes.
 * After every step, the report matches the oracle, a deadline lies in the
 * future, and every diagnostic belongs to the runtime.
 */
const model = (commands: ReadonlyArray<Command>): void => {
  let state = Lifecycle.initial;
  let now = 0;
  const oracle: Oracle = {
    ended: false,
    everReady: false,
    downSince: null,
    failure: null,
    lost: false,
    idleSince: null,
    runnable: false,
  };
  for (const command of commands) {
    switch (command._tag) {
      case "Ready":
        state = Lifecycle.transition(state, Lifecycle.Message.Ready({ at: now, ...command }));
        if (!oracle.ended) {
          oracle.everReady = true;
          oracle.downSince = null;
          oracle.failure = null;
          oracle.lost = false;
          oracle.idleSince = command.running ? null : (oracle.idleSince ?? now);
          oracle.runnable = command.runnable;
        }
        break;
      case "Down": {
        const failure = failureOf(command.failure);
        state = Lifecycle.transition(state, Lifecycle.Message.Down({ at: now, failure }));
        oracle.idleSince = null;
        if (failure === null && oracle.downSince === null && !oracle.everReady) {
          break;
        }
        oracle.downSince ??= now;
        oracle.failure = failure?.code ?? oracle.failure;
        break;
      }
      case "End":
        state = Lifecycle.transition(
          state,
          Lifecycle.Message.Ended({ failure: { code: "unauthorized", message: "expired" } }),
        );
        oracle.ended = true;
        break;
      case "Advance": {
        const until = now + command.millis;
        let due = Lifecycle.deadline(state);
        while (due !== null && due <= until) {
          state = Lifecycle.transition(state, Lifecycle.Message.Tick({ at: due }));
          const next = Lifecycle.deadline(state);
          // A tick at a deadline moves the state past it.
          expect(next === null || next > due).toBe(true);
          due = next;
        }
        now = until;
        break;
      }
    }
    const [connection, diagnostic] = Lifecycle.report(state);
    expect(connection, `after ${JSON.stringify(command)}`).toBe(expected(oracle, now));
    const deadline = Lifecycle.deadline(state);
    expect(deadline === null || deadline > now).toBe(true);
    if (diagnostic !== null) {
      expect(diagnostic.scope).toBe("runtime");
    }
    if (connection === "reconnecting") {
      expect(diagnostic?.severity).toBe("warning");
    }
    if (connection === "failed") {
      expect(diagnostic?.severity).toBe("error");
      expect(diagnostic?.hint ?? diagnostic?.message).toBeTruthy();
    }
    if (connection === "live") {
      const stopped = oracle.idleSince !== null && now - oracle.idleSince >= Lifecycle.NOTICE_AFTER;
      expect(diagnostic?.code ?? null).toBe(stopped ? "no-runtime" : null);
      if (stopped) {
        expect(diagnostic?.hint?.includes("from this page")).toBe(oracle.runnable);
      }
    }
    if (connection !== "live" && connection !== "connecting" && !oracle.ended) {
      const code = diagnostic?.code;
      if (code !== undefined) {
        expect(code).toBe(oracle.failure ?? "connection-lost");
      }
    }
  }
};

describe("the page's connection lifecycle", () => {
  it.prop(
    "reports down, lost, recovered, and idle as the stream's history and the clock say",
    [Schema.Array(Command)],
    ([commands]) => {
      model(commands);
    },
  );

  it("is lost after a host that stops answering stays down, and recovers when it answers", () => {
    expect(() =>
      model([
        { _tag: "Ready", running: true, runnable: true },
        { _tag: "Down", failure: "host-unavailable" },
        { _tag: "Advance", millis: 3000 },
        { _tag: "Advance", millis: 27_000 },
        { _tag: "Down", failure: "host-unavailable" },
        { _tag: "Ready", running: true, runnable: true },
      ]),
    ).not.toThrow();
  });

  it("is lost at once when the host refuses Studio's token", () => {
    let state = Lifecycle.transition(
      Lifecycle.initial,
      Lifecycle.Message.Ready({ at: 0, running: true, runnable: false }),
    );
    state = Lifecycle.transition(
      state,
      Lifecycle.Message.Down({
        at: 1,
        failure: {
          code: "host-unauthorized",
          message: "The notebook's host refused Studio's token.",
          hint: "Update the host's token.",
        },
      }),
    );
    expect(Lifecycle.report(state)).toEqual([
      "failed",
      {
        code: "host-unauthorized",
        message: "This page lost its connection to the notebook.",
        hint: "Update the host's token.",
        severity: "error",
        scope: "runtime",
      },
    ]);
  });
});
