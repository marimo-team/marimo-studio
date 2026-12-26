import * as Values from "@marimo-studio/protocol/experimental/Values";
import { afterEach, beforeEach, describe, expect, test, vi } from "vite-plus/test";

import type { Lease } from "../src/Connection.ts";

import * as Outputs from "../src/outputs/Host.ts";
import { Readiness } from "../src/Readiness.ts";
import { resolver } from "../src/Sources.ts";
import {
  completed,
  edited,
  fakeConnection,
  fakeHost,
  fakeSource,
  pageOf,
  reading,
  run,
  snapshot,
  variable,
} from "./fake-notebook.ts";
import { fakeRenders } from "./fake-renders.ts";

const connection = fakeConnection();
const readiness = new Readiness(document.documentElement);
const source = fakeSource(connection, new Map([["order-counts", "chart"]]));
const resolve = resolver(pageOf(source));
customElements.define(
  "marimo-output",
  Outputs.define({
    resolve,
    readiness,
    renders: fakeRenders().records,
  }),
);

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

const mount = (attributes: Record<string, string>) => {
  const element = document.createElement("marimo-output");
  for (const [name, value] of Object.entries(attributes)) {
    element.setAttribute(name, value);
  }
  document.body.append(element);
  return element;
};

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

const media = (mimetype: string, data: string, execution = "e1", variableId = "v1") => ({
  kind: "media" as const,
  variableId,
  revision: { execution_id: execution, update: 0 },
  media: { mimetype, data },
});

const PNG =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=";
const SVG = "<svg xmlns='http://www.w3.org/2000/svg'><rect width='4' height='4'/></svg>";

const opened = async () => {
  await host.connected();
  await host.send(...snapshot({ operations: reading, records: [variable("v1", "e1", "chart")] }));
};

const rerun = () =>
  host.send(
    run("c-2", { status: "queued" }),
    { event: "variable.removed", id: "c-3", data: { id: "v1" } },
    { ...variable("v2", "e2", "chart"), id: "c-4" },
    run("c-5", completed),
  );

