import * as Entry from "@marimo-studio/protocol/Entry";
import { afterEach, expect, test, vi } from "vite-plus/test";

import * as Cells from "../src/cells/Host.ts";
import * as Outputs from "../src/outputs/Host.ts";
import * as Values from "../src/values/Host.ts";
import { notebook, reading, snapshot, variable } from "./fake-notebook.ts";

const BASE = "/course/compare/";
/** Every view reads widget state. */
const offered = [...reading, "studio.widget.read"];

const sse = (...events: ReadonlyArray<{ event: string; data: unknown; id?: string }>) =>
  new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        const frames = events.map(
          ({ event, data, id }) =>
            `event: ${event}\n${id === undefined ? "" : `id: ${id}\n`}data: ${JSON.stringify(data)}\n\n`,
        );
        controller.enqueue(new TextEncoder().encode(frames.join("")));
      },
    }),
    { headers: { "content-type": "text/event-stream" } },
  );

const requests: Array<string> = [];
const numbers = new Map([
  ["", 3],
  ["theory", 5],
  ["lab", 7],
]);
const fixture = (
  sources: Record<string, { values?: Record<string, string>; cells?: ReadonlyArray<string> }>,
) => {
  vi.resetModules();
  document.documentElement.setAttribute(Entry.ROOT, BASE);
  document.documentElement.setAttribute(Entry.SOURCES, JSON.stringify(sources));
  vi.stubGlobal("fetch", (input: RequestInfo | URL) => {
    const url = new URL(input instanceof Request ? input.url : input);
    requests.push(url.pathname);
    const path = url.pathname.match(
      /^\/course\/compare\/(?:sources\/(theory|lab)\/)?api\/marimo\/v1\/(.*)$/,
    );
    if (path === null) {
      return Promise.resolve(new Response(null, { status: 404 }));
    }
    const [, source = "", endpoint] = path;
    const value = numbers.get(source);
    const record = { ...notebook, name: source, operations: offered };
    if (endpoint === "events") {
      return Promise.resolve(
        sse(
          { event: "notebook", data: { notebook: record } },
          { event: "ready", id: "catalog-1", data: {} },
        ),
      );
    }
    if (endpoint === "notebooks/nb-1/events") {
      const events = snapshot({
        operations: offered,
        records: [variable("v1", "e1", `${source || "own"}_heads`)],
      });
      return Promise.resolve(
        sse(
          ...events.map((item) => {
            if (item.event === "notebook") {
              return { ...item, data: { notebook: record } };
            }
            if (item.event === "output") {
              return {
                ...item,
                data: {
                  output: {
                    id: "e1:output",
                    execution_id: "e1",
                    media: { mimetype: "text/plain", data: String(value) },
                  },
                },
              };
            }
            return item;
          }),
        ),
      );
    }
    const display = url.searchParams.get("accept") === "*/*";
    return Promise.resolve(
      Response.json({
        variable_id: "v1",
        revision: { execution_id: "e1", update: 0 },
        accepted: display ? "*/*" : "application/json",
        value: {
          kind: "media",
          media: { mimetype: display ? "text/plain" : "application/json", data: String(value) },
        },
      }),
    );
  });
};

afterEach(() => {
  document.body.replaceChildren();
  document.documentElement.removeAttribute(Entry.ROOT);
  document.documentElement.removeAttribute(Entry.SOURCES);
  vi.unstubAllGlobals();
  requests.length = 0;
});

/** The page's elements over the notebooks `fixture` declared. */
const mount = async (markup: string) => {
  const { resolve, readiness } = await import("../src/composition.ts");
  const { connect } = await import("../src/api.ts");
  const suffix = Math.random().toString(36).slice(2);
  const tags = { cell: `x-cell-${suffix}`, output: `x-output-${suffix}` };
  customElements.define(tags.cell, Cells.define({ resolve, readiness }));
  customElements.define(tags.output, Outputs.define({ resolve, readiness, renders: null }));
  const stop = Values.start(document.body, { resolve, readiness });
  document.body.innerHTML = markup
    .replaceAll("marimo-cell", tags.cell)
    .replaceAll("marimo-output", tags.output);
  const shown = () =>
    Array.from(document.body.children, (element) => element.textContent.replaceAll(/\s+/g, ""));
  return { connect, readiness, shown, stop, tags };
};

const OWN = `
  <marimo-cell name="summary"></marimo-cell>
  <marimo-output value="heads"></marimo-output>
  <strong mo-value="heads"></strong>`;
const LAB = `
  <marimo-cell name="lab:summary"></marimo-cell>
  <marimo-output value="lab:heads"></marimo-output>
  <strong mo-value="lab:heads"></strong>`;

