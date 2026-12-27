import { describe, it } from "@effect/vitest";
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import { Effect, Exit, Scope } from "effect";
import { expect } from "vite-plus/test";

import * as Static from "../src/Static.ts";

const PNG =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=";

/** Mount `media` into a new element and keep the mount open. */
const show = (media: OutputRenderer.Media) =>
  Effect.gen(function* () {
    const scope = yield* Scope.make();
    const element = document.createElement("div");
    const renderer = yield* OutputRenderer.Service;
    const mount = yield* renderer.mount(element, media).pipe(Scope.provide(scope));
    return { element, mount, release: Scope.close(scope, Exit.void) };
  }).pipe(Effect.provide(Static.layer));

describe("Static.layer", () => {
  it.effect("shows text/plain as preformatted text", () =>
    Effect.gen(function* () {
      const { element } = yield* show({ mimetype: "text/plain", data: "<b>42</b>" });

      expect(element.querySelector("pre")?.textContent).toBe("<b>42</b>");
    }),
  );

  it.effect.each(["text/html", "text/markdown"])("inserts %s as HTML", (mimetype) =>
    Effect.gen(function* () {
      const { element } = yield* show({
        mimetype,
        data: '<span class="markdown"><h1 id="report">Report</h1></span>',
      });

      expect(element.querySelector("h1#report")?.textContent).toBe("Report");
      expect(element.hasAttribute(Static.INERT_ATTRIBUTE)).toBe(false);
    }),
  );

  it.effect("keeps marimo's controls as inert HTML and marks the mount", () =>
    Effect.gen(function* () {
      const { element } = yield* show({
        mimetype: "text/html",
        data: "<marimo-ui-element object-id='Xref-0'><marimo-slider data-initial-value='10'></marimo-slider></marimo-ui-element>",
      });

      expect(element.querySelector("marimo-slider")?.getAttribute("data-initial-value")).toBe("10");
      expect(element.hasAttribute(Static.INERT_ATTRIBUTE)).toBe(true);
    }),
  );

  it.effect.each([
    [
      "a data URL",
      { mimetype: "image/png", data: `data:image/png;base64,${PNG}` },
      `data:image/png;base64,${PNG}`,
    ],
    ["base64", { mimetype: "image/png", data: PNG }, `data:image/png;base64,${PNG}`],
    [
      "SVG text",
      { mimetype: "image/svg+xml", data: "<svg xmlns='http://www.w3.org/2000/svg'/>" },
      `data:image/svg+xml;charset=utf-8,${encodeURIComponent("<svg xmlns='http://www.w3.org/2000/svg'/>")}`,
    ],
  ] as const)("shows an image given as %s", ([_label, media, source]) =>
    Effect.gen(function* () {
      const { element } = yield* show(media);

      expect(element.querySelector("img")?.getAttribute("src")).toBe(source);
    }),
  );

  it.effect("shows an image at the display size its metadata gives", () =>
    Effect.gen(function* () {
      const sized = yield* show({
        mimetype: "image/png",
        data: PNG,
        metadata: { width: 272, height: 198 },
      });
      const natural = yield* show({ mimetype: "image/png", data: PNG });

      const image = sized.element.querySelector("img");
      expect([image?.getAttribute("width"), image?.getAttribute("height")]).toEqual(["272", "198"]);
      expect(natural.element.querySelector("img")?.hasAttribute("width")).toBe(false);
    }),
  );

  it.effect("shows application/json as indented JSON", () =>
    Effect.gen(function* () {
      const { element } = yield* show({
        mimetype: "application/json",
        data: '{"total":42,"rows":[1,2]}',
      });

      expect(element.querySelector("pre")?.textContent).toBe(
        JSON.stringify({ total: 42, rows: [1, 2] }, null, 2),
      );
    }),
  );

  it.effect("shows the best member of a mimebundle", () =>
    Effect.gen(function* () {
      const { element } = yield* show({
        mimetype: "application/vnd.marimo+mimebundle",
        data: JSON.stringify({
          "text/plain": "<Figure>",
          "image/png": `data:image/png;base64,${PNG}`,
        }),
      });

      expect(element.querySelector("img")?.getAttribute("src")).toBe(
        `data:image/png;base64,${PNG}`,
      );
      expect(element.querySelector("pre")).toBeNull();
    }),
  );

  it.effect("shows a mimebundle's image at the display size its metadata gives", () =>
    Effect.gen(function* () {
      const { element } = yield* show({
        mimetype: "application/vnd.marimo+mimebundle",
        data: JSON.stringify({
          "image/png": `data:image/png;base64,${PNG}`,
          __metadata__: { "image/png": { width: 272, height: 198 } },
        }),
      });

      const image = element.querySelector("img");
      expect([image?.getAttribute("width"), image?.getAttribute("height")]).toEqual(["272", "198"]);
    }),
  );

  it.effect("names a media type it cannot show and marks the mount", () =>
    Effect.gen(function* () {
      const { element } = yield* show({ mimetype: "application/vnd.vegalite.v5+json", data: "{}" });

      expect(element.textContent).toContain("application/vnd.vegalite.v5+json");
      expect(element.hasAttribute(Static.INERT_ATTRIBUTE)).toBe(true);
    }),
  );

  it.effect("replaces what a mount shows", () =>
    Effect.gen(function* () {
      const { element, mount } = yield* show({
        mimetype: "text/html",
        data: "<marimo-slider></marimo-slider>",
      });
      yield* mount.replace({ mimetype: "text/plain", data: "done" });

      expect(element.textContent).toBe("done");
      expect(element.hasAttribute(Static.INERT_ATTRIBUTE)).toBe(false);
    }),
  );

  it.effect("empties the element when the scope closes", () =>
    Effect.gen(function* () {
      const { element, release } = yield* show({
        mimetype: "text/html",
        data: "<marimo-slider></marimo-slider>",
      });
      yield* release;

      expect(element.childNodes).toHaveLength(0);
      expect(element.hasAttribute(Static.INERT_ATTRIBUTE)).toBe(false);
    }),
  );
});
