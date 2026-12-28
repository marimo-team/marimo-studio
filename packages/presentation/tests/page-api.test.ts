import * as Problems from "@marimo-team/host-protocol/Problems";
import { afterEach, beforeEach, describe, expect, test, vi } from "vite-plus/test";

import type { Freshness, NotebookSnapshot, RequestOptions, ValueState } from "../src/api.ts";
import type { Lease } from "../src/Connection.ts";

import { StudioError } from "../src/api.ts";
import { open } from "../src/page.ts";
import { Readiness } from "../src/Readiness.ts";
import { resolver } from "../src/Sources.ts";
import * as Values from "../src/values/Host.ts";
import { arrowBytes } from "./arrow-fixture.ts";
import {
  completed,
  edited,
  fakeConnection,
  fakeHost,
  fakeSource,
  execution,
  failed,
  notebook as record,
  output,
  pageOf,
  reading,
  run,
  runtime,
  snapshot,
  variable,
} from "./fake-notebook.ts";

const connection = fakeConnection();
const page = pageOf(fakeSource(connection));
const connect = (options: RequestOptions = {}, from = page) =>
  open(from, options, (problem) => new StudioError(problem.code, problem.message, problem.hint));

let lease: Lease;
let host: ReturnType<typeof fakeHost>;

beforeEach(() => {
  lease = connection.hold();
  host = fakeHost(lease);
});

afterEach(() => {
  lease.release();
});

const opened = async (operations?: ReadonlyArray<string>) => {
  const pending = connect();
  await host.connected();
  await host.send(...snapshot(operations === undefined ? {} : { operations }));
  return pending;
};