test("a page gains a notebook and loses it without edits to its names", async () => {
  const own = { values: { heads: "own_heads" } };
  const lab = { values: { heads: "lab_heads" } };
  for (const [sources, markup, expected] of [
    [{ "": own }, OWN, ["3", "3", "3"]],
    [{ "": own, lab }, OWN + LAB, ["3", "3", "3", "7", "7", "7"]],
    [{ "": own }, OWN, ["3", "3", "3"]],
  ] as const) {
    fixture(sources);
    const page = await mount(markup);
    const notebook = await page.connect();
    try {
      await page.readiness.ready();
      expect(page.shown()).toEqual(expected);
      expect(page.readiness.diagnostics()).toEqual([]);
      expect(notebook.cell("summary")).toMatchObject({ name: "summary", status: "succeeded" });
      expect(await notebook.value("heads")).toMatchObject({ value: 3 });
      expect(notebook.snapshot().connection).toBe("live");
    } finally {
      notebook.close();
      page.stop();
    }
  }
});

test("each notebook shares one connection across its hosts and page code", async () => {
  fixture({
    theory: { values: { heads: "theory_heads" } },
    lab: { values: { heads: "lab_heads" } },
  });
  const theory = LAB.replaceAll("lab:", "theory:");
  const { connect, readiness, shown, stop, tags } = await mount(theory + LAB);
  const notebook = await connect();
  try {
    await readiness.ready();
    expect(shown()).toEqual(["5", "5", "5", "7", "7", "7"]);
    expect(await notebook.value("theory:heads")).toMatchObject({ value: 5 });
    expect(await notebook.value("lab:heads")).toMatchObject({ value: 7 });
    expect(requests.filter((path) => path.endsWith("/notebooks/nb-1/events")).sort()).toEqual([
      `${BASE}sources/lab/api/marimo/v1/notebooks/nb-1/events`,
      `${BASE}sources/theory/api/marimo/v1/notebooks/nb-1/events`,
    ]);
    expect(notebook.source("lab")).toMatchObject({ name: "lab", connection: "live" });
    expect(notebook.snapshot().cells.map(({ name }) => name)).toEqual([
      "theory:summary",
      "theory:chart",
      "lab:summary",
      "lab:chart",
    ]);
    const states: Array<unknown> = [];
    notebook.follow("lab:heads", ({ status, value }) => states.push([status, value]));
    notebook.follow("heads", ({ status, error }) => states.push([status, error?.code]));
    await vi.waitFor(() =>
      expect(states).toEqual(
        expect.arrayContaining([
          ["ready", 7],
          ["error", "source-required"],
        ]),
      ),
    );

    const [cell, output] = [tags.cell, tags.output].map((tag) => document.querySelector(tag));
    const value = document.querySelector("[mo-value]");
    cell?.setAttribute("name", "missing:summary");
    output?.setAttribute("value", "heads");
    value?.setAttribute("mo-value", "missing:heads");
    await vi.waitFor(() =>
      expect(readiness.diagnostics()).toMatchObject([
        { scope: "cell", code: "unknown-source", target: "missing:summary" },
        {
          scope: "output",
          code: "source-required",
          target: "heads",
          hint: "Write lab:heads or theory:heads.",
        },
        { scope: "value", code: "unknown-source", target: "missing:heads" },
      ]),
    );

    // The build trims a reference when it inspects the page.
    for (const element of document.querySelectorAll(`${tags.cell}, ${tags.output}, [mo-value]`)) {
      if (element.matches('[name^="lab"], [value^="lab"], [mo-value^="lab"]')) {
        element.remove();
      }
    }
    cell?.setAttribute("name", " lab:summary ");
    output?.setAttribute("value", "lab:heads");
    value?.setAttribute("mo-value", "\tlab:heads\n");
    await vi.waitFor(() => expect(shown()).toEqual(["7", "7", "7"]));
  } finally {
    notebook.close();
    stop();
  }
});

test("a page without a notebook of its own asks for a name", async () => {
  fixture({ theory: {}, lab: {} });
  const { connect } = await import("../src/api.ts");
  const reason = new Error("left the page");
  await expect(connect({ signal: AbortSignal.abort(reason) })).rejects.toBe(reason);
  expect(requests).toEqual([]);

  const notebook = await connect();
  try {
    await expect(notebook.value("heads")).rejects.toMatchObject({
      code: "source-required",
      hint: "Write lab:heads or theory:heads.",
    });
    await expect(notebook.run(["field:summary"])).rejects.toMatchObject({ code: "unknown-source" });
    expect(() => notebook.operations).toThrow(
      expect.objectContaining({
        hint: 'Use notebook.source("theory") or notebook.source("lab").',
      }),
    );
    for (const name of ["field", "Lab", ""]) {
      expect(() => notebook.source(name)).toThrow(
        expect.objectContaining({ code: "unknown-source" }),
      );
    }
  } finally {
    notebook.close();
  }
});

