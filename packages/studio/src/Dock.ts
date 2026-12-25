/**
 * The Studio dock in marimo's editor page.
 *
 * Studio's extension of marimo's server adds this module to marimo's editor
 * document with a script element whose `data-marimo-studio-dock` names the
 * dock's endpoint, relative to the document, and whose `data-key` holds the
 * page's dock key. The endpoint answers the shell's link relative to the
 * endpoint's URL, so the dock works below any path prefix. `startDock`
 * asks the endpoint where Studio stands for the page's notebook and shows a
 * handle on the page's right edge: the Studio mark opens a panel with the
 * Studio shell, and Add view opens the shell's New view dialog. A page that
 * shows no notebook, such as a folder's file list, gets no dock.
 *
 * The dock keeps to its own shadow root and follows marimo's color scheme,
 * which it also sends to the shell. While the panel is open, one rule in
 * marimo's document, `PANEL_RULE`, narrows marimo's page to the space
 * beside it. The panel's width and whether it is open are kept in the
 * browser's local storage.
 *
 * @module
 */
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
const decodeNewViewOpened = Schema.decodeUnknownOption(DockMessages.NewViewOpened);

export const Settings = Schema.Struct({ open: Schema.Boolean, width: Schema.Finite });
export type Settings = typeof Settings.Type;

const StoredSettings = Schema.fromJsonString(Settings);
const decodeSettings = Schema.decodeUnknownOption(StoredSettings);
const encodeSettings = Schema.encodeSync(StoredSettings);

export const SETTINGS_KEY = "marimo-studio:dock";
export const KEY_HEADER = "Marimo-Studio-Dock";
const DEFAULT_WIDTH = 520;
const MINIMUM_WIDTH = 360;
/** The width the panel leaves marimo's page at least. */
const EDITOR_WIDTH = 360;
const WIDTH_STEP = 24;
/** Seconds one exchange waits for Studio to open before it answers. */
const WAIT = 20;

/**
 * Narrows marimo's page to the space beside the open panel. marimo
 * positions its page and its floating controls against the nearest
 * positioned box, so a positioned body of the viewport's height, with a
 * right margin, reflows them beside the panel.
 */
export const PANEL_RULE =
  "html[data-marimo-studio-dock] body{position:relative;height:100vh;" +
  "margin-right:var(--marimo-studio-dock-width) !important}";

/** The panel's width for `requested` in a viewport `viewport` pixels wide. */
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

const closed: Settings = { open: false, width: DEFAULT_WIDTH };

const saveSettings = (settings: Settings) => {
  try {
    storage()?.setItem(SETTINGS_KEY, encodeSettings(settings));
  } catch {
    // A browser that refuses storage keeps the dock's settings for this page.
  }
};

const failed = (message: string): Answer => ({ state: "failed", message });