describe("connect()", () => {
  test("resolves at ready to the notebook's state as plain data", async () => {
    const notebook = await opened();

    expect(notebook.name).toBe("report");
    expect(notebook.operations).toContain("runtime.run");
    expect(notebook.cell("summary")).toEqual({
      name: "summary",
      id: "c1",
      shown: true,
      status: "succeeded",
      output: { mimetype: "text/html", data: "<p id='summary'>20</p>" },
      freshness: { kind: "current" },
      error: null,
    });
    expect(notebook.snapshot()).toMatchObject({
      connection: "live",
      cells: [{}, { status: "idle" }],
    });
    notebook.close();
  });

  test("says which cells the page does not show and gives none of their results", async () => {
    // A host that runs the notebook in the page sends every cell's results.
    const narrow = fakeConnection(undefined, null, { cells: new Set(["summary"]), code: false });
    const held = narrow.hold();
    const sending = fakeHost(held);
    const pending = connect({}, pageOf(fakeSource(narrow)));
    await sending.connected();
    const cleared = { id: "e1:output", execution_id: "e1", media: null };
    await sending.send(
      ...snapshot({
        records: [
          { event: "output", data: { output: cleared } },
          execution("chart", "c2", failed("secret detail")),
          output("chart", "partial"),
        ],
      }),
    );
    const notebook = await pending;

    expect(notebook.cell("summary")).toMatchObject({ shown: true, output: null, error: null });
    expect(notebook.cell("chart")).toMatchObject({
      shown: false,
      status: "failed",
      output: null,
      error: { name: "ValueError", message: "" },
    });
    notebook.close();
    held.release();
  });

  test("matches the latest execution and its output to each named cell", async () => {
    const pending = connect();
    await host.connected();
    await host.send(
      ...snapshot({
        records: [
          execution("latest", "c1", { status: "queued" }),
          output("latest", "pending"),
          execution("chart", "c2"),
          output("chart", "figure"),
        ],
      }),
    );
    const notebook = await pending;
    expect(
      notebook.snapshot().cells.map((cell) => [cell.name, cell.status, cell.output?.data]),
    ).toEqual([
      ["summary", "queued", "pending"],
      ["chart", "succeeded", "figure"],
    ]);
    notebook.close();
  });

  test("gives a cell's previous output until its rerun sets or clears one", async () => {
    const pending = connect();
    await host.connected();
    await host.send(...snapshot({ records: [execution("next", "c1", { status: "queued" })] }));
    const notebook = await pending;
    expect(notebook.cell("summary")).toMatchObject({
      status: "queued",
      output: { data: "<p id='summary'>20</p>" },
      freshness: null,
    });

    await host.send({
      event: "output",
      id: "c-2",
      data: { output: { id: "next:output", execution_id: "next", media: null } },
    });
    await vi.waitFor(() => expect(notebook.cell("summary")?.output).toBeNull());
    notebook.close();
  });

  test("delivers each new snapshot to subscribers", async () => {
    const notebook = await opened();
    const delivered = new Promise((resolve) => {
      notebook.subscribe(resolve);
    });

    await host.send({ ...output("e1", "<p>21</p>"), id: "c-2" });

    expect(await delivered).toMatchObject({ cells: [{ output: { data: "<p>21</p>" } }, {}] });
    notebook.close();
  });

  test("reports a listener exception and continues delivering later updates", async () => {
    const notebook = await opened();
    const error = new Error("subscriber failed");
    const report = vi.fn<(error: unknown) => void>();
    vi.stubGlobal("reportError", report);
    try {
      notebook.subscribe(() => {
        throw error;
      });
      const listener = vi.fn<(snapshot: NotebookSnapshot) => void>();
      notebook.subscribe(listener);
      for (const data of ["first", "second"]) {
        await host.send({ ...output("e1", data), id: data });
        await vi.waitFor(() =>
          expect(listener).toHaveBeenLastCalledWith(
            expect.objectContaining({
              connection: "live",
              cells: [
                expect.objectContaining({ output: { mimetype: "text/html", data } }),
                expect.anything(),
              ],
            }),
          ),
        );
      }
      expect(report.mock.calls).toEqual([[error], [error]]);
    } finally {
      notebook.close();
      vi.unstubAllGlobals();
    }
  });

  test("publishes a terminal failure once with the last cells", async () => {
    const notebook = await opened();
    const cells = notebook.snapshot().cells;
    const listener = vi.fn<(snapshot: NotebookSnapshot) => void>();
    notebook.subscribe(listener);
    try {
      await host.send({ event: "notebook", data: { notebook: { ...record, id: "another" } } });
      await vi.waitFor(() => expect(notebook.snapshot().connection).toBe("failed"));
      expect(listener.mock.calls).toEqual([
        [expect.objectContaining({ connection: "failed", cells })],
      ]);
    } finally {
      notebook.close();
    }
  });

  test("rejects with the signal's reason once aborted", async () => {
    const controller = new AbortController();
    const pending = connect({ signal: controller.signal });
    controller.abort(new Error("left the page"));

    await expect(pending).rejects.toThrow("left the page");
  });
});

describe("Notebook.run()", () => {
  test("runs the named cells at the versions the page read", async () => {
    const notebook = await opened();
    const ran = notebook.run(["summary"]);
    const command = await host.answer({ kind: "accept" });

    await expect(ran).resolves.toBeUndefined();
    expect(command).toMatchObject({
      operation: "runtime.run",
      payload: { cells: [{ id: "c1", etag: "etag-c1" }] },
    });
    notebook.close();
  });

  test("rejects with forbidden when the view may not run cells", async () => {
    const notebook = await opened(["runtime.start"]);

    await expect(notebook.run(["summary"])).rejects.toMatchObject({
      name: "StudioError",
      code: "forbidden",
    });
    notebook.close();
  });

  test("rejects with the code of the host's problem", async () => {
    const notebook = await opened();
    const ran = notebook.run(["summary"]);
    await host.answer({ kind: "reject", problem: Problems.ConflictProblem.make() });

    await expect(ran).rejects.toBeInstanceOf(StudioError);
    await expect(ran).rejects.toMatchObject({ code: "conflict" });
    notebook.close();
  });

  test("rejects a name the notebook does not have", async () => {
    const notebook = await opened();

    await expect(notebook.run(["nope"])).rejects.toMatchObject({ code: "unknown-cell" });
    notebook.close();
  });

  test("rejects with the signal's reason when aborted before the host answers", async () => {
    const notebook = await opened();
    const controller = new AbortController();
    const ran = notebook.run(["summary"], { signal: controller.signal });
    controller.abort(new Error("cancelled by the page"));

    await expect(ran).rejects.toThrow("cancelled by the page");
    notebook.close();
  });
});

