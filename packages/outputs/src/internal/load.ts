/**
 * Load the renderer bundle and its stylesheet from beside the page runtime.
 *
 * The bundle is served in `renderer/` next to `runtime.js`, which pages
 * import as `marimo-studio`.
 *
 * @module
 */
import { Effect, Schema } from "effect";

import type * as Bundle from "./bundle.ts";

// marimo's plugins copy the document's stylesheets whose title starts with
// "marimo" into their own shadow roots, and its menus and tooltips render in
// the document. marimo's PostCSS config scopes every rule under `.marimo`, so
// the sheet leaves the rest of the page alone.
const TITLE = "marimo-studio-renderer";

/** The renderer bundle or its stylesheet did not load from `url`. */
export class LoadError extends Schema.TaggedError<LoadError>()("LoadError", {
  url: Schema.String,
  message: Schema.String,
}) {}

const stylesheet = (href: string) =>
  new Promise<HTMLLinkElement>((resolve, reject) => {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.title = TITLE;
    link.href = href;
    link.addEventListener("load", () => resolve(link), { once: true });
    link.addEventListener(
      "error",
      () => {
        link.remove();
        reject(new Error(`Could not load ${href}.`));
      },
      { once: true },
    );
    document.head.append(link);
  });

/** The bundle and a copy of its stylesheet to adopt, until the scope closes. */
export const load = Effect.gen(function* () {
  const base = new URL("renderer/", import.meta.resolve("marimo-studio"));
  const css = new URL("renderer.css", base).href;
  const link = yield* Effect.acquireRelease(
    Effect.tryPromise({
      try: () => stylesheet(css),
      catch: (cause) => LoadError.make({ url: css, message: String(cause) }),
    }),
    (link) => Effect.sync(() => link.remove()),
  );
  const sheet = new CSSStyleSheet({ baseURL: link.href });
  sheet.replaceSync([...(link.sheet?.cssRules ?? [])].map((rule) => rule.cssText).join("\n"));
  const js = new URL("renderer.js", base).href;
  const module = yield* Effect.tryPromise({
    try: () =>
      // SAFETY: `renderer.js` is the bundle this package builds, which exports `bundle`.
      // oxlint-disable-next-line typescript/no-unsafe-type-assertion
      import(/* @vite-ignore */ js) as Promise<{ readonly bundle: Bundle.Bundle }>,
    catch: (cause) => LoadError.make({ url: js, message: String(cause) }),
  });
  return { bundle: module.bundle, sheet } satisfies Bundle.Loaded;
});
