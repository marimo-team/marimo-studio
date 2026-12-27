import { afterEach, beforeEach, describe, expect, test, vi } from "vite-plus/test";

import type { Lease } from "../src/Connection.ts";

import * as Host from "../src/cells/Host.ts";
import { Readiness } from "../src/Readiness.ts";
import { resolver } from "../src/Sources.ts";
import {
  cell as cellEvent,
  completed,
  edited,
  execution,
  failed,
  fakeConnection,
  fakeHost,
  fakeSource,
  pageOf,
  output,
  run,
  snapshot,
} from "./fake-notebook.ts";

const connection = fakeConnection();
const readiness = new Readiness(document.documentElement);
const source = fakeSource(connection);
const resolve = resolver(pageOf(source));
customElements.define("marimo-cell", Host.define({ resolve, readiness }));

let lease: Lease;
let host: ReturnType<typeof fakeHost>;

beforeEach(() => {
  lease = connection.hold();
  host = fakeHost(lease);
});

afterEach(() => {
  document.body.replaceChildren();
  lease.release();
});

const mount = (name: string) => {
  const element = document.createElement("marimo-cell");
  element.setAttribute("name", name);
  document.body.append(element);
  return element;
};

/** Resolve once `element` reports `state`. */
const reaches = (element: Element, state: string) =>
  new Promise<void>((resolve) => {
    const check = () => {
      if (element.getAttribute("data-state") === state) {
        observer.disconnect();
        resolve();
      }
    };
    const observer = new MutationObserver(check);
    observer.observe(element, { attributes: true, attributeFilter: ["data-state"] });
    check();
  });

const next = (element: Element, type: string) =>
  new Promise<CustomEvent>((resolve) => {
    element.addEventListener(
      type,
      (event) => {
        if (event instanceof CustomEvent) {
          resolve(event);
        }
      },
      { once: true },
    );
  });

/** What `element` says about its result: whether it is outdated, and why. */
const freshness = (element: Element) => [
  element.getAttribute("data-freshness"),
  element.getAttribute("data-freshness-reason"),
];

/** Whether `part` leaves `element` at any moment until `stop` is called. */
const watchDetach = (element: Element, part: Node | null) => {
  let detached = false;
  const observer = new MutationObserver((records) => {
    if (records.some((record) => [...record.removedNodes].some((node) => node === part))) {
      detached = true;
    }
  });
  observer.observe(element, { childList: true });
  return () => {
    observer.disconnect();
    return detached;
  };
};

const opened = async () => {
  await host.connected();
  await host.send(...snapshot());
};

