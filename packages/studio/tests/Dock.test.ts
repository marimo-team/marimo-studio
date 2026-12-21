import { afterEach, beforeEach, describe, expect, test, vi } from "vite-plus/test";

import * as Dock from "../src/Dock.ts";
import * as DockMessages from "../src/DockMessages.ts";

const SHELL = "http://localhost:4100/open#key=shell-1";
const SHELL_ORIGIN = "http://localhost:4100";

let stop: (() => void) | undefined;
let answers: Array<Dock.Answer | Promise<Dock.Answer>> = [];
let requests: Array<{ url: string; key: string | null }> = [];

beforeEach(() => {
  localStorage.clear();
  answers = [];
  requests = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: URL, init: RequestInit) => {
      requests.push({
        url: `${url.pathname}${url.search}`,
        key: new Headers(init.headers).get(Dock.KEY_HEADER),
      });
      const answer = answers.shift() ?? { state: "starting" };
      return new Response(JSON.stringify(await answer), {
        headers: { "content-type": "application/json" },
      });
    }),
  );
});

afterEach(() => {
  stop?.();
  stop = undefined;
  vi.unstubAllGlobals();
  document.body.replaceChildren();
});

/** Start the dock as marimo's editor page loads it, with the page's key. */
const start = (...script: Array<Dock.Answer | Promise<Dock.Answer>>) => {
  answers = script;
  const element = document.createElement("script");
  element.dataset.marimoStudioDock = "_studio/dock";
  element.dataset.key = "page-key";
  stop = Dock.startDock({ marks: { dark: "dark.svg", light: "light.svg" } }, element);
};

const dock = () => document.querySelector("marimo-studio-dock")?.shadowRoot ?? null;

const shown = async () => {
  await vi.waitFor(() => expect(dock()).not.toBeNull());
  const root = dock();
  if (root === null) {
    throw new Error("The dock is not on the page");
  }
  return root;
};

const button = (root: ShadowRoot, name: string) => {
  const found = [...root.querySelectorAll("button")].find(
    (element) => element.getAttribute("aria-label") === name,
  );
  if (found === undefined) {
    throw new Error(`No button ${name}`);
  }
  return found;
};

const frame = (root: ShadowRoot) => root.querySelector("iframe");

/** The shell in the panel's frame says it renders. */
const shellReady = (root: ShadowRoot) =>
  globalThis.dispatchEvent(
    new MessageEvent("message", {
      data: { type: DockMessages.SHELL_READY, document: 1 },
      origin: SHELL_ORIGIN,
      source: frame(root)?.contentWindow ?? null,
    }),
  );

const shortcut = (init: KeyboardEventInit = {}) =>
  new KeyboardEvent("keydown", {
    bubbles: true,
    cancelable: true,
    ctrlKey: true,
    code: "Semicolon",
    ...init,
  });