/** What the Studio mark's title adds for each state. */
const STATE_NOTES = {
  starting: " (starting)",
  ready: "",
  failed: " (needs attention)",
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
  --hover:light-dark(#f3f4f6,#262626);--focus:light-dark(#0969da,#4493f8);
  pointer-events:none;width:var(--panel)}
:host([data-open="false"]){width:0}
.handle{position:absolute;top:50%;right:100%;transform:translateY(-50%);
  display:flex;flex-direction:column;gap:2px;padding:4px;pointer-events:auto;
  background:var(--surface);border:1px solid var(--line);border-right:0;
  border-radius:8px 0 0 8px;box-shadow:-2px 2px 8px rgb(0 0 0/.08)}
button{all:unset;box-sizing:border-box;display:grid;place-items:center;width:28px;height:28px;
  border-radius:6px;color:var(--text);cursor:pointer}
button:hover{background:var(--hover)}
button:focus-visible,.resize:focus-visible{outline:2px solid var(--focus);outline-offset:1px}
img,svg{width:18px;height:18px;display:block}
.toggle[data-state="starting"] img{opacity:.55}
.toggle[data-state="failed"]{box-shadow:inset 0 0 0 1.5px light-dark(#cf222e,#f85149)}
.panel{position:absolute;inset:0;display:flex;pointer-events:auto;background:var(--surface);
  border-left:1px solid var(--line)}
.panel[hidden]{display:none}
.resize{position:absolute;inset:0 auto 0 -4px;width:8px;cursor:col-resize;z-index:1}
.resize:hover,.resize[data-dragging]{background:linear-gradient(90deg,transparent 3px,var(--focus) 3px,var(--focus) 5px,transparent 5px)}
iframe{flex:1;border:0;width:100%;height:100%;background:var(--surface)}
:host([data-resizing]) iframe{pointer-events:none}
.message{margin:auto;max-width:28ch;padding:16px;text-align:center;color:var(--muted)}
.message strong{display:block;margin-bottom:4px;color:var(--text);font-weight:600}
`;

const SVG = "http://www.w3.org/2000/svg";

/** The plus icon of Add view, as the shell draws it. */
const plus = () => {
  const icon = document.createElementNS(SVG, "svg");
  const path = document.createElementNS(SVG, "path");
  for (const [name, value] of [
    ["viewBox", "0 0 24 24"],
    ["fill", "none"],
    ["stroke", "currentColor"],
    ["stroke-width", "2"],
    ["stroke-linecap", "round"],
    ["aria-hidden", "true"],
  ]) {
    icon.setAttribute(name, value);
  }
  path.setAttribute("d", "M12 5v14M5 12h14");
  icon.append(path);
  return icon;
};

/** Elements of the dock, made once. */
const make = () => {
  const host = document.createElement("marimo-studio-dock");
  const root = host.attachShadow({ mode: "open" });
  const style = document.createElement("style");
  style.textContent = STYLE;
  const handle = document.createElement("div");
  handle.className = "handle";
  handle.setAttribute("role", "toolbar");
  handle.setAttribute("aria-label", "Marimo Studio");
  handle.setAttribute("aria-orientation", "vertical");
  const toggle = document.createElement("button");
  toggle.className = "toggle";
  toggle.setAttribute("aria-controls", "marimo-studio-panel");
  const mark = document.createElement("img");
  mark.alt = "";
  toggle.append(mark);
  const add = document.createElement("button");
  add.className = "add";
  add.setAttribute("aria-label", "Add view");
  add.title = "Add view";
  add.append(plus());
  handle.append(toggle, add);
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
  const message = document.createElement("p");
  message.className = "message";
  message.setAttribute("role", "status");
  panel.append(resize, message);
  root.append(style, handle, panel);
  return { host, toggle, mark, add, panel, resize, message };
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
  const { host, toggle, mark, add, panel, resize, message } = elements;
  const layout = document.createElement("style");
  layout.textContent = PANEL_RULE;

  let studio: Answer = { state: "starting" };
  let settings = loadSettings();
  let frame: HTMLIFrameElement | null = null;
  let shellReady = false;
  /** A person asked for Add view and no shell has opened its New view dialog yet. */
  let adding = false;
  let stopped = false;
  let theme = pageTheme();

  const shellOrigin = () =>
    studio.state === "ready" ? new URL(studio.shell, endpoint).origin : null;

  const tellShellTheTheme = () => {
    const origin = shellOrigin();
    if (!shellReady || !frame?.contentWindow || origin === null) {
      return;
    }
    const message: typeof DockMessages.Theme.Type = { type: DockMessages.THEME, theme };
    frame.contentWindow.postMessage(message, origin);
  };

  const askShellToAdd = () => {
    const origin = shellOrigin();
    if (!adding || !shellReady || !frame?.contentWindow || origin === null) {
      return;
    }
    const request: typeof DockMessages.AddView.Type = { type: DockMessages.ADD_VIEW };
    frame.contentWindow.postMessage(request, origin);
  };

  const render = () => {
    const width = panelWidth(settings.width, globalThis.innerWidth);
    host.dataset.open = String(settings.open);
    host.style.setProperty("--panel", `${width}px`);
    host.style.setProperty("color-scheme", theme);
    mark.src = options.marks[theme];
    toggle.dataset.state = studio.state;
    toggle.setAttribute("aria-expanded", String(settings.open));
    const label = settings.open ? "Close Studio" : "Open Studio";
    toggle.setAttribute("aria-label", label);
    toggle.title = `${label}${STATE_NOTES[studio.state]}`;
    panel.hidden = !settings.open;
    resize.setAttribute("aria-valuenow", String(width));
    resize.setAttribute("aria-valuemin", String(MINIMUM_WIDTH));
    resize.setAttribute("aria-valuemax", String(globalThis.innerWidth - EDITOR_WIDTH));
    const root = document.documentElement;
    if (settings.open) {
      root.dataset.marimoStudioDock = "";
      root.style.setProperty("--marimo-studio-dock-width", `${width}px`);
    } else {
      delete root.dataset.marimoStudioDock;
      root.style.removeProperty("--marimo-studio-dock-width");
    }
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

  toggle.addEventListener("click", () => update({ open: !settings.open }));
  add.addEventListener("click", () => {
    adding = true;
    update({ open: true });
    askShellToAdd();
  });
  host.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && settings.open) {
      update({ open: false });
      toggle.focus();
    }
  });
  resize.addEventListener("keydown", (event) => {
    const steps = new Map([
      ["ArrowLeft", settings.width + WIDTH_STEP],
      ["ArrowRight", settings.width - WIDTH_STEP],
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
    if (frame === null || event.source !== frame.contentWindow || event.origin !== shellOrigin()) {
      return;
    }
    if (Option.isSome(decodeNewViewOpened(event.data))) {
      adding = false;
    }
    // The frame's document can reload without a sign the dock can see
    // across origins, so the dock repeats Add view to each shell that says
    // it is ready until one opens the dialog.
    if (Option.isSome(decodeShellReady(event.data))) {
      shellReady = true;
      tellShellTheTheme();
      askShellToAdd();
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
