import type { MockInstance } from "vite-plus/test";

import { afterEach, beforeEach, describe, expect, test, vi } from "vite-plus/test";

import * as Dock from "../src/Dock.ts";
import * as DockMessages from "../src/DockMessages.ts";

const SHELL = "http://localhost:4100/open#key=shell-1";
const SHELL_ORIGIN = "http://localhost:4100";

let stop: (() => void) | undefined;
let answers: Array<Dock.Answer> = [];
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
      return new Response(JSON.stringify(answer), {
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
const start = (...script: Array<Dock.Answer>) => {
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

  test("keeps asking while Studio starts", async () => {
    start({ state: "starting" }, { state: "ready", shell: SHELL });
    const root = await shown();
    await vi.waitFor(() => expect(requests).toHaveLength(2));

    expect(requests[1]?.url).toBe("/_studio/dock?wait=20");
    await vi.waitFor(() => expect(button(root, "Open Studio").dataset.state).toBe("ready"));
  });

  test("the Studio mark opens the shell beside marimo's page and Escape closes it", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    await vi.waitFor(() => expect(button(root, "Open Studio").dataset.state).toBe("ready"));
    button(root, "Open Studio").click();

    expect(frame(root)?.getAttribute("src")).toBe(SHELL);
    expect(button(root, "Close Studio").getAttribute("aria-expanded")).toBe("true");
    expect(document.documentElement.dataset.marimoStudioDock).toBe("");
    expect(document.documentElement.style.getPropertyValue("--marimo-studio-dock-width")).toBe(
      "520px",
    );

    button(root, "Close Studio").dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true, composed: true }),
    );
    expect(document.documentElement.dataset.marimoStudioDock).toBeUndefined();
    expect(button(root, "Open Studio").getAttribute("aria-expanded")).toBe("false");
  });

  test("a Studio that could not open says why in the panel", async () => {
    start({ state: "failed", message: "view.toml names no provider" });
    const root = await shown();
    button(root, "Open Studio").click();

    expect(root.querySelector('[role="status"]')?.textContent).toContain(
      "view.toml names no provider",
    );
    expect(frame(root)).toBeNull();
  });
});

describe("add view", () => {
  const shellSays = (
    root: ShadowRoot,
    data: typeof DockMessages.ShellReady.Type | typeof DockMessages.NewViewOpened.Type,
    origin = SHELL_ORIGIN,
  ) => {
    const window = frame(root)?.contentWindow;
    globalThis.dispatchEvent(new MessageEvent("message", { data, origin, source: window }));
  };

  const addRequests = (post: MockInstance<Window["postMessage"]>) =>
    post.mock.calls.filter(([data]) => data.type === DockMessages.ADD_VIEW).length;

  test("asks the shell for its New view dialog once the shell is ready", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    await vi.waitFor(() => expect(button(root, "Open Studio").dataset.state).toBe("ready"));
    button(root, "Add view").click();
    const window = frame(root)?.contentWindow;
    if (!window) {
      throw new Error("The panel has no shell");
    }
    const post = vi.spyOn(window, "postMessage");

    expect(post).not.toHaveBeenCalled();
    shellSays(root, { type: DockMessages.SHELL_READY });
    expect(post).toHaveBeenCalledWith({ type: DockMessages.ADD_VIEW }, SHELL_ORIGIN);
    shellSays(root, { type: DockMessages.NEW_VIEW_OPENED });

    shellSays(root, { type: DockMessages.SHELL_READY });
    button(root, "Add view").click();
    expect(addRequests(post)).toBe(2);
  });

  test("asks a reloaded shell again until a shell opens its New view dialog", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    await vi.waitFor(() => expect(button(root, "Open Studio").dataset.state).toBe("ready"));
    button(root, "Open Studio").click();
    const window = frame(root)?.contentWindow;
    if (!window) {
      throw new Error("The panel has no shell");
    }
    shellSays(root, { type: DockMessages.SHELL_READY });
    const post = vi.spyOn(window, "postMessage");

    // The shell's frame reloads, and the new document has not said it is
    // ready when the person adds a view, so that request reaches no one.
    button(root, "Add view").click();
    const lost = addRequests(post);
    shellSays(root, { type: DockMessages.SHELL_READY });
    expect(addRequests(post)).toBe(lost + 1);

    shellSays(root, { type: DockMessages.NEW_VIEW_OPENED });
    shellSays(root, { type: DockMessages.SHELL_READY });
    expect(addRequests(post)).toBe(lost + 1);
  });

  test("ignores a message from another origin or window", async () => {
    start({ state: "ready", shell: SHELL });
    const root = await shown();
    await vi.waitFor(() => expect(button(root, "Open Studio").dataset.state).toBe("ready"));
    button(root, "Add view").click();
    const window = frame(root)?.contentWindow;
    if (!window) {
      throw new Error("The panel has no shell");
    }
    const post = vi.spyOn(window, "postMessage");

    shellSays(root, { type: DockMessages.SHELL_READY }, "http://localhost:4999");
    globalThis.dispatchEvent(
      new MessageEvent("message", {
        data: { type: DockMessages.SHELL_READY },
        origin: SHELL_ORIGIN,
        source: globalThis.window,
      }),
    );

    expect(post).not.toHaveBeenCalled();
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
    await vi.waitFor(() => expect(button(root, "Open Studio").dataset.state).toBe("ready"));
    button(root, "Open Studio").click();
    const window = frame(root)?.contentWindow;
    if (!window) {
      throw new Error("The panel has no shell");
    }
    const post = vi.spyOn(window, "postMessage");
    globalThis.dispatchEvent(
      new MessageEvent("message", {
        data: { type: DockMessages.SHELL_READY },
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
  test("the panel reopens at the width the person chose", async () => {
    start({ state: "ready", shell: SHELL });
    let root = await shown();
    await vi.waitFor(() => expect(button(root, "Open Studio").dataset.state).toBe("ready"));
    button(root, "Open Studio").click();
    const resize = root.querySelector<HTMLElement>('[role="separator"]');
    resize?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
    expect(resize?.getAttribute("aria-valuenow")).toBe("544");
    stop?.();

    start({ state: "ready", shell: SHELL });
    root = await shown();
    await vi.waitFor(() => expect(frame(root)?.getAttribute("src")).toBe(SHELL));
    expect(document.documentElement.style.getPropertyValue("--marimo-studio-dock-width")).toBe(
      "544px",
    );
  });

  test("leaves marimo's page this much room at least", () => {
    expect(Dock.panelWidth(2000, 1024)).toBe(664);
    expect(Dock.panelWidth(100, 1024)).toBe(360);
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
    await vi.waitFor(() => expect(button(root, "Open Studio").dataset.state).toBe("ready"));
    button(root, "Open Studio").click();

    expect(frame(root)?.getAttribute("src")).toBe(SHELL);
  });
});
