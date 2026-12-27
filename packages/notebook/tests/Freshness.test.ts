import { describe, expect, test } from "vite-plus/test";

import * as Freshness from "../src/Freshness.ts";
import * as State from "../src/State.ts";
import { event, events, fold } from "./fixtures.ts";

// The spec's example: `c3` binds `x` in `e12`, and `k7f2` reads it in `e13`.
const ran = fold([...events("notebook-events.sse"), ...events("run-cells.sse")]);
const freshness = (records: State.Records, executionId: string) => {
  const state = State.view(records);
  return Freshness.forState(state)(state.executions[executionId]);
};
const variableX = (update: number) =>
  event(
    "variable",
    {
      variable: {
        id: "e12-x",
        execution_id: "e12",
        name: "x",
        revision: { execution_id: "e12", update },
        type: "int",
        preview: "22",
      },
    },
    "120",
  );

describe("Freshness.forState", () => {
  test("results whose code and inputs are unchanged are current", () => {
    expect(freshness(ran, "e12")).toEqual({ kind: "current" });
    expect(freshness(ran, "e13")).toEqual({ kind: "current" });
  });

  test("an update to a value a result read makes it outdated as updated", () => {
    const updated = fold([variableX(1)], ran);

    expect(freshness(updated, "e13")).toEqual({ kind: "outdated", reason: "updated" });
    expect(freshness(updated, "e12")).toEqual({ kind: "current" });
  });

  test("a result the host sends again with the updated value is current again", () => {
    const updated = fold([variableX(1)], ran);
    const { state, ...execution } = State.view(ran).executions["e13"];
    const resent = (update: number) =>
      event("execution", {
        execution: {
          ...execution,
          state: { ...state, depends_on: { x: { execution_id: "e12", update } } },
        },
      });

    expect(freshness(fold([resent(1)], updated), "e13")).toEqual({ kind: "current" });
    expect(freshness(fold([variableX(2), resent(1)], updated), "e13")).toEqual({
      kind: "outdated",
      reason: "updated",
    });
  });

  test("editing a cell outdates its result and results that read what it bound", () => {
    const [, c3] = State.view(ran).document!.cells;
    const edited = fold(
      [
        event(
          "cell",
          { cell: { ...c3, code: "x = 22", code_fingerprint: "11aa", version: 2 } },
          "121",
        ),
        event("document", { document: { ...documentOf(ran), version: 2, etag: "d2" } }, "122"),
      ],
      ran,
    );

    expect(freshness(edited, "e12")).toEqual({ kind: "outdated", reason: "edited" });
    expect(freshness(edited, "e13")).toEqual({ kind: "outdated", reason: "edited" });
  });

  test("rerunning the cell that bound a value outdates its readers as replaced", () => {
    const rerun = fold(
      [
        event("variable.removed", { id: "e12-x" }, "130"),
        event("execution.removed", { id: "e12" }, "131"),
        event(
          "variable",
          {
            variable: {
              id: "e14-x",
              execution_id: "e14",
              name: "x",
              revision: { execution_id: "e14", update: 0 },
              type: "int",
              preview: "21",
            },
          },
          "132",
        ),
      ],
      ran,
    );

    expect(freshness(rerun, "e13")).toEqual({ kind: "outdated", reason: "replaced" });
  });

  test("replaced ranks before updated and edited", () => {
    const [, , k7f2] = State.view(ran).document!.cells;
    const both = fold(
      [
        event("variable.removed", { id: "e12-x" }, "140"),
        event("cell", { cell: { ...k7f2, code_fingerprint: "22bb", version: 2 } }, "141"),
        event("document", { document: { ...documentOf(ran), version: 2, etag: "d3" } }, "142"),
      ],
      ran,
    );

    expect(freshness(both, "e13")).toEqual({ kind: "outdated", reason: "replaced" });
  });

  test("scratch and unfinished executions have no freshness", () => {
    const scratch = fold(events("run-failed.sse"), ran);
    const queued = fold(events("run-cells.sse").slice(0, 2), fold(events("notebook-events.sse")));

    expect(freshness(scratch, "e8")).toBeNull();
    expect(freshness(queued, "e12")).toBeNull();
  });
});

function documentOf(records: State.Records) {
  const { cells: _cells, ...document } = State.view(records).document!;
  return document;
}
