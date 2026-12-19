import { describe, expect, test } from "vite-plus/test";

import { followPageErrors } from "../src/PageErrors.ts";
import { Readiness } from "../src/Readiness.ts";

const RUNTIME = "http://127.0.0.1:1/_studio/assets/";

const page = () => {
  const target = new EventTarget();
  const readiness = new Readiness(document.createElement("html"));
  // SAFETY: followPageErrors only adds event listeners to the window.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  followPageErrors(target as Window, readiness, RUNTIME);
  return { target, readiness };
};

describe("page script errors", () => {
  test("an uncaught error names its script, line, and column", () => {
    const { target, readiness } = page();

    target.dispatchEvent(
      new ErrorEvent("error", {
        message: "Uncaught TypeError: document.body.missingFunction is not a function",
        error: new TypeError("document.body.missingFunction is not a function"),
        filename: "http://127.0.0.1:1/brief/",
        lineno: 84,
        colno: 21,
      }),
    );

    expect(readiness.diagnostics()).toEqual([
      expect.objectContaining({
        code: "page-script-error",
        scope: "page",
        severity: "error",
        message: "TypeError: document.body.missingFunction is not a function",
        location: { url: "http://127.0.0.1:1/brief/", line: 84, column: 21 },
      }),
    ]);
  });

  test("errors from the runtime's modules and from other origins stay out", () => {
    const { target, readiness } = page();

    target.dispatchEvent(
      new ErrorEvent("error", { message: "boom", filename: `${RUNTIME}runtime.js`, lineno: 1 }),
    );
    target.dispatchEvent(new ErrorEvent("error", { message: "Script error.", filename: "" }));

    expect(readiness.diagnostics()).toEqual([]);
  });

  test("a notice the browser raises without a thrown value stays out", () => {
    const { target, readiness } = page();

    // Chrome reports a layout that outran its ResizeObservers this way, on
    // the page's own URL at line 0, though no script threw.
    target.dispatchEvent(
      new ErrorEvent("error", {
        message: "ResizeObserver loop completed with undelivered notifications.",
        filename: "http://127.0.0.1:1/brief/",
        lineno: 0,
        colno: 0,
        error: null,
      }),
    );

    expect(readiness.diagnostics()).toEqual([]);
  });

  test("an unhandled rejection of page code is reported", () => {
    const { target, readiness } = page();
    const rejected = Object.assign(new Event("unhandledrejection"), {
      reason: new RangeError("no rows"),
    });

    target.dispatchEvent(rejected);

    expect(readiness.diagnostics()).toEqual([
      expect.objectContaining({ scope: "page", message: "RangeError: no rows" }),
    ]);
  });
});