describe("<marimo-output value>", () => {
  test("renders its value as marimo displays it and fires marimo-output-ready", async () => {
    const chart = mount({ value: "chart" });
    const ready = next(chart, "marimo-output-ready");
    await opened();

    const request = await host.read(media("text/html", "<b id='chart'>bars</b>"));

    expect(request).toEqual({
      name: "chart@display",
      accept: "*/*",
      revision: { execution_id: "e1", update: 0 },
    });
    expect((await ready).detail).toEqual({
      selector: "chart",
      cellId: "c1",
      mimetype: "text/html",
    });
    expect(chart.querySelector("[data-marimo-output-content] #chart")?.textContent).toBe("bars");
  });

  test("says when the execution that bound its value is outdated", async () => {
    const chart = mount({ value: "chart" });
    await opened();
    await host.read(media("text/plain", "bars"));
    await reaches(chart, "ready");
    expect(chart.getAttribute("data-freshness")).toBe("current");

    await host.send(...edited);
    await vi.waitFor(() => expect(chart.getAttribute("data-freshness")).toBe("outdated"));
    expect(chart.getAttribute("data-freshness-reason")).toBe("edited");
  });

  test("reads a value view.toml declares by its host name and follows its variable", async () => {
    const counts = mount({ value: "order-counts" });
    await opened();

    const request = await host.read(media("text/plain", "north: 2"));
    await reaches(counts, "ready");

    expect(request).toEqual({
      name: "order-counts@display",
      accept: "*/*",
      revision: { execution_id: "e1", update: 0 },
    });
    expect(counts.textContent).toContain("north: 2");
  });

  test("renders the first accepted image type and reads accept once", async () => {
    const figure = mount({ value: "chart", accept: "image/svg+xml, image/png" });
    await opened();

    const request = await host.read(media("image/svg+xml", SVG));
    await reaches(figure, "ready");
    expect(request).toEqual({
      name: "chart@image/svg+xml,image/png",
      accept: "image/svg+xml,image/png",
      revision: { execution_id: "e1", update: 0 },
    });
    expect(figure.querySelector("img")?.getAttribute("src")).toMatch(/^data:image\/svg\+xml/);

    figure.setAttribute("accept", "image/gif");
    await rerun();
    expect((await host.read(media("image/svg+xml", SVG, "e2", "v2"))).accept).toBe(
      "image/svg+xml,image/png",
    );
  });

  test("shows an accepted image at the display size the host gives", async () => {
    const figure = mount({ value: "chart", accept: "image/png" });
    await opened();

    await host.read({ ...media("image/png", PNG), metadata: { width: 272, height: 198 } });
    await reaches(figure, "ready");

    const size = () => {
      const image = figure.querySelector("img");
      return [image?.getAttribute("width"), image?.getAttribute("height")];
    };
    expect(size()).toEqual(["272", "198"]);
    await rerun();
    await host.read({
      ...media("image/png", PNG, "e2", "v2"),
      metadata: { width: 136, height: 99 },
    });
    await reaches(figure, "ready");
    expect(size()).toEqual(["136", "99"]);
  });

  test("fires marimo-output-updated when a rerun renders anew", async () => {
    const chart = mount({ value: "chart" });
    await opened();
    await host.read(media("text/html", "<b>3</b>"));
    await reaches(chart, "ready");
    const updated = next(chart, "marimo-output-updated");

    await rerun();
    await host.read(media("text/html", "<b>4</b>", "e2", "v2"));

    expect((await updated).detail).toMatchObject({ selector: "chart", mimetype: "text/html" });
    expect(chart.textContent).toBe("4");
  });

  test("a value without an accepted type is output-media-unavailable", async () => {
    const figure = mount({ value: "chart", accept: "image/png" });
    const failed = next(figure, "marimo-output-error");
    await opened();

    const detail = "builtins:dict has no representation as image/png.";
    await host.read({
      kind: "reject",
      problem: Values.NotAcceptableProblem.make({
        detail,
        path: "",
        value_type: "builtins:dict",
        accept: ["image/png"],
        available: ["application/json"],
      }),
    });

    expect((await failed).detail).toMatchObject({
      selector: "chart",
      cellId: "c1",
      code: "output-media-unavailable",
      message: detail,
    });
    expect(figure.querySelector("[data-marimo-output-error]")?.textContent).toBe(detail);
  });

  test("a value past the read limit is output-too-large", async () => {
    const figure = mount({ value: "chart", accept: "image/png" });
    const failed = next(figure, "marimo-output-error");
    await opened();

    await host.read({
      kind: "reject",
      problem: Values.TooLargeProblem.make({ detail: "The value has 300000000 bytes." }),
    });

    expect((await failed).detail).toMatchObject({
      code: "output-too-large",
      message: "The value has 300000000 bytes.",
    });
  });

  test("a second host for the same target shows the duplicate error", async () => {
    mount({ value: "chart" });
    const second = mount({ value: "chart" });
    const failed = next(second, "marimo-output-error");
    await opened();

    expect((await failed).detail).toMatchObject({ code: "duplicate-output-element" });
    expect(second.getAttribute("data-marimo-diagnostic-code")).toBe("duplicate-output-element");
  });

  test("a second host that lists other media types shows the accept conflict", async () => {
    mount({ value: "chart", accept: "image/svg+xml" });
    const second = mount({ value: "chart", accept: "image/png" });
    const failed = next(second, "marimo-output-error");
    await opened();

    expect((await failed).detail).toMatchObject({ code: "output-accept-conflict" });
  });

  test("an accept list outside the page's image types is invalid", async () => {
    const element = mount({ value: "chart", accept: "application/pdf" });

    await reaches(element, "error");
    expect(element.getAttribute("data-marimo-diagnostic-code")).toBe("projection-accept-invalid");
  });

  test("a host with both render and value is invalid", async () => {
    const element = mount({ render: "main.typ", value: "chart" });

    await reaches(element, "error");
    expect(element.getAttribute("data-marimo-diagnostic-code")).toBe("render-element-invalid");
  });
});

/** The notebook source a host names for Lens. */
const lens = (element: Element) => ({
  cellId: element.getAttribute("data-marimo-lens-cell-id"),
  selector: element.getAttribute("data-marimo-lens-selector"),
});

describe("<marimo-output value> Lens provenance", () => {
  test("names the cell that bound the value and the host's selector", async () => {
    const chart = mount({ value: "chart" });
    await opened();
    await host.read(media("text/html", "<b>bars</b>"));
    await reaches(chart, "ready");

    expect(lens(chart)).toEqual({ cellId: "c1", selector: "chart" });
  });

  test("a second host for the same target names nothing", async () => {
    const first = mount({ value: "chart" });
    const second = mount({ value: "chart" });
    await opened();
    await host.read(media("text/html", "<b>bars</b>"));
    await reaches(first, "ready");
    await reaches(second, "error");

    expect(lens(second)).toEqual({ cellId: null, selector: null });
  });
});
