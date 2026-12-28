/**
 * The Studio dock in marimo's editor page.
 *
 * Studio's extension of marimo's server adds this module to marimo's editor
 * document with a script element whose `data-marimo-studio-dock` names the
 * dock's endpoint, relative to the document, and whose `data-key` holds the
 * page's dock key. The endpoint answers the shell's link relative to the
 * endpoint's URL, so the dock works below any path prefix. `startDock`
 * asks the endpoint where Studio stands for the page's notebook and shows a
 * rail beside the editor, the counterpart of marimo's sidebar: its icon opens
 * and closes a resizable panel. The shell supplies the panel's header while its
 * document is loaded, and the dock supplies one otherwise. A folder listing
 * gets no dock.
 *
 * The dock keeps to its own shadow root. It takes its colors, font, and sizes
 * from the variables of marimo's theme and tells the shell marimo's color
 * scheme. `PANEL_RULE` in marimo's document reserves room for the rail and the
 * open panel. In a window too narrow for both, the panel covers marimo's page,
 * which keeps its width, and the rail stays to close it. The browser remembers
 * the panel's width and whether it is open.
 *
 * @module
 */
import { LINE_ICON } from "@marimo-studio/brand/Mark";
import * as Shortcuts from "@marimo-studio/protocol/Shortcuts";
import { Option, Schema } from "effect";

import * as DockMessages from "./DockMessages.ts";

/** Where Studio stands for the page's notebook, as the endpoint answers. */
export const Answer = Schema.Union([
  Schema.Struct({ state: Schema.Literal("starting") }),
  Schema.Struct({ state: Schema.Literal("ready"), shell: Schema.String }),
  Schema.Struct({ state: Schema.Literal("failed"), message: Schema.String }),
  Schema.Struct({ state: Schema.Literal("absent") }),
]);
export type Answer = typeof Answer.Type;

const decodeAnswer = Schema.decodeUnknownOption(Answer);
const decodeShellReady = Schema.decodeUnknownOption(DockMessages.ShellReady);
const decodeShellLeaving = Schema.decodeUnknownOption(DockMessages.ShellLeaving);
const isFocusEditor = Schema.is(DockMessages.FocusEditor);
const decodeClose = Schema.decodeUnknownOption(DockMessages.Close);
const decodeReloadEditor = Schema.decodeUnknownOption(DockMessages.ReloadEditor);

export const Settings = Schema.Struct({ open: Schema.Boolean, width: Schema.Finite });
export type Settings = typeof Settings.Type;

const StoredSettings = Schema.fromJsonString(Settings);
const decodeSettings = Schema.decodeUnknownOption(StoredSettings);
const encodeSettings = Schema.encodeSync(StoredSettings);

export const SETTINGS_KEY = "marimo-studio:dock";
export const KEY_HEADER = "Marimo-Studio-Dock";
/** A button of 30 pixels with 6 on either side, close to the width of marimo's sidebar. */
const RAIL_WIDTH = "42px";
const DEFAULT_WIDTH = 520;
const MINIMUM_WIDTH = 360;
/** The width the panel leaves marimo's page at least: its cells and floating controls. */
const EDITOR_WIDTH = 640;
const WIDTH_STEP = 24;
/** Seconds one exchange waits for Studio to open before it answers. */
const WAIT = 20;

/**
 * Narrows marimo's page to the space beside the rail and the panel. marimo
 * positions its page and its floating controls against the nearest
 * positioned box, so a positioned body of the viewport's height, with a
 * right margin, reflows them beside the panel. The dock leaves with marimo's
 * sidebar when the page prints or marimo shows an output full screen.
 */
export const PANEL_RULE =
  "@media screen{html[data-marimo-studio-dock]:not(.marimo-fullscreen) body{" +
  "position:relative;height:100vh;margin-right:var(--marimo-studio-dock-width) !important}}" +
  "@media print{marimo-studio-dock{display:none}}" +
  "html.marimo-fullscreen marimo-studio-dock{display:none}";

