/**
 * Load the renderer bundle and its stylesheet from beside the page runtime.
 *
 * The bundle is served in `renderer/` next to `runtime.js`, which pages
 * import as `marimo-studio`.
 *
 * @module
 */
import { Effect, Schema } from "effect";

import * as Bundle from "./bundle.ts";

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

/** The bundle and a copy of its stylesheet to adopt, until the scope closes. */
export const loadIn = Effect.fnUntraced(function* (page: Document, isolated: boolean) {
  const base = new URL("renderer/", import.meta.resolve("marimo-studio"));
  const css = new URL("renderer.css", base).href;
  const link = yield* Effect.acquireRelease(
    Effect.sync(() => {
      const link = page.createElement("link");
      link.rel = "stylesheet";
      link.title = TITLE;
      link.href = css;
      return link;
    }),
    (link) => Effect.sync(() => link.remove()),
  );
  yield* Effect.callback<void, LoadError>((resume, signal) => {
    link.addEventListener("load", () => resume(Effect.void), { once: true, signal });
    link.addEventListener(
      "error",
      () => resume(Effect.fail(LoadError.make({ url: css, message: `Could not load ${css}.` }))),
      { once: true, signal },
    );
    page.head.append(link);
  });
  const sheet = new (page.defaultView ?? window).CSSStyleSheet({ baseURL: link.href });
  sheet.replaceSync([...(link.sheet?.cssRules ?? [])].map((rule) => rule.cssText).join("\n"));
  const js = new URL("renderer.js", base).href;
  const bundle = isolated
    ? yield* Effect.callback<Bundle.Bundle, LoadError>((resume, signal) => {
        const script = page.createElement("script");
        script.type = "module";
        script.src = js;
        script.setAttribute(Bundle.ENTRY_ATTRIBUTE, "");
        const failed = () =>
          resume(Effect.fail(LoadError.make({ url: js, message: `Could not load ${js}.` })));
        script.addEventListener("error", failed, { once: true, signal });
        script.addEventListener("load", failed, { once: true, signal });
        script.addEventListener(
          Bundle.READY,
          (event) => {
            // SAFETY: The renderer entry sends its bundle in this same-realm event.
            // oxlint-disable-next-line typescript/no-unsafe-type-assertion
            resume(Effect.succeed((event as CustomEvent<Bundle.Bundle>).detail));
          },
          { once: true, signal },
        );
        page.head.append(script);
        return Effect.sync(() => script.remove());
      })
    : yield* Effect.tryPromise({
        try: async () => {
          // SAFETY: `renderer.js` is the bundle this package builds, which exports `bundle`.
          // oxlint-disable-next-line typescript/no-unsafe-type-assertion
          const module = (await import(/* @vite-ignore */ js)) as {
            readonly bundle: Bundle.Bundle;
          };
          return module.bundle;
        },
        catch: (cause) => LoadError.make({ url: js, message: String(cause) }),
      });
  return { bundle, sheet } satisfies Bundle.Loaded;
});

export const load = Effect.suspend(() => loadIn(document, false));
