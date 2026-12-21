/**
 * The Studio dock in marimo's editor page.
 *
 * Studio's extension of marimo's server adds this module to marimo's editor
 * document with a script element whose `data-marimo-studio-dock` names the
 * dock's endpoint, relative to the document, and whose `data-key` holds the
 * page's dock key. The endpoint answers the shell's link relative to the
 * endpoint's URL, so the dock works below any path prefix. `startDock`
 * asks the endpoint where Studio stands for the page's notebook and shows a
 * Studio rail beside the editor. The rail opens a resizable panel. The shell
 * supplies the panel's close button while its document is loaded, and the dock
 * supplies one otherwise. A folder listing gets no dock.
 *
 * The dock keeps to its own shadow root and follows marimo's color scheme,
 * which it also sends to the shell. One rule in marimo's document,
 * `PANEL_RULE`, reserves room for the rail or the open panel. In a window
 * too narrow for both, the open panel covers marimo's page, which keeps its
 * width, and closing the panel returns to it. The browser remembers the
 * panel's width and whether it is open.
 *
 * @module
 */
import { Option, Schema } from "effect";

import * as Commands from "./Commands.ts";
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
const RAIL_WIDTH = 36;
const DEFAULT_WIDTH = 520;
const MINIMUM_WIDTH = 360;
/** The width the panel leaves marimo's page at least: its cells and floating controls. */
const EDITOR_WIDTH = 640;
const WIDTH_STEP = 24;
/** Seconds one exchange waits for Studio to open before it answers. */
const WAIT = 20;

/**
 * Narrows marimo's page to the space beside the rail or panel. marimo
 * positions its page and its floating controls against the nearest
 * positioned box, so a positioned body of the viewport's height, with a
 * right margin, reflows them beside the panel.
 */
export const PANEL_RULE =
  "html[data-marimo-studio-dock] body{position:relative;height:100vh;" +
  "margin-right:var(--marimo-studio-dock-width) !important}";

/**
 * Whether the open panel covers marimo's page in a viewport `viewport` pixels
 * wide, because the page and the narrowest panel do not fit side by side.
 */
export const covers = (viewport: number): boolean => viewport < MINIMUM_WIDTH + EDITOR_WIDTH;

/** The panel's width for `requested` beside marimo's page in a viewport `viewport` pixels wide. */
export const panelWidth = (requested: number, viewport: number): number =>
  Math.round(Math.max(MINIMUM_WIDTH, Math.min(requested, viewport - EDITOR_WIDTH)));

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

