import * as Entry from "@marimo-studio/protocol/Entry";
import { expect, test, vi } from "vite-plus/test";

import { passShortcuts } from "../src/Shortcuts.ts";

const SHELL = "http://127.0.0.1:4100";

const press = (key: string, init: KeyboardEventInit = {}) =>
  document.body.dispatchEvent(
    new KeyboardEvent("keydown", { key, ctrlKey: true, bubbles: true, cancelable: true, ...init }),
  );

test("a page passes the dock's shortcuts on, only once Studio shows its frame", () => {
  const post = vi.spyOn(window.parent, "postMessage").mockImplementation(() => {});
  passShortcuts(window);
  const say = (source: MessageEventSource | null) =>
    window.dispatchEvent(
      new MessageEvent("message", { data: { type: Entry.FRAME_SHOWN }, origin: SHELL, source }),
    );

  // A page outside Preview leaves the keys to the browser.
  say(null);
  expect(press("'")).toBe(true);
  expect(post).not.toHaveBeenCalled();

  say(window.parent);
  say(window.parent);
  expect(press("'")).toBe(false);
  expect(press(",")).toBe(false);
  expect(post.mock.calls).toEqual([
    [{ type: Entry.SHORTCUT, key: "'" }, SHELL],
    [{ type: Entry.SHORTCUT, key: "," }, SHELL],
  ]);

  post.mockClear();
  // Every other key, and one the page handled, stays the page's.
  expect(press("s")).toBe(true);
  expect(press("'", { ctrlKey: false })).toBe(true);
  document.body.addEventListener("keydown", (event) => event.preventDefault(), { once: true });
  press(",");
  expect(post).not.toHaveBeenCalled();
});
