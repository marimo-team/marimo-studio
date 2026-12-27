import { describe, it } from "@effect/vitest";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema } from "effect";

import type { Target } from "../src/values/Target.ts";

import * as Cells from "../src/cells/Lifecycle.ts";
import * as Lens from "../src/Lens.ts";
import * as Values from "../src/values/Lifecycle.ts";

const LABEL = "Author label";

/** A host element with an author's Lens label, which marks never touch. */
const element = () => {
  const host = document.createElement("div");
  host.setAttribute("data-marimo-lens-label", LABEL);
  return host;
};

/**
 * Whether `host` names `cellId` and `selector`, or nothing for a null cell,
 * and keeps its label. A host that shows the cell's own output also names the
 * cell as the output Lens captures.
 */
const names = (host: Element, cellId: string | null, selector: string | null, output = false) =>
  host.getAttribute("data-marimo-lens-cell-id") === cellId &&
  host.getAttribute("data-marimo-lens-selector") === (cellId === null ? null : selector) &&
  host.getAttribute("data-marimo-lens-output-cell-id") === (output ? cellId : null) &&
  host.getAttribute("data-marimo-lens-label") === LABEL;

/**
 * The notebook a value host reads: variable `n` is bound by execution `e<n>`
 * of `CELLS[n]`. The stream has not delivered the execution record of the
 * last one, so its producer is unknown. Each binding holds its own value.
 */
const CELLS = ["c1", "c2", null] as const;

const ValueCommand = Schema.Union([
  Schema.TaggedStruct("Connecting", {}),
  Schema.TaggedStruct("Unavailable", {}),
  Schema.TaggedStruct("Missing", {}),
  Schema.TaggedStruct("Pending", {}),
  Schema.TaggedStruct("Bound", {
    variable: Schema.Literals([0, 1, 2]),
    update: Schema.Literals([0, 1]),
  }),
  Schema.TaggedStruct("Answer", { ok: Schema.Boolean }),
  Schema.TaggedStruct("Retarget", { selector: Schema.Literals(["metrics", "metrics.total"]) }),
  Schema.TaggedStruct("Release", {}),
]);
type ValueCommand = typeof ValueCommand.Type;

const target = (command: ValueCommand): Target => {
  switch (command._tag) {
    case "Bound":
      return {
        kind: "bound",
        key: {
          variableId: S.ItemId.make(`v${command.variable}`),
          executionId: `e${command.variable}`,
          update: command.update,
        },
        cellId: CELLS[command.variable],
        freshness: null,
      };
    case "Unavailable":
      return { kind: "unavailable", failure: { code: "forbidden", message: "No." } };
    case "Connecting":
      return { kind: "connecting" };
    case "Missing":
      return { kind: "missing", ran: true };
    default:
      return { kind: "pending" };
  }
};

/**
 * Drive a value host's lifecycle through generated targets, answering its
 * reads when told to. After every step the host names the cell of the
 * binding whose value it shows, with its selector, and nothing while it
 * shows no value.
 */
/** What a value model has seen of the lifecycle's effects. */
interface Seen {
  /** The read on its way. */
  reading: Values.Reading | null;
  /** The variable whose binding holds the value the host shows. */
  shown: number | null;
}

const valueModel = (commands: ReadonlyArray<ValueCommand>): boolean => {
  const host = element();
  let state = Values.initial;
  let selector = "metrics";
  const seen: Seen = { reading: null, shown: null };
  const apply = (message: Values.Message<number>) => {
    const step = Values.transition(state, message);
    state = step.state;
    for (const effect of step.effects) {
      if (effect._tag === "Read") {
        seen.reading = effect.read;
      } else if (effect._tag === "Cancel") {
        seen.reading = null;
      } else if (effect._tag === "Show") {
        seen.shown = effect.payload;
      } else if (effect._tag === "Clear") {
        seen.shown = null;
      }
    }
    Lens.mark(host, Values.source(state, selector));
  };
  for (const command of commands) {
    if (command._tag === "Answer") {
      const reading = seen.reading;
      if (reading === null) {
        continue;
      }
      const { key } = reading;
      seen.reading = null;
      apply({
        _tag: "Answered",
        read: reading,
        answer: command.ok
          ? {
              ok: true,
              fingerprint: `${key.executionId}@${key.update}`,
              mimetype: null,
              payload: Number(key.executionId.slice(1)),
            }
          : { ok: false, failure: { code: "value-not-found", message: "Gone." } },
      });
    } else if (command._tag === "Retarget") {
      selector = command.selector;
      apply({ _tag: "Retargeted" });
    } else if (command._tag === "Release") {
      apply({ _tag: "Released" });
    } else {
      apply({ _tag: "Observed", target: target(command) });
    }
    const cell = seen.shown === null ? null : CELLS[seen.shown];
    if (!names(host, cell ?? null, selector)) {
      return false;
    }
  }
  return true;
};