/**
 * Whether the open panel covers marimo's page, because the page and the
 * narrowest panel do not fit in `room` pixels beside the rail.
 */
export const covers = (room: number): boolean => room < MINIMUM_WIDTH + EDITOR_WIDTH;

/** The panel's width for `requested` in a page `room` pixels wide beside the rail. */
export const panelWidth = (requested: number, room: number): number =>
  Math.round(Math.max(MINIMUM_WIDTH, Math.min(requested, room - EDITOR_WIDTH)));

const storage = (): Storage | null => {
  try {
    return globalThis.localStorage;
  } catch {
    return null;
  }
};

const loadSettings = (): Settings => {
  const viewport = globalThis.innerWidth;
  const closed = {
    open: false,
    width: panelWidth(Math.min(DEFAULT_WIDTH, viewport * 0.4), viewport),
  };
  try {
    const stored = storage()?.getItem(SETTINGS_KEY);
    if (stored !== undefined && stored !== null) {
      return Option.getOrElse(decodeSettings(stored), () => closed);
    }
  } catch {
    // A browser that refuses storage opens the dock closed.
  }
  return closed;
};

const saveSettings = (settings: Settings) => {
  try {
    storage()?.setItem(SETTINGS_KEY, encodeSettings(settings));
  } catch {
    // A browser that refuses storage keeps the dock's settings for this page.
  }
};

const failed = (message: string): Answer => ({ state: "failed", message });

const TOOLTIPS = {
  starting: "Studio is starting…",
  ready: "Build views in Studio",
  failed: "Studio could not open",
  absent: "",
} as const satisfies Record<Answer["state"], string>;

/** Ask `endpoint` where Studio stands, waiting up to `wait` seconds. */
const ask = async (endpoint: URL, key: string, wait: number): Promise<Answer> => {
  const url = new URL(endpoint);
  url.searchParams.set("wait", String(wait));
  let response: Response;
  try {
    response = await fetch(url, {
      headers: { [KEY_HEADER]: key },
      cache: "no-store",
      credentials: "same-origin",
    });
  } catch {
    return failed("Studio could not be reached. Reload the page to try again.");
  }
  if (response.status === 404) {
    return failed("This page's link to Studio was used. Reload the page to open Studio.");
  }
  if (!response.ok) {
    return failed(`Studio answered ${response.status}.`);
  }
  const body: unknown = await response.json().catch(() => null);
  return Option.getOrElse(decodeAnswer(body), () => failed("Studio answered in an unknown shape."));
};

type Theme = typeof DockMessages.Theme.Type.theme;

/**
 * marimo's color scheme: the `color-scheme` marimo's theme sets on its page,
 * or the system's when the page sets none.
 */
const pageTheme = (): Theme => {
  const scheme = getComputedStyle(document.body).colorScheme;
  if (scheme === "light" || scheme === "dark") {
    return scheme;
  }
  return globalThis.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
};