describe("dock", () => {
  test("asks for the page's Studio with the page's key", async () => {
    start({ state: "ready", shell: SHELL });
    await shown();

    expect(requests).toEqual([{ url: "/_studio/dock?wait=0", key: "page-key" }]);
  });

  test("opens a shell link relative to the dock's endpoint", async () => {
    start({ state: "ready", shell: "s/shell-token/" });
    const root = await shown();
    await vi.waitFor(() => expect(button(root, "Open Studio").dataset.state).toBe("ready"));
    button(root, "Open Studio").click();

    expect(frame(root)?.getAttribute("src")).toBe(
      new URL("_studio/s/shell-token/", document.baseURI).href,
    );
  });

  test("a page that shows no notebook gets no dock", async () => {
    start({ state: "absent" });
    await vi.waitFor(() => expect(requests).toHaveLength(1));
    await Promise.resolve();

    expect(document.querySelector("marimo-studio-dock")).toBeNull();
    expect(document.documentElement.dataset.marimoStudioDock).toBeUndefined();
  });

  test("the rail reports startup while the dock waits for the shell link", async () => {
    const ready = Promise.withResolvers<Dock.Answer>();
    start({ state: "starting" }, ready.promise);
    const root = await shown();
    expect(requests[1]?.url).toBe("/_studio/dock?wait=20");
    const toggle = button(root, "Open Studio");
    expect(toggle.textContent).toContain("Studio starting");
    toggle.click();
    expect(root.querySelector('[role="status"]')?.textContent).toContain("Starting Studio");

    ready.resolve({ state: "ready", shell: SHELL });
    await vi.waitFor(() => expect(frame(root)?.getAttribute("src")).toBe(SHELL));
  });

  test("the rail opens its panel and Escape restores focus to the rail", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const toggle = button(root, "Open Studio");
    const panel = root.getElementById(toggle.getAttribute("aria-controls") ?? "");
    expect(toggle.textContent).toBe("Studio");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(panel?.hidden).toBe(true);
    toggle.click();

    expect(panel?.hidden).toBe(false);
    expect(frame(root)?.getAttribute("src")).toBe(SHELL);
    expect(button(root, "Close Studio").getAttribute("aria-expanded")).toBe("true");
    expect(root.activeElement).toBe(button(root, "Close Studio"));
    root.activeElement?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true, composed: true }),
    );
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(root.activeElement).toBe(toggle);
    expect(panel?.hidden).toBe(true);
  });

  test("toggling the panel leaves the notebook focused and keeps the loaded shell", async () => {
    vi.stubGlobal("innerWidth", 1400);
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const editor = document.createElement("textarea");
    document.body.append(editor);
    editor.focus();
    const toggle = () => editor.dispatchEvent(shortcut({ shiftKey: true, key: ":" }));
    expect(toggle()).toBe(false);
    const shell = frame(root);
    expect(shell).toBeVisible();
    expect(document.activeElement).toBe(editor);
    toggle();
    expect(shell).not.toBeVisible();
    toggle();
    expect(frame(root)).toBe(shell);
    expect(document.activeElement).toBe(editor);
    stop?.();
    expect(toggle()).toBe(true);
  });

  test("switching back to a covered notebook closes Studio and restores the editor", async () => {
    vi.stubGlobal("innerWidth", 800);
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const editor = document.createElement("textarea");
    document.body.append(editor);
    editor.focus();
    editor.dispatchEvent(shortcut());
    const source = frame(root)?.contentWindow;
    const send = (type: string, origin = SHELL_ORIGIN) =>
      globalThis.dispatchEvent(
        new MessageEvent("message", { data: { type, document: 1 }, origin, source }),
      );
    send(DockMessages.SHELL_READY);
    expect(root.activeElement).toBe(frame(root));
    send(DockMessages.FOCUS_EDITOR, "https://example.com");
    expect(root.activeElement).toBe(frame(root));
    send(DockMessages.FOCUS_EDITOR);
    expect(document.activeElement).toBe(editor);
    expect(button(root, "Open Studio")).toBeVisible();
  });

  test("a late shell leaves focus in the cell the author returned to", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const editor = document.createElement("textarea");
    document.body.append(editor);
    button(root, "Open Studio").click();
    editor.focus();
    globalThis.dispatchEvent(
      new MessageEvent("message", {
        data: { type: DockMessages.SHELL_READY, document: 1 },
        origin: SHELL_ORIGIN,
        source: frame(root)?.contentWindow,
      }),
    );
    expect(document.activeElement).toBe(editor);
  });

  test("other shortcuts, key repeats, composition and handled events stay with the editor", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    for (const init of [
      { repeat: true },
      { isComposing: true },
      { altKey: true },
      { metaKey: true },
      { code: "KeyK" },
    ]) {
      expect(globalThis.dispatchEvent(shortcut(init))).toBe(true);
    }
    const handled = shortcut();
    handled.preventDefault();
    globalThis.dispatchEvent(handled);
    expect(frame(root)).toBeNull();
  });

  test("the rail reports a failure and the panel explains it", async () => {
    start({ state: "failed", message: "view.toml names no provider" });
    const root = await shown();
    const toggle = button(root, "Open Studio");
    expect(toggle.textContent).toBe("Studio unavailable");
    toggle.click();
    expect(root.querySelector('[role="status"]')?.textContent).toContain(
      "view.toml names no provider",
    );
    expect(frame(root)).toBeNull();
    button(root, "Close Studio").click();
    expect(root.activeElement).toBe(toggle);
  });

  test("the shell takes over Close and the dock keeps its frame for the next open", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const toggle = button(root, "Open Studio");
    toggle.click();
    const shell = frame(root);
    const send = (
      type: string,
      origin: string,
      source: MessageEventSource | null = shell?.contentWindow ?? null,
    ) =>
      globalThis.dispatchEvent(
        new MessageEvent("message", { data: { type, document: 1 }, origin, source }),
      );

    send(DockMessages.SHELL_READY, SHELL_ORIGIN);
    expect(toggle.hidden).toBe(true);
    send(DockMessages.CLOSE, "http://localhost:4999");
    send(DockMessages.CLOSE, SHELL_ORIGIN, globalThis.window);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");

    send(DockMessages.CLOSE, SHELL_ORIGIN);
    expect(toggle.hidden).toBe(false);
    expect(root.activeElement).toBe(toggle);
    toggle.click();
    expect(frame(root)).toBe(shell);
    expect(toggle.hidden).toBe(true);
  });

  test("the dock closes the panel itself once the shell's document left the frame", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const toggle = button(root, "Open Studio");
    toggle.click();
    // A message that arrives after its document unloaded has another source.
    const send = (type: string, document: number, source: MessageEventSource | null = null) =>
      globalThis.dispatchEvent(
        new MessageEvent("message", { data: { type, document }, origin: SHELL_ORIGIN, source }),
      );

    send(DockMessages.SHELL_READY, 1, frame(root)?.contentWindow);
    expect(toggle.hidden).toBe(true);
    send(DockMessages.SHELL_LEAVING, 1);
    expect(button(root, "Close Studio").hidden).toBe(false);

    send(DockMessages.SHELL_READY, 2, frame(root)?.contentWindow);
    send(DockMessages.SHELL_READY, 3, frame(root)?.contentWindow);
    send(DockMessages.SHELL_LEAVING, 2);
    expect(toggle.hidden).toBe(true);
  });

  test("reloads marimo's editor when the shell asks", async () => {
    const reload = vi.fn<() => void>();
    vi.stubGlobal("location", { reload });
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    button(root, "Open Studio").click();
    const send = (origin: string) =>
      globalThis.dispatchEvent(
        new MessageEvent("message", {
          data: { type: DockMessages.RELOAD_EDITOR },
          origin,
          source: frame(root)?.contentWindow ?? null,
        }),
      );

    send("http://localhost:4999");
    expect(reload).not.toHaveBeenCalled();

    send(SHELL_ORIGIN);
    expect(reload).toHaveBeenCalledOnce();
  });
});

