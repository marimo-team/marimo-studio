import { describe, expect, test } from "vite-plus/test";

import * as Lifecycle from "../src/cells/Lifecycle.ts";

const { HostState, Message, Observation } = Lifecycle;

const shown = (executionId: string, data: string): Lifecycle.Shown => ({
  cellId: "c1",
  executionId,
  media: { mimetype: "text/html", data },
  console: [],
  failure: null,
});
const result = (executionId: string, data: string, completed = true) =>
  Message.Observed({
    observation: Observation.Result({
      runtimeId: "rt-1",
      completed,
      freshness: completed ? { kind: "current" } : null,
      shown: shown(executionId, data),
    }),
  });
const PENDING: Omit<Extract<Lifecycle.Observation, { _tag: "Pending" }>, "_tag"> = {
  cellId: "c1",
  executionId: "e2",
  console: [],
  previous: null,
};
const observed = (observation: Lifecycle.Observation) => Message.Observed({ observation });

const run = (
  messages: ReadonlyArray<Lifecycle.Message>,
  from: Lifecycle.HostState = Lifecycle.initial,
) =>
  messages.reduce<{ state: Lifecycle.HostState; effects: Array<Lifecycle.Effect> }>(
    (step, message) => {
      const next = Lifecycle.transition(step.state, message);
      return { state: next.state, effects: [...step.effects, ...next.effects] };
    },
    { state: from, effects: [] },
  );
const dispatched = (effects: ReadonlyArray<Lifecycle.Effect>) =>
  effects.flatMap((effect) => (effect._tag === "Dispatch" ? [effect.type] : []));

describe("Lifecycle.transition", () => {
  test("a first completed result renders and fires marimo-cell-ready", () => {
    const { state, effects } = run([observed(Observation.Connecting()), result("e1", "<p>20</p>")]);

    expect(Lifecycle.phase(state)).toBe("ready");
    expect(effects).toContainEqual(Lifecycle.Effect.Render({ shown: shown("e1", "<p>20</p>") }));
    expect(effects.at(-1)).toMatchObject({
      _tag: "Dispatch",
      type: "marimo-cell-ready",
      detail: { cellId: "c1", runtimeId: "rt-1", outputMime: "text/html" },
    });
  });

  test("a rerun keeps the previous result updating until the new execution sets output", () => {
    const ready = run([result("e1", "<p>20</p>")]).state;
    const pending = run([observed(Observation.Missing({ ran: true }))], ready);
    const queued = run([observed(Observation.Pending(PENDING))], ready);

    expect(Lifecycle.phase(queued.state)).toBe("updating");
    expect(queued.effects).toEqual([]);
    expect(Lifecycle.phase(pending.state)).toBe("missing");
    expect(pending.effects).toEqual([Lifecycle.Effect.Clear()]);
  });

  test("the next completed result fires marimo-cell-updated", () => {
    const { state, effects } = run([
      result("e1", "<p>20</p>"),
      observed(Observation.Pending(PENDING)),
      result("e2", "<p>110</p>", false),
      result("e2", "<p>110</p>"),
    ]);

    expect(Lifecycle.phase(state)).toBe("ready");
    expect(dispatched(effects)).toEqual(["marimo-cell-ready", "marimo-cell-updated"]);
  });

  test("a new execution seen only when complete still fires marimo-cell-updated", () => {
    const { effects } = run([result("e1", "<p>20</p>"), result("e2", "<p>20</p>")]);

    expect(dispatched(effects)).toEqual(["marimo-cell-ready", "marimo-cell-updated"]);
  });

  test("the same result observed again changes nothing", () => {
    const ready = run([result("e1", "<p>20</p>")]).state;

    expect(Lifecycle.transition(ready, result("e1", "<p>20</p>")).effects).toEqual([]);
  });

  test("a first pending result is loading", () => {
    const { state } = run([observed(Observation.Pending(PENDING))]);

    expect(Lifecycle.phase(state)).toBe("loading");
  });

  test("a page opened during a rerun shows the result the host still keeps", () => {
    const previous = shown("e1", "<p>20</p>");
    const { state, effects } = run([observed(Observation.Pending({ ...PENDING, previous }))]);

    expect(state).toEqual(
      HostState.Updating({
        readied: false,
        shown: previous,
        freshness: { kind: "outdated", reason: "replaced" },
      }),
    );
    expect(effects).toEqual([Lifecycle.Effect.Render({ shown: previous })]);
  });

  test("a failed execution enters error once and shows its failure", () => {
    const failure: Lifecycle.Failure = {
      code: "execution-failed",
      message: "ZeroDivisionError: division by zero",
      traceback: null,
    };
    const failed = Message.Observed({
      observation: Observation.Result({
        runtimeId: "rt-1",
        completed: true,
        freshness: null,
        shown: { cellId: "c1", executionId: "e3", media: null, console: [], failure },
      }),
    });
    const { state, effects } = run([failed, failed]);

    expect(Lifecycle.phase(state)).toBe("error");
    expect(dispatched(effects)).toEqual(["marimo-cell-error"]);
    expect(effects.at(-1)).toMatchObject({
      detail: { code: "execution-failed", message: "ZeroDivisionError: division by zero" },
    });
  });

  test("an unavailable target enters error and replaces the result with its failure", () => {
    const ready = run([result("e1", "<p>20</p>")]).state;
    const failure = { code: "cell-name-missing", message: "Choose a cell name.", traceback: null };
    const { state, effects } = Lifecycle.transition(
      ready,
      observed(Observation.Unavailable({ failure })),
    );

    expect(state).toEqual(
      HostState.Failed({
        readied: true,
        failure,
        shown: { cellId: null, executionId: null, media: null, console: [], failure },
        freshness: null,
      }),
    );
    expect(dispatched(effects)).toEqual(["marimo-cell-error"]);
  });

  test("retargeting starts over, so the next result fires marimo-cell-ready again", () => {
    const { effects } = run([
      result("e1", "<p>20</p>"),
      Message.Retargeted(),
      result("e9", "<p>1</p>"),
    ]);

    expect(effects).toContainEqual(Lifecycle.Effect.Clear());
    expect(dispatched(effects)).toEqual(["marimo-cell-ready", "marimo-cell-ready"]);
  });
});
