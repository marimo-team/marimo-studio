/**
 * The page runtime every view's entry document loads, and the module page
 * code imports as `marimo-studio`.
 *
 * Loading it defines `<marimo-cell>`, `<marimo-output>`, and
 * `globalThis.marimoStudio`, follows every `mo-value` host in the
 * document, and reloads a page opened on its own when its view publishes
 * another revision. Its exports are the page API in `api.ts`.
 *
 * @module
 */
import type { Diagnostic } from "./Readiness.ts";

import * as Cells from "./cells/Host.ts";
import {
  announceView,
  claims,
  connection,
  declared,
  followRevisions,
  outputClaims,
  readiness,
  renders,
} from "./composition.ts";
import * as Outputs from "./outputs/Host.ts";
import style from "./runtime.css?inline";
import * as Values from "./values/Host.ts";

export * from "./api.ts";

const sheet = new CSSStyleSheet();
sheet.replaceSync(style);
document.adoptedStyleSheets = [sheet, ...document.adoptedStyleSheets];

globalThis.marimoStudio = {
  ready: () => readiness.ready(),
  diagnostics: () => readiness.diagnostics(),
};

if (customElements.get("marimo-cell") === undefined) {
  customElements.define("marimo-cell", Cells.define({ connection, claims, readiness }));
}
if (customElements.get("marimo-output") === undefined) {
  customElements.define(
    "marimo-output",
    Outputs.define({
      connection,
      claims: outputClaims,
      readiness,
      renders,
      declared,
    }),
  );
}
Values.start(document.documentElement, { connection, readiness, declared });
followRevisions(window);
announceView(window);

declare global {
  var marimoStudio: {
    /** Resolve once `<html data-marimo-studio-state>` is `ready`. */
    readonly ready: () => Promise<void>;
    /** The problems the page carries, up to 200. */
    readonly diagnostics: () => ReadonlyArray<Diagnostic>;
  };
}
