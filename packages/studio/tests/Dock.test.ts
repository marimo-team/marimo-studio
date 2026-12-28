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
  vi.stubGlobal("innerWidth", 1360);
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
  stop = Dock.startDock(element);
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

const tooltip = (root: ShadowRoot) => root.querySelector('[role="tooltip"]')?.textContent;

const frame = (root: ShadowRoot) => root.querySelector("iframe");

const press = (key: string, init: KeyboardEventInit = {}) =>
  new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ctrlKey: true, ...init });

describe("shortcuts", () => {
  const ready = async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    await vi.waitFor(() => expect(button(root, "Studio").dataset.state).toBe("ready"));
    const cell = document.createElement("textarea");
    document.body.append(cell);
    cell.focus();
    return { root, cell, toggle: button(root, "Studio") };
  };

  test("Ctrl+' opens and closes the panel and leaves the notebook focused", async () => {
    const { root, cell, toggle } = await ready();
    expect(cell.dispatchEvent(press("'"))).toBe(false);
    const shell = frame(root);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(document.activeElement).toBe(cell);
    cell.dispatchEvent(press("'"));
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    cell.dispatchEvent(press("'"));
    expect(frame(root)).toBe(shell);

    toggle.focus();
    toggle.dispatchEvent(press("'", { composed: true }));
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(document.activeElement).toBe(cell);
    stop?.();
    expect(cell.dispatchEvent(press("'"))).toBe(true);
  });

  test("Ctrl+, moves the focus into Studio and back, past a panel that covers the notebook", async () => {
    vi.stubGlobal("innerWidth", 800);
    const { root, cell, toggle } = await ready();
    cell.dispatchEvent(press(","));
    expect(root.host).toHaveAttribute("data-covering");
    expect(document.activeElement).toBe(root.host);
    const source = frame(root)?.contentWindow ?? null;
    const send = (type: string, origin = SHELL_ORIGIN) =>
      globalThis.dispatchEvent(
        new MessageEvent("message", { data: { type, document: 1 }, origin, source }),
      );
    send(DockMessages.SHELL_READY);
    send(DockMessages.FOCUS_EDITOR, "http://localhost:4999");
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    send(DockMessages.FOCUS_EDITOR);
    expect(document.activeElement).toBe(cell);
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    if (source === null) {
      throw new Error("The panel has no shell");
    }
    const post = vi.spyOn(source, "postMessage");
    cell.dispatchEvent(press(","));
    expect(post).toHaveBeenCalledWith({ type: DockMessages.FOCUS_STUDIO }, SHELL_ORIGIN);
    expect(root.activeElement).toBe(frame(root));
  });

  test("a key marimo handled, and every other key, stays with the notebook", async () => {
    const { cell, toggle } = await ready();
    for (const event of [
      press("'", { repeat: true }),
      press("'", { isComposing: true }),
      press("'", { altKey: true }),
      press("'", { metaKey: true }),
      // marimo splits a cell with this one.
      press("'", { shiftKey: true }),
      // marimo unfolds every cell with this one.
      press(";"),
    ]) {
      expect(cell.dispatchEvent(event)).toBe(true);
    }
    const handled = press("'");
    handled.preventDefault();
    cell.dispatchEvent(handled);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  test("the rail's tooltip shows the shortcuts once Studio is ready", async () => {
    const { root } = await ready();
    expect(tooltip(root)).toBe("Build views in StudioCtrl'Switch focusCtrl,");
  });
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
    await vi.waitFor(() => expect(button(root, "Studio").dataset.state).toBe("ready"));
    button(root, "Studio").click();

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
    const toggle = button(root, "Studio");
    expect(tooltip(root)).toBe("Studio is starting…");
    toggle.click();
    expect(root.querySelector('[role="status"]')?.textContent).toContain("Starting Studio");

    ready.resolve({ state: "ready", shell: SHELL });
    await vi.waitFor(() => expect(frame(root)?.getAttribute("src")).toBe(SHELL));
  });

  test("the rail's icon opens and closes the panel and keeps the focus", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const toggle = button(root, "Studio");
    const panel = root.getElementById(toggle.getAttribute("aria-controls") ?? "");
    expect(tooltip(root)).toContain("Build views in Studio");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(panel?.hidden).toBe(true);
    const relaidOut = vi.fn<() => void>();
    globalThis.addEventListener("resize", relaidOut, { once: true });
    toggle.click();

    expect(panel?.hidden).toBe(false);
    expect(frame(root)?.getAttribute("src")).toBe(SHELL);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(root.activeElement).toBe(toggle);
    // The tooltip makes way for the panel's header.
    expect(toggle.dataset.pressed).toBe("");
    toggle.dispatchEvent(new Event("pointerleave"));
    expect(toggle.dataset.pressed).toBeUndefined();
    // Plots in marimo's page fit the width the panel left them.
    await vi.waitFor(() => expect(relaidOut).toHaveBeenCalled());

    toggle.click();
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(panel?.hidden).toBe(true);
  });

  test("the divider closes the panel with Enter or once it is dragged shut", async () => {
    vi.stubGlobal("innerWidth", 1360);
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const toggle = button(root, "Studio");
    const divider = root.querySelector<HTMLElement>('[role="separator"]');
    if (divider === null) {
      throw new Error("The panel has no divider");
    }
    const press = (key: string) =>
      divider.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
    toggle.click();
    // marimo's panels stay open on Escape, which its editor uses for command mode.
    press("Escape");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    press("Enter");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");

    toggle.click();
    let captured = false;
    divider.setPointerCapture = () => void (captured = true);
    divider.releasePointerCapture = () => void (captured = false);
    divider.hasPointerCapture = () => captured;
    const drag = (type: string, clientX: number) =>
      divider.dispatchEvent(new MouseEvent(type, { clientX }));
    drag("pointerdown", 840);
    drag("pointermove", 1100);
    expect(divider.getAttribute("aria-valuenow")).toBe("360");
    drag("pointermove", 1300);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(captured).toBe(false);
    toggle.click();
    expect(divider.getAttribute("aria-valuenow")).toBe("520");
  });

  test("the rail reports a failure and the panel explains it", async () => {
    start({ state: "failed", message: "view.toml names no provider" });
    const root = await shown();
    const toggle = button(root, "Studio");
    expect(tooltip(root)).toBe("Studio could not open");
    toggle.click();
    expect(root.querySelector('[role="status"]')?.textContent).toContain(
      "view.toml names no provider",
    );
    expect(frame(root)).toBeNull();
    button(root, "Close Studio").click();
    expect(root.activeElement).toBe(toggle);
  });

  test("the shell takes over the header and the dock keeps its frame for the next open", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const toggle = button(root, "Studio");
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
    expect(root.querySelector("header")?.hidden).toBe(true);
    send(DockMessages.CLOSE, "http://localhost:4999");
    send(DockMessages.CLOSE, SHELL_ORIGIN, globalThis.window);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");

    send(DockMessages.CLOSE, SHELL_ORIGIN);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(root.activeElement).toBe(toggle);
    toggle.click();
    expect(frame(root)).toBe(shell);
  });

  test("the dock closes the panel itself once the shell's document left the frame", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    const toggle = button(root, "Studio");
    toggle.click();
    // A message that arrives after its document unloaded has another source.
    const send = (type: string, document: number, source: MessageEventSource | null = null) =>
      globalThis.dispatchEvent(
        new MessageEvent("message", { data: { type, document }, origin: SHELL_ORIGIN, source }),
      );

    send(DockMessages.SHELL_READY, 1, frame(root)?.contentWindow);
    expect(root.querySelector("header")?.hidden).toBe(true);
    send(DockMessages.SHELL_LEAVING, 1);
    expect(root.querySelector("header")?.hidden).toBe(false);

    send(DockMessages.SHELL_READY, 2, frame(root)?.contentWindow);
    send(DockMessages.SHELL_READY, 3, frame(root)?.contentWindow);
    send(DockMessages.SHELL_LEAVING, 2);
    expect(root.querySelector("header")?.hidden).toBe(true);
  });

  test("reloads marimo's editor when the shell asks", async () => {
    const reload = vi.fn<() => void>();
    vi.stubGlobal("location", { reload });
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    button(root, "Studio").click();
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
    button(root, "Studio").click();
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

    expect(post).toHaveBeenCalledWith({ type: DockMessages.THEME, theme: "dark" }, SHELL_ORIGIN);

    document.body.style.setProperty("color-scheme", "light");
    await vi.waitFor(() =>
      expect(post).toHaveBeenLastCalledWith(
        { type: DockMessages.THEME, theme: "light" },
        SHELL_ORIGIN,
      ),
    );
  });
});

