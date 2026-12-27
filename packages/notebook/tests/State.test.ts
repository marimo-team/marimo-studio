import { describe, expect, test } from "vite-plus/test";

import * as State from "../src/State.ts";
import { event, events, fold } from "./fixtures.ts";

const snapshot = events("notebook-snapshot.sse");
const live = fold(snapshot);
const [analysis] = snapshot.flatMap((item) =>
  !("_tag" in item) && item.event === "analysis" ? [item] : [],
);

test("a cell marimo renders before the cells it depends on is no run", () => {
  const state = State.view(live);
  const ran = (...ids: ReadonlyArray<string>) =>
    State.hasRun({
      ...state,
      executions: Object.fromEntries(
        Object.entries(state.executions).filter(([, { cell_id: id }]) => ids.includes(id ?? "")),
      ),
    });
  const { cells } = state.analysis!;
  const [child] = Object.entries(cells).find(([, cell]) => (cell.parents ?? []).length > 0)!;

  expect(State.hasRun(state)).toBe(true);
  expect(ran()).toBe(false);
  expect(ran(child)).toBe(false);
  expect(ran(child, ...Object.keys(cells))).toBe(true);
});

describe("State.reduce", () => {
  test("publishes the snapshot's document at ready, with cells in document order", () => {
    const beforeReady = State.view(fold(snapshot.slice(0, -1)));
    const state = State.view(live);

    expect(beforeReady.document).toBeNull();
    expect(state.document?.cells.map((cell) => cell.id)).toEqual(state.document?.order);
    expect(state.document?.cells.map((cell) => cell.name)).toContain("threshold_out");
  });

  test("publishes snapshot analysis alongside its document at ready", () => {
    expect(State.view(fold(snapshot.slice(0, -1))).analysis).toBeNull();
    expect(State.view(live).analysis?.cells["SFPL"]).toEqual({
      defs: ["doubled"],
      refs: ["threshold"],
      parents: ["Xref"],
      diagnostics: [],
    });
  });

  test("applies late analysis for the current document and notebook", () => {
    const ready = fold(snapshot.filter((item) => item.event !== "analysis"));
    const { analysis: record } = analysis.data;
    const foreign = event("analysis", { analysis: { ...record, notebook_id: "other" } }, "200");
    const stale = event("analysis", { analysis: { ...record, document_etag: "old" } }, "201");

    expect(State.view(ready).analysis).toBeNull();
    expect(State.view(fold([foreign], ready)).analysis).toBeNull();
    expect(State.view(fold([stale], ready)).analysis).toBeNull();
    expect(State.view(fold([event("analysis", analysis.data, "202")], ready)).analysis).toEqual(
      record,
    );
  });

  test("invalidates analysis when the document changes", () => {
    const { cells: _cells, ...revision } = State.view(live).document!;
    const document = { ...revision, version: revision.version + 1, etag: "d2" };
    const edited = fold([event("document", { document }, "200")], live);

    expect(State.view(edited).analysis).toBeNull();
    expect(State.view(fold([event("analysis", analysis.data, "201")], edited)).analysis).toBeNull();
  });

  test("keeps document analysis while a replacement runtime starts", () => {
    const runtime = State.view(live).runtime!;
    const restarted = fold(
      [
        event("runtime.removed", { id: runtime.id }, "200"),
        event("runtime", { runtime: { ...runtime, id: "replacement" } }, "201"),
      ],
      live,
    );

    expect(State.view(restarted).analysis).toEqual(analysis.data.analysis);
  });

  test("prefers a binding from a cell that defines the name in the current document", () => {
    const current = State.variable(State.view(live), "doubled")!;
    const other = Object.values(State.view(live).executions).find((e) => e.cell_id === "Hbol")!;
    const variable = {
      ...current,
      id: "earlier-doubled",
      execution_id: other.id,
      revision: { execution_id: other.id, update: 0 },
    };
    const state = State.view(fold([event("variable", { variable }), ...snapshot]));

    expect(State.variable(state, "doubled")).toEqual(current);
  });

  test("selects a cell's latest execution, output, and console by name", () => {
    const state = State.view(live);
    const cell = State.cell(state, "threshold_out");
    const execution = cell && State.latestExecution(state, cell.id);

    expect(execution?.state.status).toBe("completed");
    expect(State.output(state, execution!.id)?.media).toEqual({
      mimetype: "text/html",
      data: "<pre class='text-xs'>20</pre>",
    });
    expect(State.console(state, execution!.id).map((entry) => entry.content)).toEqual([
      { kind: "text", stream: "stdout", text: "doubled 20\n" },
    ]);
    expect(State.variable(state, "doubled")?.preview).toBe("20");
  });

  test("leaves anonymous cells unselectable by name", () => {
    expect(State.cell(State.view(live), "_")).toBeUndefined();
  });

  test("a rerun removes the previous execution and its items before the next one", () => {
    const rerun = events("rerun.sse");
    const removed = rerun.findIndex((item) => item.event === "execution.removed");
    const between = State.view(fold(rerun.slice(0, removed + 1), live));
    const after = State.view(fold(rerun, live));
    const cell = State.cell(after, "threshold_out")!;

    expect(State.latestExecution(between, cell.id)).toBeUndefined();
    expect(State.variable(between, "doubled")).toBeUndefined();
    const execution = State.latestExecution(after, cell.id)!;
    expect(State.output(after, execution.id)?.media?.data).toBe("<pre class='text-xs'>110</pre>");
    expect(State.variable(after, "doubled")?.preview).toBe("110");
  });

  test("a queued execution is the latest while the completed one is still retained", () => {
    const rerun = events("rerun.sse");
    const queued = rerun.find(
      (item) =>
        !("_tag" in item) &&
        item.event === "execution" &&
        item.data.execution.state.status === "queued",
    )!;
    const state = State.view(fold([queued], live));
    const cell = State.cell(state, "threshold_out")!;

    expect(State.latestExecution(state, cell.id)?.state.status).toBe("queued");
  });

  test("a cell shows its result until the execution that replaces it shows another", () => {
    const steps = events("superseded.sse");
    const cell = State.cell(State.view(live), "threshold_out")!;
    const first = State.latestExecution(State.view(live), cell.id)!.id;
    const seen = steps.map((_, index) => {
      const state = State.view(fold(steps.slice(0, index + 1), live));
      return [
        State.latestExecution(state, cell.id)?.id,
        State.result(state, cell.id)?.id,
        State.displayed(state, cell.id)?.media?.data.replaceAll(/<[^>]+>/g, ""),
      ];
    });

    expect(seen).toEqual([
      [first, first, "20"], // variable.removed
      ["e2", first, "20"], // e2 queued
      [first, first, "20"], // e2 skipped as superseded
      [first, first, "20"], // e2 removed
      ["e3", first, "20"], // e3 queued
      ["e3", first, "20"], // e3 running
      ["e3", first, "110"], // e3 sets its output
      ["e3", first, "110"], // e3 binds its variable
      ["e3", "e3", "110"], // e3 completed
      ["e3", "e3", "110"], // the first execution removed
    ]);
  });

  test("an output without media clears what the cell shows, while it runs too", () => {
    const steps = events("superseded.sse");
    const cleared = event("output", {
      output: { id: "e3:output", execution_id: "e3", media: null },
    });
    const cell = State.cell(State.view(live), "threshold_out")!;
    const running = fold(steps.slice(0, 6), live);

    for (const records of [running, fold(steps.slice(6, 7), running)]) {
      const state = State.view(fold([cleared], records));
      expect(State.displayed(state, cell.id)).toMatchObject({ execution_id: "e3", media: null });
    }
  });

  test("the first removal of a marimo 0.26.0 rerun drops the whole execution", () => {
    const [queued, output] = events("rerun.sse");
    const state = State.view(fold([queued, output], live));
    const cell = State.cell(state, "threshold_out")!;

    expect(output.event).toBe("output.removed");
    expect(State.latestExecution(state, cell.id)).toBeUndefined();
    expect(State.variable(state, "doubled")).toBeUndefined();
    expect(Object.keys(state.executions)).toHaveLength(
      Object.keys(State.view(live).executions).length - 1,
    );
  });

  test("execution.removed also drops the execution's inputs", () => {
    const inputs = events("inputs.sse");
    const opened = fold([...events("notebook-events.sse"), ...inputs.slice(0, -1)]);
    const removed = State.view(fold(inputs.slice(-1), opened));

    expect(inputs.at(-1)?.event).toBe("execution.removed");
    expect(Object.keys(State.view(opened).inputs)).toEqual(["i1", "i2"]);
    expect(removed.inputs).toEqual({});
    expect(Object.values(removed.consoles).map((entry) => entry.execution_id)).toEqual(["e7"]);
  });

  test("records the error of a failed execution", () => {
    const state = State.view(fold([...events("notebook-events.sse"), ...events("run-failed.sse")]));
    const execution = state.executions["e8"];

    expect(execution?.state.status === "completed" && execution.state.outcome).toMatchObject({
      kind: "failed",
      error: { name: "ZeroDivisionError", message: "division by zero" },
    });
  });

  test("reset discards everything before the snapshot that follows it", () => {
    const state = State.view(fold([event("reset", {})], live));

    expect(state).toEqual(State.view(State.initial()));
  });

  test("a live document change publishes at its document event", () => {
    const opened = fold(events("notebook-events.sse"));
    const [cell] = State.view(opened).document!.cells;
    const renamed = { ...cell, name: "imports", etag: "e2", version: 2 };
    const pending = fold([event("cell", { cell: renamed }, "200")], opened);
    const document = { ...State.view(opened).document!, version: 2, etag: "d2" };
    const { cells: _cells, ...revision } = document;
    const published = fold([event("document", { document: revision }, "201")], pending);

    expect(State.view(pending).document?.cells[0]?.name).toBe("_");
    expect(State.view(published).document?.cells[0]?.name).toBe("imports");
  });

  test("ignores an event it does not know", () => {
    const next = fold([event("comment", { text: "a later protocol" }, "900")], live);

    expect(State.view(next)).toEqual(State.view(live));
  });
});
