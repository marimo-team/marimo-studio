/**
 * The page's notice: what its notebook connections report, such as a lost
 * connection or a notebook that is not running, as text a reader sees.
 *
 * The notice fills the first element with `data-marimo-studio-notice` in
 * the document, so a view places and styles its own. A page without one
 * gets a `<div data-marimo-studio-notice="runtime">` at the end of `<body>`,
 * which the runtime stylesheet pins to the bottom of the viewport. The
 * element is a polite live region, carries the worst severity in
 * `data-severity`, and is `hidden` while there is nothing to say.
 *
 * That a host lets no page read its controls concerns the view's author, so
 * `marimoStudio.diagnostics()` alone reports it.
 *
 * Studio's Preview says itself that a notebook has not run, with the way to
 * marimo, so a page shown there leaves that out.
 *
 * @module
 */
import type { Diagnostic, Notice } from "./Readiness.ts";

import { isFrameShown } from "./Revisions.ts";

const SELECTOR = "[data-marimo-studio-notice]";

const fill = (document: Document, diagnostics: ReadonlyArray<Diagnostic>): void => {
  let element = document.querySelector<HTMLElement>(SELECTOR);
  if (diagnostics.length === 0) {
    if (element !== null) {
      element.hidden = true;
      element.replaceChildren();
      delete element.dataset.severity;
    }
    return;
  }
  if (element === null) {
    if (document.body === null) {
      return;
    }
    element = document.createElement("div");
    element.setAttribute("data-marimo-studio-notice", "runtime");
    document.body.append(element);
  }
  if (!element.hasAttribute("role")) {
    element.setAttribute("role", "status");
  }
  element.dataset.severity = diagnostics.some(({ severity }) => severity === "error")
    ? "error"
    : "warning";
  element.replaceChildren(
    ...diagnostics.map((diagnostic) => {
      const line = document.createElement("p");
      line.setAttribute("data-marimo-diagnostic-code", diagnostic.code);
      line.append(diagnostic.message);
      if (diagnostic.hint !== undefined) {
        const hint = document.createElement("small");
        hint.textContent = diagnostic.hint;
        line.append(" ", hint);
      }
      return line;
    }),
  );
  element.hidden = false;
};

/** The notice of the page in `window`. */
export const notice = (window: Window): Notice => {
  let reported: ReadonlyArray<Diagnostic> = [];
  let previewed = false;
  const show = () =>
    fill(
      window.document,
      previewed ? reported.filter(({ code }) => code !== "no-runtime") : reported,
    );
  window.addEventListener("message", ({ source, data }) => {
    if (source === window.parent && isFrameShown(data)) {
      previewed = true;
      show();
    }
  });
  return (diagnostics) => {
    reported = diagnostics.filter(({ code }) => code !== "controls-unread");
    show();
  };
};
