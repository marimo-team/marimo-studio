import * as Entry from "@marimo-studio/protocol/Entry";
import { afterEach, expect, test, vi } from "vite-plus/test";

import * as Cells from "../src/cells/Host.ts";
import * as Outputs from "../src/outputs/Host.ts";
import * as Values from "../src/values/Host.ts";
import { notebook, reading, snapshot, variable } from "./fake-notebook.ts";

const BASE = "/course/compare/";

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
const fixture = (sources: Record<string, { values?: Record<string, string> }>) => {
  vi.resetModules();
  document.documentElement.setAttribute(Entry.ROOT, BASE);
  document.documentElement.setAttribute(Entry.SOURCES, JSON.stringify(sources));
  vi.stubGlobal("fetch", (input: RequestInfo | URL) => {
    const url = new URL(input instanceof Request ? input.url : input);
    requests.push(url.pathname);
    const path = url.pathname.match(
      /^\/course\/compare\/sources\/(theory|lab)\/api\/marimo\/v1\/(.*)$/,
    );
    if (path === null) {
      return Promise.resolve(new Response(null, { status: 404 }));
    }
    const [, source, endpoint] = path;
    const value = source === "theory" ? 5 : 7;
    const record = { ...notebook, name: source, operations: reading };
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
        operations: reading,
        records: [variable("v1", "e1", `${source}_heads`)],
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

test("each source shares one connection across its hosts and API and owns its result names", async () => {
  fixture({
    theory: { values: { heads: "theory_heads" } },
    lab: { values: { heads: "lab_heads" } },
  });
  const { selectSource, readiness } = await import("../src/composition.ts");
  const { connect } = await import("../src/api.ts");
  customElements.define("marimo-cell", Cells.define({ selectSource, readiness }));
  customElements.define(
    "marimo-output",
    Outputs.define({ selectSource, readiness, renders: null }),
  );
  const stop = Values.start(document.body, { selectSource, readiness });
  document.body.innerHTML = `
    <section id="theory">
      <marimo-cell source="theory" name="summary"></marimo-cell>
      <marimo-output source="theory" value="heads"></marimo-output>
      <strong mo-source="theory" mo-value="heads"></strong>
    </section>
    <section id="lab">
      <marimo-cell source="lab" name="summary"></marimo-cell>
      <marimo-output source="lab" value="heads"></marimo-output>
      <strong mo-source="lab" mo-value="heads"></strong>
    </section>`;
  try {
    const [theory, lab] = await Promise.all([connect("theory"), connect("lab")]);
    try {
      await readiness.ready();
      expect([theory.name, lab.name]).toEqual(["theory", "lab"]);
      expect(document.querySelector("#theory")?.textContent?.replaceAll(/\s+/g, "")).toBe("555");
      expect(document.querySelector("#lab")?.textContent?.replaceAll(/\s+/g, "")).toBe("777");
      expect(await theory.value("heads")).toMatchObject({ value: 5 });
      expect(await lab.value("heads")).toMatchObject({ value: 7 });
      expect(requests.filter((path) => path.endsWith("/notebooks/nb-1/events")).sort()).toEqual([
        `${BASE}sources/lab/api/marimo/v1/notebooks/nb-1/events`,
        `${BASE}sources/theory/api/marimo/v1/notebooks/nb-1/events`,
      ]);

      document.querySelector("#lab")?.remove();
      const cell = document.querySelector("marimo-cell")!;
      const output = document.querySelector("marimo-output")!;
      const value = document.querySelector("[mo-value]")!;
      cell.setAttribute("source", "missing");
      output.removeAttribute("source");
      value.setAttribute("mo-source", "missing");
      await vi.waitFor(() =>
        expect(readiness.diagnostics().filter(({ scope }) => scope !== "runtime")).toMatchObject([
          { scope: "cell", code: "unknown-source", source: "missing" },
          { scope: "output", code: "source-required" },
          { scope: "value", code: "unknown-source", source: "missing" },
        ]),
      );

      // The build trims source names when it inspects the page.
      cell.setAttribute("source", " lab ");
      output.setAttribute("source", "lab");
      value.setAttribute("mo-source", "\tlab\n");
      await vi.waitFor(() =>
        expect([cell.textContent, output.textContent, value.textContent]).toEqual(["7", "7", "7"]),
      );
    } finally {
      theory.close();
      lab.close();
    }
  } finally {
    stop();
  }
});

test("connect rejects ambiguous and unknown sources and honors both overloads' signals", async () => {
  fixture({ theory: {}, lab: {} });
  const { connect } = await import("../src/api.ts");
  await expect(connect()).rejects.toMatchObject({ code: "source-required" });
  await expect(connect("missing")).rejects.toMatchObject({ code: "unknown-source" });
  const reason = new Error("left the page");
  const options = { signal: AbortSignal.abort(reason) };
  await expect(connect(options)).rejects.toBe(reason);
  await expect(connect("lab", options)).rejects.toBe(reason);
  expect(requests).toEqual([]);
});

test("plain connect selects the sole named source", async () => {
  fixture({ lab: {} });
  const { connect } = await import("../src/api.ts");
  const selected = await connect({});
  try {
    expect(selected.name).toBe("lab");
  } finally {
    selected.close();
  }
});