describe("settings", () => {
  test("the first open leaves room for the notebook beside the panel", async () => {
    vi.stubGlobal("innerWidth", 1100);
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    button(root, "Studio").click();
    expect(root.querySelector('[role="separator"]')?.getAttribute("aria-valuenow")).toBe("440");
    expect(document.documentElement.style.getPropertyValue("--marimo-studio-dock-width")).toBe(
      "calc(440px + 42px)",
    );
  });

  test("in a window too narrow for both, the panel covers the notebook until it closes", async () => {
    vi.stubGlobal("innerWidth", 900);
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    button(root, "Studio").click();
    expect(root.host).toHaveAttribute("data-covering");
    expect(root.querySelector('[role="separator"]')).not.toBeVisible();
    // marimo's page keeps its width under the panel.
    const reserved = () =>
      document.documentElement.style.getPropertyValue("--marimo-studio-dock-width");
    expect(reserved()).toBe("42px");
    button(root, "Studio").click();
    expect(root.host).not.toHaveAttribute("data-covering");
  });

  test("a window that narrows moves focus from the resize handle it hides to the rail", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    button(root, "Studio").click();
    root.querySelector<HTMLElement>('[role="separator"]')?.focus();

    vi.stubGlobal("innerWidth", 900);
    globalThis.dispatchEvent(new Event("resize"));
    expect(root.activeElement).toBe(button(root, "Studio"));
  });

  test("the panel reopens at the width the person chose", async () => {
    vi.stubGlobal("innerWidth", 1360);
    start({ state: "ready", shell: SHELL });
    let root = await shown();
    button(root, "Studio").click();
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
    button(root, "Studio").click();

    expect(frame(root)?.getAttribute("src")).toBe(SHELL);
  });
});
