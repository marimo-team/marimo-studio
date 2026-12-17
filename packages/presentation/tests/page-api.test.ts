import * as Problems from "@marimo-team/host-protocol/Problems";
import { afterEach, beforeEach, describe, expect, test, vi } from "vite-plus/test";

import type { NotebookSnapshot, RequestOptions } from "../src/api.ts";
import type { Lease } from "../src/Connection.ts";

import { StudioError } from "../src/api.ts";
import { open } from "../src/page.ts";
import { arrowBytes } from "./arrow-fixture.ts";
import {
  fakeConnection,
  fakeHost,
  execution,
  notebook as record,
  output,
  reading,
  snapshot,
  variable,
} from "./fake-notebook.ts";

const connection = fakeConnection();
const connect = (options: RequestOptions = {}) =>
  open(
    connection,
    new Map(),
    options,
    (problem) => new StudioError(problem.code, problem.message, problem.hint),
  );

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