/** The executions a cell host can show, and the cell each belongs to. */
const EXECUTIONS = new Map([
  ["e1", "c1"],
  ["e2", "c1"],
  ["e3", "c2"],
]);

const CellCommand = Schema.Union([
  Schema.TaggedStruct("Connecting", {}),
  Schema.TaggedStruct("Unavailable", {}),
  Schema.TaggedStruct("Missing", {}),
  Schema.TaggedStruct("Pending", { cell: Schema.Literals(["c1", "c2"]) }),
  Schema.TaggedStruct("Result", {
    execution: Schema.Literals(["e1", "e2", "e3"]),
    completed: Schema.Boolean,
    failed: Schema.Boolean,
  }),
  Schema.TaggedStruct("Retarget", {}),
  Schema.TaggedStruct("Release", {}),
]);
type CellCommand = typeof CellCommand.Type;

const message = (command: CellCommand): Cells.Message => {
  switch (command._tag) {
    case "Retarget":
      return Cells.Message.Retargeted();
    case "Release":
      return Cells.Message.Released();
    case "Connecting":
      return Cells.Message.Observed({ observation: Cells.Observation.Connecting() });
    case "Missing":
      return Cells.Message.Observed({ observation: Cells.Observation.Missing({ ran: true }) });
    case "Unavailable":
      return Cells.Message.Observed({
        observation: Cells.Observation.Unavailable({
          failure: { code: "cell-name-missing", message: "Choose a cell name.", traceback: null },
        }),
      });
    case "Pending":
      return Cells.Message.Observed({
        observation: Cells.Observation.Pending({
          cellId: command.cell,
          executionId: null,
          console: [],
          previous: null,
        }),
      });
    case "Result":
      return Cells.Message.Observed({
        observation: Cells.Observation.Result({
          runtimeId: "rt-1",
          completed: command.completed,
          freshness: null,
          shown: {
            cellId: EXECUTIONS.get(command.execution) ?? null,
            executionId: command.execution,
            media: { mimetype: "text/plain", data: command.execution },
            console: [],
            failure:
              command.failed && command.completed
                ? { code: "execution-failed", message: "Boom.", traceback: null }
                : null,
          },
        }),
      });
  }
};

/**
 * Drive a cell host's lifecycle through generated observations. After every
 * step the host names the cell whose execution it shows, and nothing while
 * it shows no execution.
 */
const cellModel = (commands: ReadonlyArray<CellCommand>): boolean => {
  const host = element();
  let state = Cells.initial;
  // The execution the host shows.
  let shown: string | null = null;
  for (const command of commands) {
    const step = Cells.transition(state, message(command));
    state = step.state;
    // A host that leaves the document closes the parts that showed its result.
    if (command._tag === "Release") {
      shown = null;
    }
    for (const effect of step.effects) {
      if (effect._tag === "Render") {
        shown = effect.shown.executionId;
      } else if (effect._tag === "Clear") {
        shown = null;
      }
    }
    Lens.mark(host, Cells.source(state));
    const cell = shown === null ? null : (EXECUTIONS.get(shown) ?? null);
    if (!names(host, cell, null, true)) {
      return false;
    }
  }
  return true;
};

describe("Lens provenance", () => {
  it.prop(
    "a value host names the binding of the value it shows, and nothing while it shows none",
    [Schema.Array(ValueCommand).check(Schema.isMaxLength(24))],
    ([commands]) => valueModel(commands),
    { arbitrary: { runs: 500, size: 30 } },
  );

  it.prop(
    "a cell host names the cell whose output it shows, and nothing while it shows none",
    [Schema.Array(CellCommand).check(Schema.isMaxLength(24))],
    ([commands]) => cellModel(commands),
    { arbitrary: { runs: 500, size: 30 } },
  );
});