const labels = {
  starting: "Studio starting…",
  ready: "Studio",
  failed: "Studio unavailable",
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

export interface DockOptions {
  /** URLs of the Studio mark for dark and light color schemes. */
  readonly marks: { readonly dark: string; readonly light: string };
}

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

const STYLE = `
:host{all:initial;position:fixed;inset:0 0 0 auto;z-index:2147483000;display:block;
  font:13px/1.4 system-ui,-apple-system,"Segoe UI",sans-serif;
  --line:light-dark(#d1d9e0,#3d3d3d);--surface:light-dark(#fff,#151515);
  --text:light-dark(#1f2328,#e6e6e6);--muted:light-dark(#59636e,#a3a3a3);
  --focus:light-dark(#0969da,#4493f8);
  width:var(--marimo-studio-dock-width);background:light-dark(#f6f9f8,#1a2421);
  border-left:1px solid var(--line) !important;box-sizing:border-box}
button{all:unset;box-sizing:border-box;position:absolute;pointer-events:auto;cursor:pointer;
  display:flex;align-items:center;justify-content:center;gap:5px;color:var(--text);
  font-weight:600;z-index:1}
button[hidden]{display:none}
button[aria-expanded="false"]{writing-mode:vertical-rl;white-space:nowrap;
  padding:12px 0 15px;width:100%;color:light-dark(#174e42,#c6f5e7)}
button[aria-expanded="true"]{right:5px;top:5px;width:30px;height:30px;font-size:20px;font-weight:400}
button[aria-expanded="true"] img{display:none}
button[aria-expanded="false"][data-state="failed"]{color:light-dark(#9a2d24,#ffaca6)}
button:hover{background:light-dark(#daeee8,#284840)}
button:focus-visible,.resize:focus-visible{outline:2px solid var(--focus);outline-offset:-3px}
img{width:26px;height:26px}
.panel{position:absolute;inset:0;display:flex;overflow:auto;background:var(--surface)}
:host([data-covering]){width:100vw;border-left:0 !important}
.panel[hidden]{display:none}
.resize{position:absolute;inset:0 auto 0 0;width:6px;cursor:col-resize;z-index:1}
.resize[hidden]{display:none}
.resize:hover,.resize[data-dragging]{box-shadow:inset 2px 0 var(--focus)}
iframe{flex:1;border:0;width:100%;height:100%;background:var(--surface)}
:host([data-resizing]) iframe{pointer-events:none}
.message{margin:auto;max-width:32ch;overflow-wrap:anywhere;padding:40px 16px;text-align:center;color:var(--muted)}
.message strong{display:block;margin-bottom:4px;color:var(--text);font-weight:600}
`;

/** Elements of the dock, made once. */
const make = () => {
  const host = document.createElement("marimo-studio-dock");
  const root = host.attachShadow({ mode: "open" });
  const style = document.createElement("style");
  style.textContent = STYLE;
  const toggle = document.createElement("button");
  toggle.title = Commands.dockHint;
  toggle.setAttribute("aria-controls", "marimo-studio-panel");
  const mark = document.createElement("img");
  mark.alt = "";
  const label = document.createElement("span");
  label.id = "studio-label";
  toggle.append(mark, label);
  const panel = document.createElement("section");
  panel.id = "marimo-studio-panel";
  panel.className = "panel";
  panel.setAttribute("aria-label", "Marimo Studio");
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
  panel.append(resize, message);
  root.append(style, toggle, panel);
  return { host, toggle, mark, label, panel, resize, message };
};

/**
 * Show the dock for the page whose script element names `script`'s endpoint
 * and key. Returns a function that removes the dock.
 */
export const startDock = (options: DockOptions, script: HTMLScriptElement): (() => void) => {
  const named = script.dataset.marimoStudioDock;
  const key = script.dataset.key;
  if (named === undefined || key === undefined) {
    return () => {};
  }
  const endpoint = new URL(named, document.baseURI);
  const elements = make();
  const { host, toggle, mark, label, panel, resize, message } = elements;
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

  const render = () => {
    const focused = host.shadowRoot?.activeElement;
    const width = panelWidth(settings.width, globalThis.innerWidth);
    const covering = covers(globalThis.innerWidth);
    host.style.setProperty("color-scheme", theme);
    mark.src = options.marks[theme];
    toggle.dataset.state = studio.state;
    toggle.hidden = settings.open && shell !== null;
    toggle.setAttribute("aria-expanded", String(settings.open));
    label.textContent = settings.open ? "×" : labels[studio.state];
    toggle.setAttribute("aria-label", settings.open ? "Close Studio" : "Open Studio");
    if (!settings.open && studio.state !== "ready") {
      toggle.setAttribute("aria-describedby", label.id);
    } else {
      toggle.removeAttribute("aria-describedby");
    }
    panel.hidden = !settings.open;
    resize.hidden = covering;
    host.toggleAttribute("data-covering", settings.open && covering);
    resize.setAttribute("aria-valuenow", String(width));
    resize.setAttribute("aria-valuemin", String(MINIMUM_WIDTH));
    resize.setAttribute(
      "aria-valuemax",
      String(panelWidth(globalThis.innerWidth, globalThis.innerWidth)),
    );
    const root = document.documentElement;
    root.dataset.marimoStudioDock = "";
    root.style.setProperty(
      "--marimo-studio-dock-width",
      `${settings.open && !covering ? width : RAIL_WIDTH}px`,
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
    // A control that hides passes its focus on, such as Close to the shell
    // that brings its own. Focus the author moved to the notebook stays there.
    if (settings.open && focused instanceof HTMLElement && focused.hidden) {
      focusStudio();
    }
  };

  const update = (next: Partial<Settings>) => {
    settings = { ...settings, ...next };
    saveSettings(settings);
    render();
  };

  let editorTarget = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const rememberEditor = (event: FocusEvent) => {
    if (event.target instanceof HTMLElement && event.target !== host) {
      editorTarget = event.target;
    }
  };
  const focusEditor = () => {
    if (covers(globalThis.innerWidth) && settings.open) {
      update({ open: false });
    }
    editorTarget?.focus({ preventScroll: true });
    if (document.activeElement !== editorTarget || editorTarget === document.body) {
      if (settings.open) {
        frame?.blur();
      } else {
        toggle.focus();
      }
    }
  };
  const focusStudio = () => {
    if (!settings.open) {
      update({ open: true });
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
  const close = () => {
    const focused = document.activeElement === host;
    update({ open: false });
    if (focused) {
      focusEditor();
    }
  };
  const toggleStudio = () => {
    if (settings.open) {
      close();
    } else if (covers(globalThis.innerWidth) || document.activeElement === host) {
      focusStudio();
    } else {
      update({ open: true });
    }
  };
  const switchFocus = () => {
    if (settings.open && document.activeElement === host) {
      focusEditor();
    } else {
      focusStudio();
    }
  };
  let unbind: (() => void) | undefined;
  document.addEventListener("focusin", rememberEditor);
  toggle.addEventListener("click", () => (settings.open ? close() : focusStudio()));
  host.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && settings.open && !event.defaultPrevented && !event.isComposing) {
      close();
    }
  });
  resize.addEventListener("keydown", (event) => {
    const width = panelWidth(settings.width, globalThis.innerWidth);
    const steps = new Map([
      ["ArrowLeft", width + WIDTH_STEP],
      ["ArrowRight", width - WIDTH_STEP],
      ["Home", globalThis.innerWidth],
      ["End", MINIMUM_WIDTH],
    ]);
    const requested = steps.get(event.key);
    if (requested === undefined) {
      return;
    }
    event.preventDefault();
    update({ width: panelWidth(requested, globalThis.innerWidth) });
  });
  resize.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    resize.setPointerCapture(event.pointerId);
    resize.dataset.dragging = "";
    host.dataset.resizing = "";
  });
  resize.addEventListener("pointermove", (event) => {
    if (!resize.hasPointerCapture(event.pointerId)) {
      return;
    }
    settings = {
      ...settings,
      width: panelWidth(globalThis.innerWidth - event.clientX, globalThis.innerWidth),
    };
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
    if (settings.open && Option.isSome(decodeClose(event.data))) {
      close();
    }
    if (settings.open && isFocusEditor(event.data)) {
      focusEditor();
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
  const onResize = () => {
    const covered = host.hasAttribute("data-covering");
    render();
    if (!covered && host.hasAttribute("data-covering") && document.activeElement !== host) {
      focusStudio();
    }
  };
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
    unbind?.();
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
        unbind = Commands.listen({ toggleStudio, switchFocus });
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