describe("Notebook.set()", () => {
  const controls = [...reading, "studio.widget.read", "studio.widget.send"];
  const withTotal = async (operations: ReadonlyArray<string> = controls) => {
    const pending = connect();
    await host.connected();
    await host.send(
      ...snapshot({ operations, records: [runtime("rt-1"), variable("v1", "e1", "total")] }),
    );
    return pending;
  };

  test("sets the controls that variables hold, once the host accepts them", async () => {
    // A view may change controls without reading values.
    const notebook = await withTotal(["studio.widget.read", "studio.widget.send"]);
    const set = notebook.set({ total: 5 });
    const command = await host.answer({ kind: "accept" });

    await expect(set).resolves.toBeUndefined();
    expect(command).toMatchObject({
      operation: "studio.widget.send",
      payload: { kind: "set_controls", controls: { total: 5 } },
    });
    notebook.close();
  });

  test("says why a page may not set a control, in the words value() and run() use", async () => {
    const notebook = await withTotal();
    const hidden = notebook.set({ total: 5 });
    const detail = "This view shows no control named total";
    await host.answer({ kind: "reject", problem: Problems.ForbiddenProblem.make({ detail }) });

    await expect(hidden).rejects.toMatchObject({
      name: "StudioError",
      code: "projection-target-not-allowed",
      message: detail,
    });
    await expect(notebook.set({ missing: 5 })).rejects.toMatchObject({ code: "value-missing" });
    await expect(notebook.set({ "total.value": 5 })).rejects.toMatchObject({
      code: "projection-target-invalid",
    });
    await expect(notebook.set({ "lab:total": 5 })).rejects.toMatchObject({
      code: "unknown-source",
    });
    await expect(notebook.set({})).rejects.toMatchObject({ code: "invalid-request" });
    notebook.close();
  });

  test("rejects with forbidden when the view may not change controls", async () => {
    const notebook = await withTotal([...reading, "studio.widget.read"]);

    await expect(notebook.set({ total: 5 })).rejects.toMatchObject({
      code: "forbidden",
      hint: 'Add "controls" to the capabilities in view.toml.',
    });
    notebook.close();
  });

  test("names the host when it offers no control calls, whatever the view's grant", async () => {
    const notebook = await withTotal(reading);

    await expect(notebook.set({ total: 5 })).rejects.toMatchObject({
      code: "unsupported-operation",
      hint: expect.not.stringContaining("view.toml"),
    });
    notebook.close();
  });

  test("waits for the runtime until the page aborts it", async () => {
    const notebook = await opened(controls);
    const controller = new AbortController();
    const set = notebook.set({ total: 5 }, { signal: controller.signal });
    controller.abort(new Error("left the page"));

    await expect(set).rejects.toThrow("left the page");
    notebook.close();
  });
});

