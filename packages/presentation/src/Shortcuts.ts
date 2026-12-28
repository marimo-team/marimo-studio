/**
 * The dock's shortcuts on a page in Preview. A frame keeps the keys pressed in
 * it, so the page passes these on to the Studio shell.
 *
 * @module
 */
import * as Entry from "@marimo-studio/protocol/Entry";
import * as Shortcuts from "@marimo-studio/protocol/Shortcuts";

import { isFrameShown } from "./Revisions.ts";

/**
 * Pass each shortcut that nothing on the page handled to the window that
 * frames it, from the moment that window says the frame is on screen. A page
 * outside Studio's Preview hears no such word and leaves the keys alone.
 */
export function passShortcuts(window: Window): void {
  const follow = (event: MessageEvent) => {
    if (event.source !== window.parent || !isFrameShown(event.data)) {
      return;
    }
    window.removeEventListener("message", follow);
    const pass = (key: string) => () => {
      const message: Entry.Shortcut = { type: Entry.SHORTCUT, key };
      window.parent.postMessage(message, event.origin);
    };
    Shortcuts.listen({
      [Shortcuts.TOGGLE]: pass(Shortcuts.TOGGLE),
      [Shortcuts.SWITCH_FOCUS]: pass(Shortcuts.SWITCH_FOCUS),
    });
  };
  window.addEventListener("message", follow);
}
