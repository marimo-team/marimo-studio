import { describe, expect, test } from "vite-plus/test";

import { followPageErrors } from "../src/PageErrors.ts";
import { Readiness } from "../src/Readiness.ts";

const RUNTIME = "http://127.0.0.1:1/_studio/assets/";

/** A page whose scripts raised `early` before the runtime loaded. */
const page = (...early: ReadonlyArray<ErrorEvent | PromiseRejectionEvent>) => {
  const target: EventTarget & Pick<Window, "marimoStudioErrors"> = Object.assign(
    new EventTarget(),
    { marimoStudioErrors: () => early },
  );
  const readiness = new Readiness(document.createElement("html"));
  // SAFETY: followPageErrors only takes the early errors and adds listeners.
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

  test("errors raised before the runtime loaded come first", () => {
    const { target, readiness } = page(
      new ErrorEvent("error", {
        error: new ReferenceError("missingFunction is not defined"),
        filename: "http://127.0.0.1:1/brief/",
        lineno: 12,
        colno: 9,
      }),
      Object.assign(new Event("unhandledrejection"), {
        promise: Promise.resolve(),
        reason: new RangeError("no rows"),
      }),
      new ErrorEvent("error", { error: new Error("boom"), filename: `${RUNTIME}runtime.js` }),
    );
    target.dispatchEvent(
      new ErrorEvent("error", {
        error: new TypeError("later"),
        filename: "http://127.0.0.1:1/brief/",
      }),
    );

    expect(readiness.diagnostics()).toEqual([
      expect.objectContaining({
        message: "ReferenceError: missingFunction is not defined",
        location: { url: "http://127.0.0.1:1/brief/", line: 12, column: 9 },
      }),
      expect.objectContaining({ message: "RangeError: no rows" }),
      expect.objectContaining({ message: "TypeError: later" }),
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