describe("<marimo-cell>", () => {
  test("is connecting and busy until the notebook arrives", async () => {
    const summary = mount("summary");

    expect(summary.getAttribute("data-state")).toBe("connecting");
    expect(summary.getAttribute("aria-busy")).toBe("true");
    await opened();
    await reaches(summary, "ready");
  });

  test("shows its cell's output and fires marimo-cell-ready", async () => {
    const summary = mount("summary");
    const ready = next(summary, "marimo-cell-ready");
    await opened();

    expect((await ready).detail).toEqual({
      name: "summary",
      cellId: "c1",
      runtimeId: "rt-1",
      outputMime: "text/html",
    });
    expect(summary.getAttribute("data-state")).toBe("ready");
    expect(summary.hasAttribute("aria-busy")).toBe(false);
    expect(summary.querySelector("[data-marimo-cell-output] #summary")?.textContent).toBe("20");
  });

  test("say why their result is outdated, without firing an update", async () => {
    const summary = mount("summary");
    await opened();
    await reaches(summary, "ready");
    expect(freshness(summary)).toEqual(["current", null]);
    let updates = 0;
    summary.addEventListener("marimo-cell-updated", () => (updates += 1));

    await host.send(...edited);
    await vi.waitFor(() => expect(freshness(summary)).toEqual(["outdated", "edited"]));

    expect(summary.getAttribute("data-state")).toBe("ready");
    expect(updates).toBe(0);
    summary.setAttribute("name", "chart");
    expect(freshness(summary)).toEqual([null, null]);
  });

  test("keeps the previous output while a rerun is pending, then fires marimo-cell-updated", async () => {
    const summary = mount("summary");
    await opened();
    await reaches(summary, "ready");
    const updated = next(summary, "marimo-cell-updated");

    await host.send(
      run("c-2", { status: "queued" }),
      { event: "execution.removed", id: "c-2b", data: { id: "e1" } },
      {
        ...execution("e22", "c1", { status: "running", started_at: "2026-11-23T12:01:00Z" }),
        id: "c-3",
      },
    );
    await reaches(summary, "updating");
    expect(summary.querySelector("#summary")?.textContent).toBe("20");
    expect(freshness(summary)).toEqual(["outdated", "replaced"]);

    await host.send(
      { ...output("e22", "<p id='summary'>110</p>"), id: "c-4" },
      { ...execution("e22", "c1"), id: "c-5" },
      run("c-6", {
        status: "completed",
        started_at: "2026-11-23T12:01:00Z",
        completed_at: "2026-11-23T12:01:01Z",
        outcome: { kind: "succeeded" },
      }),
    );
    await updated;
    expect(summary.getAttribute("data-state")).toBe("ready");
    expect(summary.querySelector("#summary")?.textContent).toBe("110");
  });

  test("empties once a running rerun clears its output, and not before", async () => {
    const summary = mount("summary");
    await opened();
    await reaches(summary, "ready");
    const running = execution("e22", "c1", {
      status: "running",
      started_at: "2026-11-23T12:01:00Z",
    });

    await host.send(run("c-2", { status: "queued" }), { ...running, id: "c-3" });
    await reaches(summary, "updating");
    expect(summary.querySelector("#summary")?.textContent).toBe("20");
    expect(freshness(summary)).toEqual(["outdated", "replaced"]);

    await host.send({
      event: "output",
      id: "c-4",
      data: { output: { id: "e22:output", execution_id: "e22", media: null } },
    });
    await vi.waitFor(() => expect(summary.querySelector("#summary")).toBeNull());

    await host.send(
      { ...execution("e22", "c1"), id: "c-5" },
      { event: "execution.removed", id: "c-6", data: { id: "e1" } },
      run("c-7", completed),
    );
    await reaches(summary, "ready");
    expect(summary.childElementCount).toBe(0);
    expect(freshness(summary)).toEqual(["current", null]);
  });

  test("a rerun that shows nothing empties the element when it completes", async () => {
    const summary = mount("summary");
    await opened();
    await reaches(summary, "ready");

    // The run goes on with other cells after this one.
    await host.send(
      run("c-2", { status: "running", started_at: "2026-11-23T12:01:00Z" }),
      { ...execution("e22", "c1", { status: "queued" }), id: "c-3" },
      { ...execution("e22", "c1"), id: "c-4" },
      { event: "execution.removed", id: "c-5", data: { id: "e1" } },
    );

    await vi.waitFor(() => expect(summary.childElementCount).toBe(0));
    expect(summary.getAttribute("data-state")).toBe("ready");
  });

  test("keeps the previous output beside what a rerun prints", async () => {
    const summary = mount("summary");
    await opened();
    await reaches(summary, "ready");
    const shown = summary.querySelector("[data-marimo-cell-output]");
    const detached = watchDetach(summary, shown);

    await host.send(
      run("c-2", { status: "running", started_at: "2026-11-23T12:01:00Z" }),
      {
        ...execution("e22", "c1", { status: "running", started_at: "2026-11-23T12:01:00Z" }),
        id: "c-3",
      },
      {
        event: "console",
        id: "c-4",
        data: {
          console: {
            id: "e22-0",
            execution_id: "e22",
            seq: 0,
            content: { kind: "text", stream: "stdout", text: "step 1" },
          },
        },
      },
    );

    await vi.waitFor(() =>
      expect(summary.querySelector("[data-marimo-cell-console]")?.textContent).toBe("step 1"),
    );
    expect(detached()).toBe(false);
    expect(summary.querySelector("#summary")?.textContent).toBe("20");
    expect(summary.getAttribute("data-state")).toBe("updating");
  });

  test.each(["before", "after"])(
    "a page opened during a rerun shows the previous output, listed %s the next execution",
    async (place) => {
      const summary = mount("summary");
      const running = execution("e22", "c1", {
        status: "running",
        started_at: "2026-11-23T12:01:00Z",
      });
      const records = [...snapshot()];
      records.splice(
        place === "after" ? records.findIndex(({ event }) => event === "execution") : -1,
        0,
        running,
      );
      await host.connected();
      await host.send(...records);

      await reaches(summary, "updating");
      expect(summary.querySelector("#summary")?.textContent).toBe("20");
      expect(freshness(summary)).toEqual(["outdated", "replaced"]);
    },
  );

  test("keeps the previous output while a rerun removes the old output before its execution", async () => {
    const summary = mount("summary");
    await opened();
    await reaches(summary, "ready");
    const shown = summary.querySelector("[data-marimo-cell-output]");
    const detached = watchDetach(summary, shown);
    const updated = next(summary, "marimo-cell-updated");

    let updates = 0;
    summary.addEventListener("marimo-cell-updated", () => (updates += 1));
    await host.send(run("c-2", { status: "queued" }));
    await host.send({ event: "output.removed", id: "c-3", data: { id: "e1:output" } });
    await reaches(summary, "updating");
    await host.send({ event: "execution.removed", id: "c-4", data: { id: "e1" } });
    expect(updates).toBe(0);

    await host.send(
      {
        ...execution("e22", "c1", { status: "running", started_at: "2026-11-23T12:01:00Z" }),
        id: "c-5",
      },
      { ...output("e22", "<p id='summary'>110</p>"), id: "c-6" },
      { ...execution("e22", "c1"), id: "c-7" },
    );
    await updated;
    expect(detached()).toBe(false);
    expect(summary.querySelector("#summary")?.textContent).toBe("110");
  });

  test("shows the error of a cell that raised", async () => {
    const summary = mount("summary");
    const failed = next(summary, "marimo-cell-error");
    await host.connected();
    await host.send(
      ...snapshot().filter((event) => event.event !== "execution" && event.event !== "output"),
    );
    await reaches(summary, "missing");
    await host.send({
      ...execution("e3", "c1", {
        status: "completed",
        started_at: null,
        completed_at: "2026-11-23T12:02:00Z",
        outcome: {
          kind: "failed",
          error: {
            kind: "exception",
            message: "division by zero",
            source: "marimo",
            severity: "error",
            range: null,
            name: "ZeroDivisionError",
            traceback: { mimetype: "text/plain", data: "Traceback (most recent call last): ..." },
            related: [],
          },
        },
        depends_on: {},
      }),
      id: "c-2",
    });

    expect((await failed).detail).toMatchObject({
      name: "summary",
      code: "execution-failed",
      message: "ZeroDivisionError: division by zero",
    });
    expect(summary.getAttribute("data-state")).toBe("error");
    expect(summary.querySelector("[data-marimo-cell-error]")?.textContent).toContain(
      "ZeroDivisionError: division by zero",
    );
  });

  // `c1` raised, and marimo skipped `c2`, which depends on it.
  test.each([
    { cell: "summary", note: "An ancestor raised an exception (ValueError): summary" },
    { cell: "_", note: "An ancestor raised an exception (ValueError)" },
  ])("a skipped cell shows marimo's reason: $note", async ({ cell, note }) => {
    const chart = mount("chart");
    const named = [cellEvent("c1", cell), cellEvent("c2", "chart")];
    await host.connected();
    await host.send(
      ...snapshot().flatMap((event) => {
        if (event.event === "execution" || event.event === "output") {
          return [];
        }
        return [event.event === "cell" ? named.shift()! : event];
      }),
      {
        ...execution("e4", "c2", {
          status: "completed",
          started_at: null,
          completed_at: "2026-11-23T12:02:01Z",
          outcome: {
            kind: "skipped",
            reason: "upstream-failed",
            message: "An ancestor raised an exception (ValueError)",
            related: [
              { cell_id: "c1", range: null, message: "Raised an exception" },
              { cell_id: "c2", range: null, message: "Did not run" },
            ],
          },
          depends_on: {},
        }),
        id: "c-2",
      },
    );

    await reaches(chart, "error");
    expect(chart.querySelector("[data-marimo-cell-error]")?.textContent).toBe(note);
  });

  test("each placement follows the same cell until it leaves the page", async () => {
    const first = mount("summary");
    const second = mount("summary");
    await opened();
    await Promise.all([reaches(first, "ready"), reaches(second, "ready")]);
    expect(first.textContent).toBe("20");
    expect(second.textContent).toBe("20");
    first.remove();
    expect(second.querySelector("#summary")?.textContent).toBe("20");
  });

  test("a missing cell says whether the notebook has run", async () => {
    const chart = mount("chart");
    const unknown = mount("nope");
    await host.connected();
    await host.send(
      ...snapshot().filter((event) => event.event !== "execution" && event.event !== "output"),
    );
    await Promise.all([reaches(chart, "missing"), reaches(unknown, "missing")]);
    expect(chart.hasAttribute("data-marimo-studio-unrun")).toBe(true);
    expect(unknown.hasAttribute("data-marimo-studio-unrun")).toBe(true);

    await host.send({ ...execution("e1", "c1"), id: "c-2" });
    await vi.waitFor(() => {
      expect(chart.hasAttribute("data-marimo-studio-unrun")).toBe(false);
      expect(unknown.hasAttribute("data-marimo-studio-unrun")).toBe(false);
    });
    expect(chart.getAttribute("data-state")).toBe("missing");
  });

  test("a host for a name the notebook does not have is missing", async () => {
    const unknown = mount("nope");
    await opened();

    await reaches(unknown, "missing");
    expect(unknown.hasAttribute("aria-busy")).toBe(false);
  });

  test("changing name shows the new target in the same element", async () => {
    const element = mount("chart");
    await opened();
    await reaches(element, "missing");
    const ready = next(element, "marimo-cell-ready");

    element.setAttribute("name", "summary");

    expect((await ready).detail).toMatchObject({ name: "summary", cellId: "c1" });
    expect(element.querySelector("#summary")?.textContent).toBe("20");
  });

  test("shows its output again when the same element returns to the document", async () => {
    const summary = mount("summary");
    await opened();
    await reaches(summary, "ready");

    summary.remove();
    document.body.append(summary);

    await reaches(summary, "ready");
    await new Promise<void>((resolve) => {
      const check = () => {
        if (summary.querySelector("#summary") !== null) {
          observer.disconnect();
          resolve();
        }
      };
      const observer = new MutationObserver(check);
      observer.observe(summary, { childList: true, subtree: true });
      check();
    });
    expect(summary.querySelector("[data-marimo-cell-output] #summary")?.textContent).toBe("20");
  });

  test("the page is ready once every host settled", async () => {
    mount("summary");
    mount("nope");
    await opened();

    await readiness.ready();
    expect(document.documentElement.getAttribute("data-marimo-studio-state")).toBe("ready");
  });
});