// The variables are marimo's. The fallbacks are its default theme. The rail's
// button and the panel's header share the row of marimo's own buttons at the
// top right, which are centered 25 pixels down. The shell's docked toolbar has
// the same height and buttons, so nothing moves when it replaces the header.
const STYLE = `
:host{all:initial;position:fixed;inset:0 0 0 auto;z-index:40;display:flex;
  width:var(--marimo-studio-dock-width);box-sizing:border-box;
  font:.875rem/1.43 var(--text-font,"PT Sans",sans-serif);
  --page:var(--background,light-dark(#fff,#181c1a));
  --panel:light-dark(var(--page),var(--slate-1,#111113));
  --text:var(--foreground,light-dark(#0f172a,#eaeeed));
  --muted:var(--muted-foreground,light-dark(#64748b,#abb1ae));
  --strong:var(--slate-11,light-dark(#60646c,#b0b4ba));
  --line:var(--slate-7,light-dark(#cdced6,#43484e))}
:host([data-covering]){width:100vw}
*{box-sizing:border-box}
[hidden]{display:none !important}
button{all:unset;box-sizing:border-box;cursor:pointer;display:flex;align-items:center;justify-content:center}
button{width:30px;height:30px;border-radius:calc(var(--radius,8px) - 2px)}
button:hover{background:var(--sage-3,light-dark(#eef1f0,#202221))}
button:focus-visible{outline:1px solid var(--ring,#94a3b8);outline-offset:1px}
svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;
  stroke-linecap:round;stroke-linejoin:round}
.rail{position:relative;flex:none;width:${RAIL_WIDTH};padding:10px 6px 6px;
  background:var(--page);color:var(--muted)}
.rail button[aria-expanded="true"]{background:var(--sage-4,light-dark(#e6e9e8,#272a29))}
.rail button[data-state="starting"] svg{opacity:.5}
.rail button[data-state="failed"]{color:var(--destructive,#e5484d)}
.tooltip{position:absolute;top:10px;right:calc(100% + 4px);padding:.375rem .75rem;white-space:nowrap;
  display:grid;grid-template-columns:auto auto;gap:.25rem .5rem;
  pointer-events:none;visibility:hidden;color:var(--popover-foreground,var(--text));
  background:var(--popover,light-dark(#fff,#252927));border:1px solid var(--border,var(--line));
  border-radius:calc(var(--radius,8px) - 2px);box-shadow:0 1px 2px rgb(0 0 0/.05)}
kbd{display:inline-block;margin-left:.25rem;padding:0 .5rem;font:inherit;font-size:.75rem;line-height:inherit;color:var(--muted);
  border:1px solid color-mix(in srgb,var(--text) 20%,transparent);border-radius:calc(var(--radius,8px) - 2px)}
.rail button:not([data-pressed]):hover+.tooltip{visibility:visible;transition:visibility 0s .2s}
.rail button:not([data-pressed]):focus-visible+.tooltip{visibility:visible}
.panel{position:relative;flex:1;min-width:0;display:flex;background:var(--panel);
  border-left:1px solid var(--line);border-right:1px solid var(--border,var(--line))}
.header{position:absolute;inset:0 0 auto;z-index:1;display:flex;align-items:center;
  justify-content:space-between;height:51px;padding:0 6px 0 .75rem;background:var(--panel);
  border-bottom:1px solid var(--border,var(--line));color:var(--strong);
  font-weight:600;letter-spacing:.025em;text-transform:uppercase}
.header button{color:var(--muted)}
.header svg{width:16px;height:16px}
.resize{position:absolute;inset:0 auto 0 0;width:4px;cursor:col-resize;z-index:2;outline:none;
  touch-action:none;transition:250ms linear background-color}
.resize::after{content:"";position:absolute;inset:0 -2px}
.resize:hover,.resize:focus-visible,.resize[data-dragging]{background:var(--strong)}
iframe{flex:1;border:0;width:100%;height:100%;background:var(--panel)}
:host([data-resizing]) iframe{pointer-events:none}
.message{margin:auto;max-width:32ch;overflow-wrap:anywhere;padding:4rem 1rem 1rem;text-align:center;
  color:var(--muted)}
.message strong{display:block;margin-bottom:.25rem;color:var(--text);font-weight:600}
`;

const CLOSE = `<path d="M18 6 6 18M6 6l12 12"/>`;

const icon = (paths: string) => `<svg viewBox="0 0 24 24" aria-hidden="true">${paths}</svg>`;

/** A row of the rail's tooltip: `text`, and the keys of the shortcut on `key`. */
const tip = (text: string, key: string) => {
  const keys = document.createElement("span");
  for (const name of Shortcuts.keys(key)) {
    const cap = document.createElement("kbd");
    cap.textContent = name;
    keys.append(cap);
  }
  const label = document.createElement("span");
  label.textContent = text;
  return [label, keys];
};

