import { afterEach, describe, expect, test } from "vite-plus/test";

import type { Diagnostic } from "../src/Readiness.ts";

import { notice } from "../src/Notice.ts";
import { Readiness } from "../src/Readiness.ts";

const lost: Diagnostic = {
  code: "host-unavailable",
  message: "This page lost its connection to the notebook.",
  hint: "The page reconnects on its own once the notebook answers.",
  severity: "error",
  scope: "runtime",
};

const status = () => document.querySelector<HTMLElement>("[data-marimo-studio-notice]");

afterEach(() => {
  document.body.replaceChildren();
});

describe("the page's notice", () => {
  test("tells a reader what the connection reports, and hides once it is clear", () => {
    const show = notice(document);

    show([lost]);
    expect(status()?.getAttribute("role")).toBe("status");
    expect(status()?.hidden).toBe(false);
    expect(status()?.textContent).toBe(`${lost.message} ${lost.hint}`);
    expect(status()?.dataset.severity).toBe("error");

    show([]);
    expect(status()?.hidden).toBe(true);
    expect(status()?.textContent).toBe("");
  });

  test("fills the view's own notice element instead of adding one", () => {
    const own = document.createElement("aside");
    own.setAttribute("data-marimo-studio-notice", "");
    document.body.append(own);

    notice(document)([{ ...lost, severity: "warning", hint: undefined }]);

    expect(document.querySelectorAll("[data-marimo-studio-notice]")).toHaveLength(1);
    expect(own.textContent).toBe(lost.message);
    expect(own.dataset.severity).toBe("warning");
  });

  test("shows a lost connection and an unrecorded setting in one element", async () => {
    const root = document.createElement("html");
    const readiness = new Readiness(root, notice(document));
    const report = readiness.connect();
    report("failed", lost);
    readiness.unrecorded(true);
    await Promise.resolve();

    expect(document.querySelectorAll("[data-marimo-studio-notice]")).toHaveLength(1);
    expect(
      [...status()!.querySelectorAll("[data-marimo-diagnostic-code]")].map((line) =>
        line.getAttribute("data-marimo-diagnostic-code"),
      ),
    ).toEqual(["host-unavailable", "state-unrecorded"]);
    expect(readiness.diagnostics().map(({ code }) => code)).toEqual([
      "host-unavailable",
      "state-unrecorded",
    ]);

    readiness.unrecorded(false);
    report("live", null);
    await Promise.resolve();
    expect(status()?.hidden).toBe(true);
  });
});