/** The notebook source a host names for Lens, and the cell whose output Lens captures there. */
const lens = (element: Element) => ({
  cellId: element.getAttribute("data-marimo-lens-cell-id"),
  selector: element.getAttribute("data-marimo-lens-selector"),
  output: element.getAttribute("data-marimo-lens-output-cell-id"),
});

describe("<marimo-cell> Lens provenance", () => {
  test("names its cell, and marks the cell's output, once it shows the cell's result", async () => {
    const summary = mount("summary");
    expect(lens(summary)).toEqual({ cellId: null, selector: null, output: null });

    await opened();
    await reaches(summary, "ready");

    expect(lens(summary)).toEqual({ cellId: "c1", selector: null, output: "c1" });
  });

  test("keeps naming its cell while a rerun replaces the result", async () => {
    const summary = mount("summary");
    await opened();
    await reaches(summary, "ready");

    await host.send(
      run("c-2", { status: "queued" }),
      { event: "execution.removed", id: "c-2b", data: { id: "e1" } },
      {
        ...execution("e22", "c1", { status: "running", started_at: "2026-11-23T12:01:00Z" }),
        id: "c-3",
      },
    );
    await reaches(summary, "updating");

    expect(lens(summary)).toEqual({ cellId: "c1", selector: null, output: "c1" });
  });

  test("names no cell once its new name shows nothing, and keeps the author's Lens label", async () => {
    const summary = mount("summary");
    summary.setAttribute("data-marimo-lens-label", "Summary");
    await opened();
    await reaches(summary, "ready");

    summary.setAttribute("name", "nope");
    await reaches(summary, "missing");

    expect(lens(summary)).toEqual({ cellId: null, selector: null, output: null });
    expect(summary.getAttribute("data-marimo-lens-label")).toBe("Summary");
  });

  test("labels its Lens target with the cell's name, and drops the label once it shows nothing", async () => {
    const summary = mount("summary");
    await opened();
    await reaches(summary, "ready");
    expect(summary.getAttribute("data-marimo-lens-label")).toBe("summary");

    summary.setAttribute("name", "nope");
    await reaches(summary, "missing");
    expect(summary.hasAttribute("data-marimo-lens-label")).toBe(false);
  });

  test("keeps a Lens label the author sets after Studio labeled the target", async () => {
    const summary = mount("summary");
    await opened();
    await reaches(summary, "ready");

    summary.setAttribute("data-marimo-lens-label", "Revenue summary");
    summary.setAttribute("name", "nope");
    await reaches(summary, "missing");

    expect(summary.getAttribute("data-marimo-lens-label")).toBe("Revenue summary");
  });

  test("each copy identifies its original notebook cell", async () => {
    const first = mount("summary");
    const second = mount("summary");
    await opened();
    await reaches(first, "ready");
    await reaches(second, "ready");

    expect(lens(second)).toEqual({ cellId: "c1", selector: null, output: "c1" });
  });
});