describe("theme", () => {
  afterEach(() => {
    document.body.style.removeProperty("color-scheme");
  });

  test("follows marimo's color scheme and tells the shell", async () => {
    document.body.style.setProperty("color-scheme", "dark");
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    button(root, "Open Studio").click();
    const window = frame(root)?.contentWindow;
    if (!window) {
      throw new Error("The panel has no shell");
    }
    const post = vi.spyOn(window, "postMessage");
    globalThis.dispatchEvent(
      new MessageEvent("message", {
        data: { type: DockMessages.SHELL_READY, document: 1 },
        origin: SHELL_ORIGIN,
        source: window,
      }),
    );

    expect(root.querySelector("img")?.getAttribute("src")).toBe("dark.svg");
    expect(post).toHaveBeenCalledWith({ type: DockMessages.THEME, theme: "dark" }, SHELL_ORIGIN);

    document.body.style.setProperty("color-scheme", "light");
    await vi.waitFor(() =>
      expect(post).toHaveBeenLastCalledWith(
        { type: DockMessages.THEME, theme: "light" },
        SHELL_ORIGIN,
      ),
    );
    expect(root.querySelector("img")?.getAttribute("src")).toBe("light.svg");
  });
});

describe("settings", () => {
  test("the first open leaves room for the notebook beside the panel", async () => {
    vi.stubGlobal("innerWidth", 1100);
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    button(root, "Open Studio").click();
    expect(root.querySelector('[role="separator"]')?.getAttribute("aria-valuenow")).toBe("440");
    expect(document.documentElement.style.getPropertyValue("--marimo-studio-dock-width")).toBe(
      "440px",
    );
  });

  test("in a window too narrow for both, the panel covers the notebook until it closes", async () => {
    vi.stubGlobal("innerWidth", 900);
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const host = root.host;
    button(root, "Open Studio").click();
    expect(host).toHaveAttribute("data-covering");
    expect(root.querySelector('[role="separator"]')).not.toBeVisible();
    // marimo's page keeps its width under the panel.
    expect(document.documentElement.style.getPropertyValue("--marimo-studio-dock-width")).toBe(
      "36px",
    );
    button(root, "Close Studio").click();
    expect(host).not.toHaveAttribute("data-covering");
  });

  test("a panel that covers the notebook takes focus while the shell loads and after", async () => {
    vi.stubGlobal("innerWidth", 900);
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const toggle = button(root, "Open Studio");
    toggle.click();
    expect(root.activeElement).toBe(button(root, "Close Studio"));

    // The shell's own Close button takes over, inside the frame.
    shellReady(root);
    expect(toggle).not.toBeVisible();
    expect(root.activeElement).toBe(frame(root));

    root.activeElement?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true, composed: true }),
    );
    expect(root.activeElement).toBe(toggle);
    toggle.click();
    expect(root.activeElement).toBe(frame(root));
  });

  test("a window that narrows moves focus off the resize handle it hides", async () => {
    vi.stubGlobal("innerWidth", 1360);
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    button(root, "Open Studio").click();
    shellReady(root);
    root.querySelector<HTMLElement>('[role="separator"]')?.focus();

    vi.stubGlobal("innerWidth", 900);
    globalThis.dispatchEvent(new Event("resize"));
    expect(root.activeElement).toBe(frame(root));
  });

  test("the panel reopens at the width the person chose", async () => {
    vi.stubGlobal("innerWidth", 1360);
    start({ state: "ready", shell: SHELL });
    let root = await shown();
    button(root, "Open Studio").click();
    const resize = root.querySelector<HTMLElement>('[role="separator"]');
    resize?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
    expect(resize?.getAttribute("aria-valuenow")).toBe("544");
    stop?.();

    start({ state: "ready", shell: SHELL });
    root = await shown();
    await vi.waitFor(() => expect(frame(root)?.getAttribute("src")).toBe(SHELL));
    expect(root.querySelector('[role="separator"]')?.getAttribute("aria-valuenow")).toBe("544");
  });

  test("leaves marimo's page this much room at least", () => {
    expect(Dock.panelWidth(2000, 1360)).toBe(720);
    expect(Dock.panelWidth(100, 1360)).toBe(360);
    expect(Dock.covers(999)).toBe(true);
    expect(Dock.covers(1000)).toBe(false);
  });

  test("a browser that refuses storage still shows the dock", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("storage is disabled");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("storage is disabled");
    });
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    button(root, "Open Studio").click();

    expect(frame(root)?.getAttribute("src")).toBe(SHELL);
  });
});
