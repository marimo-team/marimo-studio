/**
 * The dock's keyboard shortcuts, which marimo and browsers leave free on every
 * platform. The dock, the shell, and a page in Preview each listen for them.
 * This module holds no schema, as `Entry` does not.
 *
 * @module
 */

/** Opens and closes the panel, held with Ctrl. */
export const TOGGLE = "'";
/** Moves the focus between the notebook and Studio, held with Ctrl. */
export const SWITCH_FOCUS = ",";

/** The keys of the shortcut on `key`, as marimo writes them. */
export const keys = (key: string): ReadonlyArray<string> => [
  /mac/i.test(navigator.platform) ? "⌃" : "Ctrl",
  key,
];

/**
 * Run the action of each key held with Ctrl on this page until the returned
 * function is called. A key marimo or CodeMirror already handled stays theirs.
 */
export const listen = (actions: Readonly<Record<string, () => void>>): (() => void) => {
  const keydown = (event: KeyboardEvent) => {
    if (
      event.defaultPrevented ||
      event.isComposing ||
      event.repeat ||
      !event.ctrlKey ||
      event.shiftKey ||
      event.altKey ||
      event.metaKey ||
      (event.target instanceof Element && event.target.closest("dialog, [aria-modal=true]"))
    ) {
      return;
    }
    const run = actions[event.key];
    if (run !== undefined) {
      event.preventDefault();
      run();
    }
  };
  globalThis.addEventListener("keydown", keydown);
  return () => globalThis.removeEventListener("keydown", keydown);
};
