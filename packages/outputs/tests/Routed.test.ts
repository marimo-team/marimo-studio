import { describe, it } from "@effect/vitest";
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import { Effect, Exit, Scope } from "effect";
import { expect, test } from "vite-plus/test";

import * as Routed from "../src/Routed.ts";

describe("Routed.route", () => {
  test.each([
    ["text/plain", "static"],
    ["application/json", "static"],
    ["image/png", "static"],
    ["image/svg+xml", "static"],
    ["text/html", "marimo"],
    ["text/markdown", "marimo"],
    ["application/vnd.marimo+mimebundle", "marimo"],
    ["application/vnd.vegalite.v5+json", "marimo"],
    ["text/latex", "marimo"],
  ])("shows %s on %s", (mimetype, adapter) => {
    expect(Routed.route({ mimetype, data: "" })).toBe(adapter);
  });
});

/** An adapter that records what it shows into a log. */
const recording = (name: string, log: Array<string>) =>
  OutputRenderer.Service.of({
    mount: (_element, media) =>
      Effect.acquireRelease(
        Effect.sync(() => {
          log.push(`${name} mount ${media.mimetype}`);
          return {
            replace: (next: OutputRenderer.Media) =>
              Effect.sync(() => log.push(`${name} replace ${next.mimetype}`)),
          };
        }),
        () => Effect.sync(() => log.push(`${name} release`)),
      ),
  });

describe("Routed.make", () => {
  it.effect(
    "replaces in place on the same adapter and moves to the other one when the route changes",
    () =>
      Effect.gen(function* () {
        const log: Array<string> = [];
        const renderer = Routed.make({
          static: recording("static", log),
          marimo: recording("marimo", log),
        });
        const scope = yield* Scope.make();
        const element = document.createElement("div");
        const mount = yield* renderer
          .mount(element, { mimetype: "text/plain", data: "1" })
          .pipe(Scope.provide(scope));
        yield* mount.replace({ mimetype: "image/png", data: "" });
        yield* mount.replace({ mimetype: "text/html", data: "<b>2</b>" });
        yield* mount.replace({ mimetype: "text/markdown", data: "<b>3</b>" });
        yield* Scope.close(scope, Exit.void);

        expect(log).toStrictEqual([
          "static mount text/plain",
          "static replace image/png",
          "static release",
          "marimo mount text/html",
          "marimo replace text/markdown",
          "marimo release",
        ]);
      }),
  );
});
