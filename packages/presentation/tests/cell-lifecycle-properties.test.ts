import { it } from "@effect/vitest";
import { Arbitrary, Schema } from "effect";
import { expect } from "vite-plus/test";

import * as Lifecycle from "../src/cells/Lifecycle.ts";

const { Message, Observation } = Lifecycle;

const Failure = Schema.Literals(["execution-failed", "cell-name-missing"]);
const failures: Record<typeof Failure.Type, Lifecycle.Failure> = {
  "execution-failed": { code: "execution-failed", message: "ValueError: x", traceback: null },
  "cell-name-missing": {
    code: "cell-name-missing",
    message: "Choose a cell name.",
    traceback: null,
  },
};

/**
 * What a host of cell `c1` hears: its target observed in a notebook state, a
 * new name, or its removal from the document.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Connecting", {}),
  Schema.TaggedStruct("Unavailable", { failure: Failure }),
  Schema.TaggedStruct("Missing", {}),
  Schema.TaggedStruct("Pending", {}),
  Schema.TaggedStruct("Result", {
    executionId: Schema.Literals(["e1", "e2"]),
    data: Schema.Literals(["<p>1</p>", "<p>2</p>"]),
    failure: Schema.NullOr(Failure),
    completed: Schema.Boolean,
  }),
  Schema.TaggedStruct("Retargeted", {}),
  Schema.TaggedStruct("Released", {}),
]);
type Command = typeof Command.Type;

const messageOf = (command: Command): Lifecycle.Message => {
  switch (command._tag) {
    case "Connecting":
      return Message.Observed({ observation: Observation.Connecting() });
    case "Unavailable":
      return Message.Observed({
        observation: Observation.Unavailable({ failure: failures[command.failure] }),
      });
    case "Missing":
      return Message.Observed({ observation: Observation.Missing({ ran: true }) });
    case "Pending":
      return Message.Observed({ observation: Observation.Pending({ cellId: "c1" }) });
    case "Result":
      return Message.Observed({
        observation: Observation.Result({
          runtimeId: "rt-1",
          shown: {
            cellId: "c1",
            executionId: command.executionId,
            media: { mimetype: "text/html", data: command.data },
            console: [],
            failure: command.failure === null ? null : failures[command.failure],
          },
          completed: command.completed,
          freshness: null,
        }),
      });
    case "Retargeted":
      return Message.Retargeted();
    case "Released":
      return Message.Released();
  }
};

const received = Arbitrary.map(
  Arbitrary.schema(Schema.Array(Command).check(Schema.isMaxLength(12))),
  (commands) => commands.map(messageOf),
);
const options = { arbitrary: { runs: 2000, size: 12 } };

const shownOf = (state: Lifecycle.HostState): Lifecycle.Shown | null =>
  "shown" in state ? state.shown : null;

/** What a reader of the host sees: the fields `Render` paints. */
const visible = (shown: Lifecycle.Shown | null) =>
  shown === null
    ? null
    : {
        executionId: shown.executionId,
        media: shown.media,
        console: shown.console,
        failure: shown.failure,
      };

it.prop(
  "a host's rendered content matches the result its state shows",
  [received],
  ([messages]) => {
    let state = Lifecycle.initial;
    let screen: Lifecycle.Shown | null = null;
    for (const message of messages) {
      const step = Lifecycle.transition(state, message);
      // A host that leaves the document closes its work scope, whose
      // finalizer empties the host before `Released` folds in.
      if (message._tag === "Released") {
        screen = null;
      }
      for (const effect of step.effects) {
        if (effect._tag === "Render") {
          screen = effect.shown;
        } else if (effect._tag === "Clear") {
          screen = null;
        }
      }
      state = step.state;
      expect(visible(screen), "screen-matches-state").toEqual(visible(shownOf(state)));
    }
  },
  options,
);

it.prop(
  "a host fires marimo-cell-ready once per target and marimo-cell-updated after it",
  [received],
  ([messages]) => {
    let state = Lifecycle.initial;
    let readied = false;
    for (const message of messages) {
      const step = Lifecycle.transition(state, message);
      if (message._tag === "Retargeted") {
        readied = false;
      }
      for (const effect of step.effects) {
        if (effect._tag !== "Dispatch" || effect.type === "marimo-cell-error") {
          continue;
        }
        expect(effect.type, "ready-then-updated").toBe(
          readied ? "marimo-cell-updated" : "marimo-cell-ready",
        );
        expect(Lifecycle.phase(step.state), "announced-in-ready").toBe("ready");
        readied = true;
      }
      state = step.state;
    }
  },
  options,
);

it.prop(
  "a host that enters ready or error announces it",
  [received],
  ([messages]) => {
    let state = Lifecycle.initial;
    for (const message of messages) {
      const step = Lifecycle.transition(state, message);
      const before = Lifecycle.phase(state);
      const after = Lifecycle.phase(step.state);
      const types = step.effects.flatMap((effect) =>
        effect._tag === "Dispatch" ? [effect.type] : [],
      );
      if (after === "ready" && before !== "ready") {
        expect(
          types.some((type) => type !== "marimo-cell-error"),
          "entering-ready-dispatches",
        ).toBe(true);
      }
      if (after === "error" && before !== "error") {
        expect(types, "entering-error-dispatches").toContain("marimo-cell-error");
      }
      if (after !== "error") {
        expect(types, "error-only-in-error").not.toContain("marimo-cell-error");
      }
      state = step.state;
    }
  },
  options,
);
