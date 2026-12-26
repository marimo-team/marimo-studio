import * as Entry from "@marimo-studio/protocol/Entry";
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
    const show = notice(window);

    show([lost]);
    expect(status()?.getAttribute("role")).toBe("status");
    expect(status()?.hidden).toBe(false);
    expect(status()?.textContent).toBe(`${lost.message} ${lost.hint}`);
    expect(status()?.dataset.severity).toBe("error");

    show([]);
    expect(status()?.hidden).toBe(true);
    expect(status()?.textContent).toBe("");
  });

  test("leaves read-only controls of a host to the view's author", () => {
    notice(window)([{ ...lost, code: "controls-unread", severity: "warning" }]);

    expect(status()).toBeNull();
  });

  test("fills the view's own notice element instead of adding one", () => {
    const own = document.createElement("aside");
    own.setAttribute("data-marimo-studio-notice", "");
    document.body.append(own);

    notice(window)([{ ...lost, severity: "warning", hint: undefined }]);

    expect(document.querySelectorAll("[data-marimo-studio-notice]")).toHaveLength(1);
    expect(own.textContent).toBe(lost.message);
    expect(own.dataset.severity).toBe("warning");
  });

  test("leaves the notebook's connection to Studio's Preview", () => {
    const show = notice(window);
    show([lost]);
    expect(status()?.hidden).toBe(false);

    const data: Entry.FrameShown = { type: Entry.FRAME_SHOWN };
    window.dispatchEvent(new MessageEvent("message", { source: window.parent, data }));
    expect(status()?.hidden).toBe(true);

    show([{ ...lost, code: "no-runtime", severity: "warning" }]);
    expect(status()?.hidden).toBe(true);
  });

  test("tells a reader that a setting was not recorded until they pick one that was", async () => {
    const readiness = new Readiness(document.createElement("html"), notice(window));

    readiness.unrecorded(true);
    await Promise.resolve();
    expect(status()?.textContent).toBe(
      "This combination of settings was not recorded. The results show the last recorded one.",
    );
    expect(readiness.diagnostics().map(({ code }) => code)).toEqual(["state-unrecorded"]);

    readiness.unrecorded(false);
    await Promise.resolve();
    expect(status()?.hidden).toBe(true);
    expect(readiness.diagnostics()).toEqual([]);
  });
});