/** Elements of the dock, made once. */
const make = () => {
  const host = document.createElement("marimo-studio-dock");
  const root = host.attachShadow({ mode: "open" });
  const style = document.createElement("style");
  style.textContent = STYLE;
  const rail = document.createElement("div");
  rail.className = "rail";
  const toggle = document.createElement("button");
  toggle.innerHTML = icon(LINE_ICON);
  toggle.setAttribute("aria-label", "Studio");
  toggle.setAttribute("aria-controls", "marimo-studio-panel");
  toggle.setAttribute("aria-describedby", "studio-tooltip");
  toggle.setAttribute("aria-keyshortcuts", `Control+${Shortcuts.TOGGLE}`);
  const tooltip = document.createElement("span");
  tooltip.id = "studio-tooltip";
  tooltip.className = "tooltip";
  tooltip.setAttribute("role", "tooltip");
  rail.append(toggle, tooltip);
  const panel = document.createElement("section");
  panel.id = "marimo-studio-panel";
  panel.className = "panel";
  panel.setAttribute("aria-label", "Marimo Studio");
  const header = document.createElement("header");
  header.className = "header";
  const close = document.createElement("button");
  close.innerHTML = icon(CLOSE);
  close.setAttribute("aria-label", "Close Studio");
  header.append("Studio", close);
  const resize = document.createElement("div");
  resize.className = "resize";
  resize.tabIndex = 0;
  resize.setAttribute("role", "separator");
  resize.setAttribute("aria-orientation", "vertical");
  resize.setAttribute("aria-label", "Resize Studio");
  resize.setAttribute("aria-controls", panel.id);
  const message = document.createElement("p");
  message.className = "message";
  message.setAttribute("role", "status");
  panel.append(header, resize, message);
  root.append(style, panel, rail);
  return { host, rail, toggle, tooltip, panel, header, close, resize, message };
};

/**
 * Tell marimo's page that its width changed, once it has its new layout, as
 * marimo does for its own panels, so plots and widgets fit it.
 */
const announceWidth = () => {
  requestAnimationFrame(() =>
    requestAnimationFrame(() => globalThis.dispatchEvent(new Event("resize"))),
  );
};

/**
 * Show the dock for the page whose script element names `script`'s endpoint
 * and key. Returns a function that removes the dock.
 */
