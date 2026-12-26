import type * as Render from "@marimo-studio/protocol/Render";

import { afterEach, describe, expect, test, vi } from "vite-plus/test";

import type { RenderRecord } from "../src/api.ts";

import { Claims } from "../src/cells/Claims.ts";
import * as Outputs from "../src/outputs/Host.ts";
import { Readiness } from "../src/Readiness.ts";
import { fakeConnection } from "./fake-notebook.ts";
import { fakeRenders } from "./fake-renders.ts";

const renders = fakeRenders();
customElements.define(
  "marimo-output",
  Outputs.define({
    connection: fakeConnection(),
    claims: new Claims(),
    readiness: new Readiness(document.documentElement),
    renders: renders.records,
    declared: new Map(),
  }),
);

// A page that runs its notebook in the browser has no render records.
customElements.define(
  "marimo-output-in-page",
  Outputs.define({
    connection: fakeConnection(),
    claims: new Claims(),
    readiness: new Readiness(document.documentElement),
    renders: null,
    declared: new Map(),
  }),
);

afterEach(() => {
  document.body.replaceChildren();
});

type Host = HTMLElement & { readonly marimoRender: RenderRecord | undefined };

const mount = (markup = "") => {
  document.body.innerHTML = `<marimo-output render="main.typ">${markup}</marimo-output>`;
  return document.querySelector<Host>("marimo-output")!;
};

const bundle = (id: string, warnings: Render.RenderBundle["warnings"] = []) => ({
  // SAFETY: 64 repetitions of one hex digit are a SHA-256 digest's shape.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  id: id.repeat(64) as Render.RenderBundle["id"],
  main: "report.zip",
  preview: null,
  files: [
    {
      path: "report.zip",
      media_type: "application/zip",
      size: 3,
      url: `_studio/renders/${id.repeat(64)}/report.zip`,
    },
  ],
  regions: [],
  warnings,
  absent: ["peak"],
  reads: [{ kind: "value" as const, target: "peak", cell_id: null, cell_name: null }],
});

const render = (
  state: Render.Render["state"],
  files: Render.RenderBundle | null,
): Render.Render => ({ source: "main.typ", state, bundle: files });

const failure = {
  code: "typst-compile-error",
  severity: "error" as const,
  message: "unknown variable: rooms",
  hint: "Fix main.typ.",
  source: { path: "main.typ", line: 4, column: 18 },
};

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

const shadow = (element: Element, selector: string) =>
  element.shadowRoot?.querySelector<HTMLElement>(selector) ?? null;