test("a page without code shows a failing cell's message and no traceback", async () => {
  const narrow = fakeConnection(undefined, null, { cells: new Set(["summary"]), code: false });
  customElements.define(
    "narrowed-cell",
    Host.define({ resolve: resolver(pageOf(fakeSource(narrow))), readiness }),
  );
  const held = narrow.hold();
  const sending = fakeHost(held);
  const insert = (name: string) => {
    const element = document.createElement("narrowed-cell");
    element.setAttribute("name", name);
    const reported = new Promise<Event>((resolve) => {
      element.addEventListener("marimo-cell-error", resolve, { once: true });
    });
    document.body.append(element);
    return { element, reported };
  };
  const summary = insert("summary");
  const chart = insert("chart");
  await sending.connected();
  await sending.send(
    ...snapshot({
      records: [
        execution("e1", "c1", failed("bad total")),
        {
          event: "output",
          data: { output: { id: "e1:output", execution_id: "e1", media: null } },
        },
        {
          event: "console",
          data: {
            console: {
              id: "e1:0",
              execution_id: "e1",
              seq: 0,
              content: {
                kind: "media",
                media: { mimetype: "application/vnd.marimo+traceback", data: "line 3" },
              },
            },
          },
        },
        execution("chart", "c2"),
      ],
    }),
  );

  expect(await summary.reported).toMatchObject({ detail: { code: "execution-failed" } });
  expect(summary.element.textContent).toBe("ValueError: bad total");
  expect(await chart.reported).toMatchObject({
    detail: { name: "chart", code: "projection-target-not-allowed" },
  });
  held.release();
});
