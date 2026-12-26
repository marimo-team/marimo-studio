import * as S from "@marimo-team/host-protocol/Schemas";
import { describe, expect, test } from "vite-plus/test";

import type { Key, Target } from "../src/values/Target.ts";

import * as Lifecycle from "../src/values/Lifecycle.ts";

const key = (update: number, variableId = "v1"): Key => ({
  variableId: S.ItemId.make(variableId),
  executionId: "e1",
  update,
});
const bound = (update: number, variableId = "v1"): Target => ({
  kind: "bound",
  key: key(update, variableId),
  cellId: "c1",
  freshness: { kind: "current" },
});
const answer = (fingerprint = "42"): Lifecycle.Answer<string> => ({
  ok: true,
  fingerprint,
  mimetype: null,
  payload: fingerprint,
});

/** Fold `messages` from the initial state, keeping each step. */
const run = (
  ...messages: Array<
    Lifecycle.Message<string> | ((state: Lifecycle.State) => Lifecycle.Message<string>)
  >
) => {
  let state = Lifecycle.initial;
  const steps: Array<Lifecycle.Step<string>> = [];
  for (const message of messages) {
    const step = Lifecycle.transition(
      state,
      typeof message === "function" ? message(state) : message,
    );
    steps.push(step);
    state = step.state;
  }
  return { state, steps, last: steps.at(-1)?.effects ?? [] };
};

const observed = (target: Target): Lifecycle.Message<string> =>
  Lifecycle.Message.Observed({ target });
const answered =
  (reply = answer()) =>
  (state: Lifecycle.State): Lifecycle.Message<string> => {
    if (state.reading === null) {
      throw new Error("The host has no pending read.");
    }
    return Lifecycle.Message.Answered({ read: state.reading, answer: reply });
  };
const tags = (effects: ReadonlyArray<Lifecycle.Effect<string>>) =>
  effects.map((effect) => effect._tag);

describe("value host lifecycle", () => {
  test("is connecting until the notebook arrives", () => {
    expect(Lifecycle.phase(Lifecycle.initial)).toBe("connecting");
  });

  test("reads its record when it first appears and loads until the answer", () => {
    const { state, last } = run(observed(bound(0)));

    expect(last).toEqual([{ _tag: "Read", read: { key: key(0) } }]);
    expect(Lifecycle.phase(state)).toBe("loading");
  });

  test("shows the answer and reaches ready for the first time", () => {
    const { state, last } = run(observed(bound(0)), answered());

    expect(tags(last)).toEqual(["Show", "Ready"]);
    expect(last[1]).toMatchObject({ first: true, entering: true, changed: true });
    expect(Lifecycle.phase(state)).toBe("ready");
  });

  test("an unchanged state reads nothing", () => {
    const { last } = run(observed(bound(0)), answered(), observed(bound(0)));

    expect(last).toEqual([]);
  });

  test("a new revision reads again and is updating over the value it shows", () => {
    const { state, last } = run(observed(bound(0)), answered(), observed(bound(1)));

    expect(last).toEqual([{ _tag: "Read", read: { key: key(1) } }]);
    expect(Lifecycle.phase(state)).toBe("updating");
    expect(state.shown?.fingerprint).toBe("42");
  });

  test("a rerun that removes the record is updating while its run is pending", () => {
    const { state, last } = run(observed(bound(0)), answered(), observed({ kind: "pending" }));

    expect(last).toEqual([]);
    expect(Lifecycle.phase(state)).toBe("updating");
  });

  test("a new record shows its value and reports it changed", () => {
    const { last } = run(
      observed(bound(0)),
      answered(),
      observed(bound(1)),
      answered(answer("43")),
    );

    expect(tags(last)).toEqual(["Show", "Ready"]);
    expect(last[1]).toMatchObject({ first: false, entering: true, changed: true });
  });

  test("an equal value after a rerun reaches ready without showing it again", () => {
    const { last } = run(observed(bound(0)), answered(), observed(bound(1)), answered());

    expect(tags(last)).toEqual(["Ready"]);
    expect(last[0]).toMatchObject({ entering: true, changed: false });
  });

  test("discards a pending answer after rebinding, even when the key matches again", () => {
    const first = run(observed(bound(0))).state;
    const late = answered(answer("discarded"))(first);
    const replaced = Lifecycle.transition(first, observed(bound(1))).state;
    const rebound = Lifecycle.transition(replaced, observed(bound(0))).state;
    const { state, effects } = Lifecycle.transition(rebound, late);

    expect(effects).toEqual([]);
    expect(Lifecycle.phase(state)).toBe("loading");
    expect(state.shown).toBeNull();
  });

  test("a removed record with nothing running is missing and empties the host", () => {
    const { state, last } = run(
      observed(bound(0)),
      answered(),
      observed({ kind: "missing", ran: true }),
    );

    expect(last).toEqual([{ _tag: "Clear" }]);
    expect(Lifecycle.phase(state)).toBe("missing");
  });

  test("a failed read clears the host and reports the error once", () => {
    const failure = { code: "value-not-found", message: "/x selects nothing" };
    const { state, steps } = run(
      observed(bound(0)),
      answered(),
      observed(bound(1)),
      answered({ ok: false, failure }),
      observed(bound(1)),
    );

    expect(steps[3]?.effects).toEqual([{ _tag: "Clear" }, { _tag: "Failed", failure }]);
    expect(steps[4]?.effects).toEqual([]);
    expect(state.shown).toBeNull();
    expect(Lifecycle.phase(state)).toBe("error");
  });

  test("a record that changes after a failed read is read again", () => {
    const failure = { code: "value-not-found", message: "/x selects nothing" };
    const { state, last } = run(
      observed(bound(0)),
      answered({ ok: false, failure }),
      observed(bound(1)),
    );

    expect(last).toEqual([{ _tag: "Read", read: { key: key(1) } }]);
    expect(Lifecycle.phase(state)).toBe("loading");
  });

  test("an unavailable target is an error", () => {
    const failure = {
      code: "value-unavailable",
      message: "Notebook value reads are unavailable for this source.",
    };
    const { state, last } = run(observed({ kind: "unavailable", failure }));

    expect(last).toEqual([{ _tag: "Failed", failure }]);
    expect(Lifecycle.phase(state)).toBe("error");
  });

  test("retargeting cancels the read on its way and starts over", () => {
    const { state, last } = run(
      observed(bound(0)),
      answered(),
      observed(bound(1)),
      Lifecycle.Message.Retargeted(),
    );

    expect(last).toEqual([{ _tag: "Cancel" }, { _tag: "Clear" }]);
    expect(state).toEqual(Lifecycle.initial);
  });

  test("a released host that returns reads again and reports an update", () => {
    const { state, last } = run(
      observed(bound(0)),
      answered(),
      Lifecycle.Message.Released(),
      observed(bound(0)),
      answered(),
    );

    expect(tags(last)).toEqual(["Show", "Ready"]);
    expect(last[1]).toMatchObject({ first: false });
    expect(Lifecycle.phase(state)).toBe("ready");
  });
});