export const startDock = (script: HTMLScriptElement): (() => void) => {
  const named = script.dataset.marimoStudioDock;
  const key = script.dataset.key;
  if (named === undefined || key === undefined) {
    return () => {};
  }
  const endpoint = new URL(named, document.baseURI);
  const elements = make();
  const { host, rail, toggle, tooltip, panel, header, close, resize, message } = elements;
  const layout = document.createElement("style");
  layout.textContent = PANEL_RULE;

  let studio: Answer = { state: "starting" };
  let settings = loadSettings();
  let frame: HTMLIFrameElement | null = null;
  /** The document in the frame that announced itself as the shell. */
  let shell: number | null = null;
  let stopped = false;
  let theme = pageTheme();

  const shellOrigin = () =>
    studio.state === "ready" ? new URL(studio.shell, endpoint).origin : null;

  const tellShellTheTheme = () => {
    const origin = shellOrigin();
    if (shell === null || !frame?.contentWindow || origin === null) {
      return;
    }
    const message: typeof DockMessages.Theme.Type = { type: DockMessages.THEME, theme };
    frame.contentWindow.postMessage(message, origin);
  };

  const room = () => globalThis.innerWidth - rail.offsetWidth;

  const render = () => {
    const width = panelWidth(settings.width, room());
    const covering = settings.open && covers(room());
    host.toggleAttribute("data-covering", covering);
    host.style.setProperty("color-scheme", theme);
    toggle.dataset.state = studio.state;
    toggle.setAttribute("aria-expanded", String(settings.open));
    tooltip.replaceChildren(
      ...(studio.state === "ready"
        ? [...tip(TOOLTIPS.ready, Shortcuts.TOGGLE), ...tip("Switch focus", Shortcuts.SWITCH_FOCUS)]
        : [TOOLTIPS[studio.state]]),
    );
    header.hidden = shell !== null;
    panel.hidden = !settings.open;
    if (covering && host.shadowRoot?.activeElement === resize) {
      toggle.focus();
    }
    resize.hidden = covering;
    resize.setAttribute("aria-valuenow", String(width));
    resize.setAttribute("aria-valuemin", String(MINIMUM_WIDTH));
    resize.setAttribute("aria-valuemax", String(panelWidth(room(), room())));
    const root = document.documentElement;
    root.dataset.marimoStudioDock = "";
    root.style.setProperty(
      "--marimo-studio-dock-width",
      settings.open && !covering ? `calc(${width}px + ${RAIL_WIDTH})` : RAIL_WIDTH,
    );
    if (studio.state === "ready") {
      message.hidden = true;
      if (settings.open && frame === null) {
        frame = document.createElement("iframe");
        frame.title = "Marimo Studio";
        frame.src = new URL(studio.shell, endpoint).href;
        panel.append(frame);
      }
    } else {
      message.hidden = false;
      message.replaceChildren();
      const title = document.createElement("strong");
      title.textContent = studio.state === "failed" ? "Studio could not open" : "Starting Studio";
      message.append(
        title,
        studio.state === "failed" ? studio.message : "Studio opens here when it is ready.",
      );
    }
  };

  const update = (next: Partial<Settings>) => {
    settings = { ...settings, ...next };
    saveSettings(settings);
    render();
  };

  const setOpen = (open: boolean) => {
    update({ open });
    announceWidth();
  };
  /** Close the panel, whose focus the rail takes. */
  const closePanel = () => {
    const focused = document.activeElement === host;
    setOpen(false);
    if (focused) {
      toggle.focus();
    }
  };

  /** The element of marimo's page that last had focus. */
  let editorFocus = document.activeElement;
  const rememberEditor = (event: FocusEvent) => {
    if (event.target instanceof Element && event.target !== host) {
      editorFocus = event.target;
    }
  };
  /** Return focus to marimo's page, which a covering panel has to leave. */
  const focusEditor = () => {
    if (settings.open && covers(room())) {
      setOpen(false);
    }
    if (editorFocus instanceof HTMLElement && editorFocus.isConnected) {
      editorFocus.focus({ preventScroll: true });
    }
    if (document.activeElement === host) {
      toggle.focus();
    }
  };
  /** Open the panel and return focus to the shell, or to the rail until it has loaded. */
  const focusStudio = () => {
    if (!settings.open) {
      setOpen(true);
    }
    const origin = shellOrigin();
    if (shell === null || !frame?.contentWindow || origin === null) {
      toggle.focus();
      return;
    }
    frame.focus({ preventScroll: true });
    const message: typeof DockMessages.FocusStudio.Type = { type: DockMessages.FOCUS_STUDIO };
    frame.contentWindow.postMessage(message, origin);
  };
  const shortcuts = {
    [Shortcuts.TOGGLE]: () => {
      if (settings.open) {
        if (document.activeElement === host) {
          focusEditor();
        }
        setOpen(false);
      } else if (covers(room())) {
        focusStudio();
      } else {
        setOpen(true);
      }
    },
    [Shortcuts.SWITCH_FOCUS]: () => {
      if (settings.open && document.activeElement === host) {
        focusEditor();
      } else {
        focusStudio();
      }
    },
  };
  let unbind = () => {};
  document.addEventListener("focusin", rememberEditor);
  toggle.addEventListener("click", () => {
    setOpen(!settings.open);
    toggle.focus();
    // The tooltip would cover the panel's header. It returns with the next visit.
    toggle.dataset.pressed = "";
  });
  for (const left of ["pointerleave", "blur"]) {
    toggle.addEventListener(left, () => delete toggle.dataset.pressed);
  }
  close.addEventListener("click", closePanel);
  resize.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      closePanel();
      return;
    }
    const width = panelWidth(settings.width, room());
    const steps = new Map([
      ["ArrowLeft", width + WIDTH_STEP],
      ["ArrowRight", width - WIDTH_STEP],
      ["Home", room()],
      ["End", MINIMUM_WIDTH],
    ]);
    const requested = steps.get(event.key);
    if (requested === undefined) {
      return;
    }
    event.preventDefault();
    update({ width: panelWidth(requested, room()) });
    announceWidth();
  });
  /** The width as a drag began, which the panel reopens at once it is dragged shut. */
  let dragged = settings.width;
  resize.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    dragged = settings.width;
    resize.setPointerCapture(event.pointerId);
    resize.dataset.dragging = "";
    host.dataset.resizing = "";
  });
  resize.addEventListener("pointermove", (event) => {
    if (!resize.hasPointerCapture(event.pointerId)) {
      return;
    }
    const requested = room() - event.clientX;
    if (requested < MINIMUM_WIDTH / 2) {
      settings = { ...settings, width: dragged };
      endResize(event);
      closePanel();
      return;
    }
    settings = { ...settings, width: panelWidth(requested, room()) };
    render();
  });
  const endResize = (event: PointerEvent) => {
    if (!resize.hasPointerCapture(event.pointerId)) {
      return;
    }
    resize.releasePointerCapture(event.pointerId);
    delete resize.dataset.dragging;
    delete host.dataset.resizing;
    update({});
    announceWidth();
  };
  resize.addEventListener("pointerup", endResize);
  resize.addEventListener("pointercancel", endResize);
  const onMessage = (event: MessageEvent) => {
    const leaving = decodeShellLeaving(event.data);
    if (Option.isSome(leaving) && leaving.value.document === shell) {
      shell = null;
      render();
      return;
    }
    if (frame === null || event.source !== frame.contentWindow || event.origin !== shellOrigin()) {
      return;
    }
    if (isFocusEditor(event.data)) {
      focusEditor();
    }
    if (settings.open && Option.isSome(decodeClose(event.data))) {
      closePanel();
    }
    if (Option.isSome(decodeReloadEditor(event.data))) {
      globalThis.location.reload();
    }
    const ready = decodeShellReady(event.data);
    if (Option.isSome(ready)) {
      shell = ready.value.document;
      render();
      tellShellTheTheme();
    }
  };
  const onResize = () => render();
  globalThis.addEventListener("message", onMessage);
  globalThis.addEventListener("resize", onResize);
  // marimo switches its theme by changing classes and styles on its page.
  const themes = new MutationObserver(() => {
    const next = pageTheme();
    if (next === theme) {
      return;
    }
    theme = next;
    render();
    tellShellTheTheme();
  });
  for (const element of [document.documentElement, document.body]) {
    themes.observe(element, { attributes: true, attributeFilter: ["class", "style"] });
  }

  const stop = () => {
    stopped = true;
    unbind();
    document.removeEventListener("focusin", rememberEditor);
    themes.disconnect();
    globalThis.removeEventListener("message", onMessage);
    globalThis.removeEventListener("resize", onResize);
    delete document.documentElement.dataset.marimoStudioDock;
    document.documentElement.style.removeProperty("--marimo-studio-dock-width");
    layout.remove();
    host.remove();
  };

  const follow = async () => {
    let wait = 0;
    while (!stopped) {
      studio = await ask(endpoint, key, wait);
      if (stopped) {
        return;
      }
      if (studio.state === "absent") {
        stop();
        return;
      }
      if (!host.isConnected) {
        document.head.append(layout);
        document.body.append(host);
        unbind = Shortcuts.listen(shortcuts);
      }
      render();
      if (studio.state !== "starting") {
        return;
      }
      wait = WAIT;
    }
  };
  void follow();
  return stop;
};