describe("Notebook.value()", () => {
  const withMetrics = async (operations: ReadonlyArray<string> = reading) => {
    const pending = connect();
    await host.connected();
    await host.send(...snapshot({ operations, records: [variable("v1", "e1", "metrics")] }));
    return pending;
  };

  test("reads JSON by default and resolves with the revision it was read at", async () => {
    const notebook = await withMetrics();
    const value = notebook.value("metrics.total");
    const request = await host.read({
      kind: "media",
      revision: { execution_id: "e1", update: 0 },
      media: { mimetype: "application/json", data: "42" },
    });

    await expect(value).resolves.toEqual({
      value: 42,
      revision: { executionId: "e1", update: 0 },
    });
    expect(request).toEqual({
      name: "metrics.total",
      accept: "application/json",
      revision: { execution_id: "e1", update: 0 },
    });
    notebook.close();
  });

  test("reads a table on request", async () => {
    const notebook = await withMetrics();
    const value = notebook.value("metrics", { codec: "arrow-ipc-v1" });
    const request = await host.read({
      kind: "bytes",
      revision: { execution_id: "e1", update: 0 },
      mimetype: "application/vnd.apache.arrow.stream",
      bytes: arrowBytes(),
    });

    expect(request.accept).toBe("application/vnd.apache.arrow.stream");
    expect((await value).value).toMatchObject({ numRows: 2, numCols: 2 });
    notebook.close();
  });

  test("rejects with the code a host reports for the read", async () => {
    const notebook = await withMetrics();
    const value = notebook.value("metrics.secret");
    await host.read({ kind: "reject", problem: Problems.ForbiddenProblem.make() });

    await expect(value).rejects.toMatchObject({
      name: "StudioError",
      code: "projection-target-not-allowed",
    });
    notebook.close();
  });

  test("rejects an invalid selector without reading", async () => {
    const notebook = await withMetrics();

    await expect(notebook.value("metrics.")).rejects.toMatchObject({
      code: "projection-target-invalid",
    });
    notebook.close();
  });

  test("rejects a revision conflict at the current binding", async () => {
    const notebook = await withMetrics();
    try {
      const value = notebook.value("metrics.total");
      await Promise.all([
        host.read({ kind: "reject", problem: Problems.ConflictProblem.make() }),
        expect(value).rejects.toMatchObject({ code: "value-changed" }),
      ]);
    } finally {
      notebook.close();
    }
  });

  test("reads the replacement binding when a read races a rebind", async () => {
    const notebook = await withMetrics();
    try {
      const value = notebook.value("metrics.total");
      const old = await host.valueRead();
      await host.send(variable("v1", "e1", "metrics", 1));
      const replacement = await host.valueRead();
      expect(replacement.revision).toEqual({ execution_id: "e1", update: 1 });
      await old.reply({
        kind: "media",
        revision: { execution_id: "e1", update: 0 },
        media: { mimetype: "application/json", data: "42" },
      });
      await replacement.reply({
        kind: "media",
        revision: { execution_id: "e1", update: 1 },
        media: { mimetype: "application/json", data: "43" },
      });
      await expect(value).resolves.toEqual({
        value: 43,
        revision: { executionId: "e1", update: 1 },
      });
    } finally {
      notebook.close();
    }
  });

  test("rejects a name no cell binds", async () => {
    const notebook = await withMetrics();

    await expect(notebook.value("nothing")).rejects.toMatchObject({ code: "value-missing" });
    notebook.close();
  });

  test("rejects a bound value when its source does not offer value reads", async () => {
    const notebook = await withMetrics([]);
    try {
      await expect(notebook.value("metrics.total")).rejects.toMatchObject({
        code: "value-unavailable",
      });
    } finally {
      notebook.close();
    }
  });

  test("closing the page notebook rejects its pending read", async () => {
    const notebook = await withMetrics();
    const value = notebook.value("metrics.total");
    await host.valueRead();
    notebook.close();
    await expect(value).rejects.toMatchObject({ code: "closed" });
  });

  test("rejects with the signal's reason when aborted before the host answers", async () => {
    const notebook = await withMetrics();
    const controller = new AbortController();
    const value = notebook.value("metrics.total", { signal: controller.signal });
    controller.abort(new Error("left the page"));

    await expect(value).rejects.toThrow("left the page");
    notebook.close();
  });
});