test("a page's only notebook is its own under either name", async () => {
  fixture({ lab: { values: { heads: "lab_heads" } } });
  const { connect, readiness, shown, stop } = await mount(
    '<marimo-output value="heads"></marimo-output><marimo-output value="lab:heads"></marimo-output>',
  );
  const notebook = await connect({});
  try {
    expect([notebook.name, notebook.cell("summary")?.name]).toEqual(["lab", "summary"]);
    expect(await notebook.value("lab:heads")).toEqual(await notebook.value("heads"));
    await vi.waitFor(() =>
      expect(readiness.diagnostics()).toMatchObject([{ code: "duplicate-output-element" }]),
    );
    expect(shown()[0]).toBe("7");
  } finally {
    notebook.close();
    stop();
  }
});

test("page code starts with its own notebook, and a slow one joins", async () => {
  fixture({ "": { values: { heads: "own_heads" } }, lab: { values: { heads: "lab_heads" } } });
  const answer = globalThis.fetch;
  const thaw = Promise.withResolvers<void>();
  vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
    if (new URL(input instanceof Request ? input.url : input).pathname.includes("/sources/lab/")) {
      await thaw.promise;
    }
    return answer(input);
  });
  const { connect, readiness, shown, stop } = await mount(OWN + LAB);
  const notebook = await connect();
  try {
    expect(await notebook.value("heads")).toMatchObject({ value: 3 });
    await vi.waitFor(() => expect(shown().slice(0, 3)).toEqual(["3", "3", "3"]));
    expect(readiness.state).toBe("loading");
    expect(notebook.source("lab")).toMatchObject({ connection: "connecting", operations: [] });
    expect(notebook.snapshot().connection).toBe("connecting");
    expect(notebook.cell("lab:summary")).toBeUndefined();

    const connections: Array<string> = [];
    notebook.subscribe(({ connection }) => connections.push(connection));
    const left = new AbortController();
    const abandoned = notebook.value("lab:heads", { signal: left.signal });
    left.abort(new Error("left the page"));
    await expect(abandoned).rejects.toThrow("left the page");
    const waiting = notebook.value("lab:heads");
    thaw.resolve();

    expect(await waiting).toMatchObject({ value: 7 });
    expect(connections.at(-1)).toBe("live");
    expect(notebook.cell("lab:summary")).toMatchObject({ status: "succeeded" });
    await readiness.ready();
    expect(shown().slice(3)).toEqual(["7", "7", "7"]);
  } finally {
    notebook.close();
    stop();
  }
});

test("page code reads the notebooks that answer when one does not", async () => {
  fixture({ "": {}, theory: {} });
  const answer = globalThis.fetch;
  vi.stubGlobal("fetch", (input: RequestInfo | URL) =>
    new URL(input instanceof Request ? input.url : input).pathname.includes("/sources/theory/")
      ? Promise.resolve(
          Response.json(
            { type: "urn:marimo:problem:not-found", title: "Not found", status: 404 },
            { status: 404, headers: { "content-type": "application/problem+json" } },
          ),
        )
      : answer(input),
  );
  const { connect } = await import("../src/api.ts");
  const notebook = await connect();
  try {
    expect(await notebook.value("own_heads")).toMatchObject({ value: 3 });
    await vi.waitFor(() => expect(notebook.source("theory").connection).toBe("failed"));
    expect(notebook.snapshot().connection).toBe("failed");
    await expect(notebook.value("theory:theory_heads")).rejects.toMatchObject({
      code: "not-found",
    });
  } finally {
    notebook.close();
  }
});

test("a page shows the cells each notebook's grant names", async () => {
  fixture({ "": { cells: ["summary"] }, lab: { cells: ["chart"] } });
  const { connect } = await import("../src/api.ts");
  const notebook = await connect();
  try {
    await vi.waitFor(() => expect(notebook.source("lab").connection).toBe("live"));
    const shown = notebook
      .snapshot()
      .cells.map(({ name, shown: isShown, output }) => [name, isShown, output?.data]);

    expect(shown).toEqual([
      ["summary", true, "3"],
      ["chart", false, undefined],
      ["lab:summary", false, undefined],
      ["lab:chart", true, undefined],
    ]);
  } finally {
    notebook.close();
  }
});
