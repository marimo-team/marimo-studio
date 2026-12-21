import * as Record from "effect/Record";

interface Shortcut {
  readonly code: string;
  readonly ctrl?: boolean;
  readonly shift?: boolean;
  readonly alt?: boolean;
  readonly meta?: boolean;
}

interface Command {
  readonly label: string;
  readonly shortcut?: Shortcut;
}

export const catalog = {
  toggleStudio: {
    label: "Toggle Studio",
    // marimo binds Ctrl+Shift+; to Unfold all cells on Windows.
    shortcut: navigator.userAgent.includes("Windows")
      ? { ctrl: true, code: "Quote" }
      : { ctrl: true, shift: true, code: "Semicolon" },
  },
  switchFocus: {
    label: "Switch focus",
    shortcut: { ctrl: true, code: "Semicolon" },
  },
  openStudioTab: { label: "Open Studio in new tab" },
} satisfies Record<string, Command>;

export type Actions = Partial<Record<keyof typeof catalog, () => void>>;

const punctuation: Readonly<Record<string, string>> = { Semicolon: ";", Quote: "'" };

const formatShortcut = (shortcut: Shortcut) =>
  [
    shortcut.ctrl && "Ctrl",
    shortcut.alt && "Alt",
    shortcut.meta && "Meta",
    shortcut.shift && "Shift",
    punctuation[shortcut.code] ?? shortcut.code.replace(/^(Key|Digit)/, ""),
  ]
    .filter(Boolean)
    .join("+");

export const hint = ({ label, shortcut }: Command) =>
  shortcut ? `${label} (${formatShortcut(shortcut)})` : label;

export const dockHint = [catalog.toggleStudio, catalog.switchFocus].map(hint).join("\n");

const matches = (event: KeyboardEvent, shortcut: Shortcut) => {
  return (
    event.code === shortcut.code &&
    event.ctrlKey === !!shortcut.ctrl &&
    event.shiftKey === !!shortcut.shift &&
    event.altKey === !!shortcut.alt &&
    event.metaKey === !!shortcut.meta
  );
};

export const listen = (actions: Actions) => {
  const bindings = Record.keys(catalog).flatMap((id) => {
    const { shortcut }: Command = catalog[id];
    const run = actions[id];
    return shortcut && run ? [{ shortcut, run }] : [];
  });
  if (bindings.length === 0) {
    return () => {};
  }
  const keydown = (event: KeyboardEvent) => {
    if (
      event.defaultPrevented ||
      event.isComposing ||
      event.repeat ||
      (event.target instanceof Element && event.target.closest("dialog, [aria-modal=true]"))
    ) {
      return;
    }
    for (const { shortcut, run } of bindings) {
      if (matches(event, shortcut)) {
        event.preventDefault();
        run();
        return;
      }
    }
  };
  globalThis.addEventListener("keydown", keydown);
  return () => globalThis.removeEventListener("keydown", keydown);
};