describe("Notebook.follow()", () => {
  const withMetrics = async (update = 0) => {
    const pending = connect();
    await host.connected();
    await host.send(
      ...snapshot({ operations: reading, records: [variable("v1", "e1", "metrics", update)] }),
    );
    return pending;
  };
  const json = (data: string, update = 0, execution = "e1", variableId = "v1") => ({
    kind: "media" as const,
    variableId,
    revision: { execution_id: execution, update },
    media: { mimetype: "application/json", data },
  });
  /** A listener that keeps every state it received, and waits for one. */
  const listening = () => {
    const states: Array<ValueState> = [];
    return {
      states,
      listener: (state: ValueState) => {
        states.push(state);
      },
      reaches: (state: Partial<ValueState>) =>
        vi.waitFor(() => expect(states.at(-1)).toEqual(expect.objectContaining(state))),
    };
  };
  const current: Freshness = { kind: "current" };

  test("reports the value's state now and after each change", async () => {
    const notebook = await withMetrics();
    const { states, listener, reaches } = listening();
    notebook.follow("metrics.total", listener);
    expect(states).toEqual([]);

    await host.read(json("42"));
    await reaches({ status: "ready" });
    await host.send(run("c-2", { status: "queued" }), {
      event: "variable.removed",
      id: "c-3",
      data: { id: "v1" },
    });
    await reaches({ status: "updating" });
    await host.send(
      { ...execution("e2", "c1"), id: "c-4" },
      { ...variable("v2", "e2", "metrics"), id: "c-5" },
      run("c-6", completed),
    );
    await host.read(json("43", 0, "e2", "v2"));
    await reaches({ status: "ready", value: 43 });

    const first = { value: 42, revision: { executionId: "e1", update: 0 } };
    expect(states).toEqual([
      { status: "loading" },
      { status: "ready", ...first, freshness: current },
      { status: "updating", ...first, freshness: { kind: "outdated", reason: "replaced" } },
      {
        status: "ready",
        value: 43,
        revision: { executionId: "e2", update: 0 },
        freshness: current,
      },
    ]);
    notebook.close();
  });

  test("reports a value outdated once the cell that bound it is edited", async () => {
    const notebook = await withMetrics();
    const { states, listener, reaches } = listening();
    notebook.follow("metrics", listener);
    await host.read(json('{"total":42}'));
    await reaches({ status: "ready", freshness: current });

    await host.send(...edited);
    await reaches({ freshness: { kind: "outdated", reason: "edited" } });

    expect(states.at(-1)).toMatchObject({ status: "ready", value: { total: 42 } });
    notebook.close();
  });

  test("shares one read with the page's hosts and gives each reader its own copy", async () => {
    const notebook = await withMetrics();
    const element = document.createElement("span");
    element.setAttribute("mo-value", "metrics");
    document.body.append(element);
    const stop = Values.start(document.body, {
      resolve: resolver(page),
      readiness: new Readiness(document.createElement("html")),
    });
    const first = listening();
    const second = listening();
    notebook.follow("metrics", first.listener);
    notebook.follow("metrics", second.listener);

    await host.read(json('{"total":42}'));

    await first.reaches({ status: "ready", value: { total: 42 } });
    await second.reaches({ status: "ready", value: { total: 42 } });
    await vi.waitFor(() => expect(element.textContent).toBe('{"total":42}'));
    expect(first.states.at(-1)?.value).not.toBe(second.states.at(-1)?.value);
    element.remove();
    stop();
    notebook.close();
  });

  test("never reports a value older than the record that names it", async () => {
    const notebook = await withMetrics(1);
    const { states, listener, reaches } = listening();
    notebook.follow("metrics.total", listener);

    await host.read(json("41", 0));
    await reaches({ status: "error" });
    await host.send({ ...variable("v1", "e1", "metrics", 2), id: "c-2" });
    await host.read(json("42", 2));
    await reaches({ status: "ready" });

    expect(states.map(({ status, value }) => [status, value])).toEqual([
      ["loading", undefined],
      ["error", undefined],
      ["loading", undefined],
      ["ready", 42],
    ]);
    notebook.close();
  });

  test("reads a table as Arrow, and only the codec a page asks for", async () => {
    const notebook = await withMetrics();
    const { listener, reaches } = listening();
    const stop = notebook.follow("metrics", listener);
    const request = await host.read({
      kind: "bytes",
      variableId: "v1",
      revision: { execution_id: "e1", update: 0 },
      mimetype: "application/vnd.apache.arrow.stream",
      bytes: arrowBytes(),
    });
    await reaches({ status: "ready", value: expect.objectContaining({ numRows: 2 }) });
    stop();
    notebook.follow("metrics", listener, { codec: "json-v1" });
    const narrowed = await host.read(json("[]"));

    expect(request.accept).toBe("application/vnd.apache.arrow.stream,application/json");
    expect(narrowed.accept).toBe("application/json");
    notebook.close();
  });

  test("reports an invalid name, a missing variable, and a refused read", async () => {
    const notebook = await withMetrics();
    const [invalid, missing, refused] = [listening(), listening(), listening()];
    notebook.follow("metrics.", invalid.listener);
    notebook.follow("nothing", missing.listener);
    notebook.follow("metrics.secret", refused.listener);
    await host.read({ kind: "reject", problem: Problems.ForbiddenProblem.make() });

    await invalid.reaches({ status: "error" });
    await missing.reaches({ status: "missing" });
    await refused.reaches({ status: "error" });
    expect(invalid.states).toEqual([{ status: "error", error: expect.any(StudioError) }]);
    expect(invalid.states[0]?.error?.code).toBe("projection-target-invalid");
    expect(refused.states.at(-1)?.error?.code).toBe("projection-target-not-allowed");
    notebook.close();
  });

  test("a listener that throws is reported and keeps following", async () => {
    const notebook = await withMetrics();
    const error = new Error("listener failed");
    const report = vi.fn<(error: unknown) => void>();
    vi.stubGlobal("reportError", report);
    try {
      const states: Array<string> = [];
      notebook.follow("metrics.total", ({ status }) => {
        states.push(status);
        throw error;
      });
      await host.read(json("42"));
      await vi.waitFor(() => expect(states).toEqual(["loading", "ready"]));
      expect(report.mock.calls).toEqual([[error], [error]]);
    } finally {
      notebook.close();
      vi.unstubAllGlobals();
    }
  });

  test("the returned function, an aborted signal, and close() each stop a follower", async () => {
    const notebook = await withMetrics();
    const controller = new AbortController();
    const { signal } = controller;
    const [stopped, aborted, open] = [listening(), listening(), listening()];
    const stop = notebook.follow("metrics.total", stopped.listener);
    notebook.follow("metrics.total", aborted.listener, { signal });
    notebook.follow("metrics.total", open.listener);
    await open.reaches({ status: "loading" });
    stop();
    controller.abort();
    await host.read(json("42"));
    await open.reaches({ status: "ready" });
    notebook.close();
    await host.send(...edited);
    notebook.follow("metrics.total", stopped.listener);
    notebook.follow("metrics.total", aborted.listener, { signal });
    await new Promise((resolve) => {
      setTimeout(resolve, 0);
    });

    const statuses = [stopped, aborted, open].map(({ states }) =>
      states.map(({ status }) => status),
    );
    expect(statuses).toEqual([["loading"], ["loading"], ["loading", "ready"]]);
  });

  test("a stopped follower gives up its hold on the connection", async () => {
    const notebook = await withMetrics();
    const { listener, reaches } = listening();
    notebook.follow("metrics.total", listener)();
    notebook.follow("metrics.total", listener);
    await reaches({ status: "loading" });

    notebook.close();
    lease.release();
    await Promise.resolve();
    const next = connection.hold();

    expect(next.runtime).not.toBe(lease.runtime);
    next.release();
  });
});