describe("<marimo-output render>", () => {
  test("waits for the view's render records", () => {
    const element = mount();

    expect(element.getAttribute("data-state")).toBe("connecting");
  });

  test("a render the view does not declare is render-unknown", async () => {
    const element = mount();

    renders.publish({ ...render({ status: "rendering" }, null), source: "other.typ" });
    await reaches(element, "error");

    expect(element.getAttribute("data-marimo-diagnostic-code")).toBe("render-unknown");
    expect(shadow(element, ".problems")?.textContent).toContain("other.typ");
  });

  test("the first files fire marimo-output-ready and fill marimoRender", async () => {
    const element = mount();
    const ready = next(element, "marimo-output-ready");

    renders.publish(render({ status: "ready" }, bundle("a")));
    const { detail } = await ready;

    expect(element.getAttribute("data-state")).toBe("ready");
    expect(element.marimoRender).toEqual(detail);
    expect(detail).toMatchObject({
      render: "main.typ",
      bundle: "a".repeat(64),
      main: "report.zip",
      absent: ["peak"],
      files: [
        {
          path: "report.zip",
          mediaType: "application/zip",
          size: 3,
          url: `http://view.test/report/_studio/renders/${"a".repeat(64)}/report.zip`,
        },
      ],
    });
    expect(shadow(element, "[part=download]")?.getAttribute("href")).toBe(detail.files[0].url);
    expect(shadow(element, "[role=status]")?.textContent).toBe("Showing the default for peak.");
  });

  test("a new render keeps the files on screen, then fires marimo-output-updated", async () => {
    const element = mount();
    const ready = next(element, "marimo-output-ready");
    renders.publish(render({ status: "ready" }, bundle("a")));
    await ready;

    renders.publish(render({ status: "rendering" }, bundle("a")));
    expect(element.getAttribute("data-state")).toBe("updating");
    expect(element.marimoRender?.bundle).toBe("a".repeat(64));

    const updated = next(element, "marimo-output-updated");
    renders.publish(render({ status: "ready" }, bundle("b")));

    expect((await updated).detail.bundle).toBe("b".repeat(64));
    expect(element.getAttribute("data-state")).toBe("ready");
  });

  test("a render that returns to the files on screen keeps them on screen", async () => {
    const element = mount();
    const ready = next(element, "marimo-output-ready");
    renders.publish(render({ status: "ready" }, bundle("a")));
    await ready;
    const updated: Array<string> = [];
    element.addEventListener("marimo-output-updated", (event) => {
      if (event instanceof CustomEvent) {
        updated.push(event.detail.bundle);
      }
    });

    renders.publish(render({ status: "ready" }, bundle("b")));
    renders.publish(render({ status: "ready" }, bundle("a")));
    // The presentation of `b` settles within the task that started it.
    await new Promise((resolve) => {
      setTimeout(resolve, 0);
    });

    expect(updated).toEqual([]);
    expect(element.marimoRender?.bundle).toBe("a".repeat(64));
    expect(element.getAttribute("data-state")).toBe("ready");
  });

  test("a failed render shows its diagnostics beside the last files and fires one error", async () => {
    const element = mount();
    const ready = next(element, "marimo-output-ready");
    renders.publish(render({ status: "ready" }, bundle("a")));
    await ready;
    const errors: Array<CustomEvent<unknown>> = [];
    element.addEventListener("marimo-output-error", (event) => {
      if (event instanceof CustomEvent) {
        errors.push(event);
      }
    });

    renders.publish(render({ status: "failed", diagnostics: [failure] }, bundle("a")));
    renders.publish(render({ status: "failed", diagnostics: [failure, failure] }, bundle("a")));

    expect(element.getAttribute("data-state")).toBe("error");
    expect(element.getAttribute("data-marimo-diagnostic-code")).toBe("typst-compile-error");
    expect(element.marimoRender?.bundle).toBe("a".repeat(64));
    expect(shadow(element, ".problems")?.textContent).toContain("main.typ:4");
    expect(errors.map((event) => event.detail)).toEqual([
      {
        render: "main.typ",
        code: "typst-compile-error",
        message: "unknown variable: rooms",
        hint: "Fix main.typ.",
        diagnostics: [failure],
      },
    ]);
  });

  test("a render source outside the project is render-host-invalid", async () => {
    document.body.innerHTML = `<marimo-output render="../main.typ"></marimo-output>`;
    const element = document.querySelector("marimo-output")!;
    await reaches(element, "error");

    expect(element.getAttribute("data-marimo-diagnostic-code")).toBe("render-host-invalid");
  });

  test("a host that leaves the page stops following the records", async () => {
    const element = mount();
    renders.publish({ ...render({ status: "rendering" }, null), source: "other.typ" });
    await reaches(element, "error");
    expect(renders.subscribers).toBe(1);

    element.remove();

    expect(renders.subscribers).toBe(0);
  });

  test("a page that runs its notebook in the browser reports render-results-unavailable", async () => {
    document.body.innerHTML = `<marimo-output-in-page render="main.typ"></marimo-output-in-page>`;
    const element = document.querySelector("marimo-output-in-page")!;
    const error = next(element, "marimo-output-error");
    await reaches(element, "error");

    expect(element.getAttribute("data-marimo-diagnostic-code")).toBe("render-results-unavailable");
    expect((await error).detail.code).toBe("render-results-unavailable");
  });

  test("a host that switches to a value keeps none of the render's controls", async () => {
    const element = mount();
    renders.publish(render({ status: "failed", diagnostics: [failure] }, null));
    await reaches(element, "error");

    element.removeAttribute("render");
    element.setAttribute("value", "chart");

    expect([...(element.shadowRoot?.children ?? [])].map((child) => child.localName)).toEqual([
      "slot",
    ]);
  });

  test("a page that cannot load its render host reports render-host-unavailable", async () => {
    vi.doMock("../src/renders/Host.ts", () => {
      throw new Error("The render host's chunk could not be loaded.");
    });
    vi.resetModules();
    const Unloaded = await import("../src/outputs/Host.ts");
    customElements.define(
      "marimo-output-unloaded",
      Unloaded.define({
        connection: fakeConnection(),
        claims: new Claims(),
        readiness: new Readiness(document.createElement("html")),
        renders: renders.records,
        declared: new Map(),
      }),
    );
    document.body.innerHTML = `<marimo-output-unloaded render="main.typ"></marimo-output-unloaded>`;
    const element = document.querySelector("marimo-output-unloaded")!;
    const error = next(element, "marimo-output-error");
    await reaches(element, "error");

    expect(element.getAttribute("data-marimo-diagnostic-code")).toBe("render-host-unavailable");
    expect((await error).detail).toMatchObject({
      render: "main.typ",
      code: "render-host-unavailable",
      hint: "Reload the page.",
    });
    vi.doUnmock("../src/renders/Host.ts");
  });
});
