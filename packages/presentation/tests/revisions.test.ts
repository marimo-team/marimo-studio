import { afterEach, assert, beforeEach, describe, it, layer, vi } from "@effect/vitest";
import * as Entry from "@marimo-studio/protocol/Entry";
import { Effect } from "effect";
import { TestClock } from "effect/testing";
import { JSDOM } from "jsdom";

import * as Revisions from "../src/Revisions.ts";
import * as ViewServer from "./view-server.ts";

/** Follow the view's revisions from `sha256:1`, recording each reload in `reloads`. */
const follow = (reloads: Array<string>) =>
  Effect.forkScoped(Revisions.follow({ loaded: "sha256:1", reload: () => reloads.push("reload") }));

layer(ViewServer.layer, { buildPerTest: true })("the revision follower", (it) => {
  it.effect("reloads once when the view publishes a revision other than the page's", () =>
    Effect.gen(function* () {
      const server = yield* ViewServer.ViewServer;
      const reloads: Array<string> = [];
      yield* follow(reloads);
      assert.isNull(yield* server.connected);
      yield* server.send(
        `event: view\ndata: ${ViewServer.view("sha256:1")}\n\n`,
        "event: ready\nid: c-1\ndata: {}\n\n",
      );
      // A reconnect shows the first connection was read to its end.
      yield* server.drop;
      yield* TestClock.adjust("250 millis");
      assert.strictEqual(yield* server.connected, "c-1");
      assert.deepStrictEqual(reloads, []);

      yield* server.send(
        "event: ready\nid: c-1\ndata: {}\n\n",
        `event: view\nid: c-2\ndata: ${ViewServer.view("sha256:2")}\n\n`,
        `event: view\nid: c-3\ndata: ${ViewServer.view("sha256:3")}\n\n`,
      );
      yield* server.drop;
      yield* TestClock.adjust("250 millis");
      yield* server.connected;
      assert.deepStrictEqual(reloads, ["reload"]);
    }),
  );

  it.effect("keeps the page while the view has no publication", () =>
    Effect.gen(function* () {
      const server = yield* ViewServer.ViewServer;
      const reloads: Array<string> = [];
      yield* follow(reloads);
      yield* server.connected;
      yield* server.send(
        `event: view\ndata: ${ViewServer.view(null)}\n\n`,
        "event: ready\nid: c-1\ndata: {}\n\n",
      );
      yield* server.drop;
      yield* TestClock.adjust("250 millis");
      yield* server.connected;
      assert.deepStrictEqual(reloads, []);
    }),
  );
});

const VIEWPORT = 100;
const resizes = new Map<Element, () => void>();

/** Calls back when a frame's `resize` changes the size of the observed body. */
class FrameResizeObserver {
  #target: Element | null = null;
  constructor(readonly callback: () => void) {}
  observe(target: Element) {
    this.#target = target;
    resizes.set(target, this.callback);
  }
  disconnect() {
    if (this.#target !== null) {
      resizes.delete(this.#target);
    }
  }
}

let opened = 0;

/**
 * Open a preview frame of one view in the shell's tab. Frames share the tab's
 * session storage, a later frame has a later time origin, and the frame
 * clamps its scroll position to its content's height. As in a browser, the
 * frame fires `scroll` once a step ends, after the page's own handlers ran.
 */
const open = () => {
  const window = new JSDOM().window.document.defaultView;
  if (window === null) {
    throw new Error("jsdom opened no window");
  }
  let height = VIEWPORT;
  let y = 0;
  let scrolled = false;
  const scrollTo = (_x: number, next: number) => {
    const clamped = Math.max(0, Math.min(next, height - VIEWPORT));
    if (clamped !== y) {
      y = clamped;
      scrolled = true;
    }
  };
  const render = () => {
    if (scrolled) {
      scrolled = false;
      window.dispatchEvent(new window.Event("scroll"));
    }
  };
  Object.defineProperties(window, {
    sessionStorage: { value: sessionStorage },
    performance: { value: { timeOrigin: (opened += 1) } },
    scrollX: { value: 0 },
    scrollY: { get: () => y },
    scrollTo: { value: scrollTo },
  });
  Revisions.previewScroll(window);
  return {
    get scrollY() {
      return y;
    },
    /** The frame's content measures `next`, as its outputs render. */
    resize(next: number) {
      height = next;
      scrollTo(0, y);
      resizes.get(window.document.body)?.();
      render();
    },
    /** The user scrolls the frame to `next` with the mouse wheel. */
    wheel(next: number) {
      window.dispatchEvent(new window.Event("wheel"));
      scrollTo(0, next);
      render();
    },
    /** The shell shows the frame. */
    show() {
      window.dispatchEvent(
        new window.MessageEvent("message", {
          source: window.parent,
          data: { type: Entry.FRAME_SHOWN },
        }),
      );
    },
    /** The frame scrolls to `next` with no input of its own, as under a cell's frame. */
    scroll(next: number) {
      scrollTo(0, next);
      render();
    },
  };
};

/** A shown frame the user scrolled to `y`. */
const scrolled = (y: number) => {
  const frame = open();
  frame.resize(2000);
  frame.wheel(y);
  return frame;
};

describe("preview scroll", () => {
  beforeEach(() => {
    sessionStorage.clear();
    resizes.clear();
    vi.stubGlobal("ResizeObserver", FrameResizeObserver);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("keeps the target for a frame that starts while another is still clamped", () => {
    scrolled(800);
    const loading = open();
    loading.resize(500);
    assert.strictEqual(loading.scrollY, 400);

    const latest = open();
    latest.resize(2000);
    assert.strictEqual(latest.scrollY, 800);
    loading.resize(2000);
    assert.strictEqual(loading.scrollY, 800);
  });

  it("follows the target however long content takes to grow past it", () => {
    vi.useFakeTimers();
    scrolled(800);
    const loading = open();
    for (const height of [100, 300, 700]) {
      loading.resize(height);
      vi.advanceTimersByTime(10_000);
    }
    assert.strictEqual(loading.scrollY, 600);
    loading.resize(1500);
    assert.strictEqual(loading.scrollY, 800);
  });

  it("follows a scroll of the shown frame while the next one loads", () => {
    const shown = scrolled(800);
    const loading = open();
    loading.resize(300);
    shown.wheel(1500);
    loading.resize(2000);
    assert.strictEqual(loading.scrollY, 1500);
  });

  it("follows a scroll of the shown frame after a hidden frame restores the position", () => {
    const shown = scrolled(800);
    const hidden = open();
    hidden.resize(2000);
    assert.strictEqual(hidden.scrollY, 800);
    shown.wheel(1500);

    // The shell discards the hidden frame and opens the next revision.
    const latest = open();
    latest.resize(2000);
    assert.strictEqual(latest.scrollY, 1500);
  });

  it("follows a scroll the shown frame's own listeners never saw", () => {
    const shown = open();
    shown.resize(2000);
    shown.show();
    shown.scroll(900);

    const latest = open();
    latest.resize(2000);
    assert.strictEqual(latest.scrollY, 900);
  });

  it("keeps restoring a frame the shell shows before it reaches the position", () => {
    scrolled(800);
    const loading = open();
    loading.resize(500);
    loading.show();
    assert.strictEqual(loading.scrollY, 400);
    loading.resize(2000);
    assert.strictEqual(loading.scrollY, 800);

    loading.scroll(1300);
    const latest = open();
    latest.resize(2000);
    assert.strictEqual(latest.scrollY, 1300);
  });

  it("stops restoring once the user scrolls the frame", () => {
    scrolled(800);
    const loading = open();
    loading.resize(500);
    loading.wheel(100);
    loading.resize(2000);
    assert.strictEqual(loading.scrollY, 100);

    const latest = open();
    latest.resize(2000);
    assert.strictEqual(latest.scrollY, 100);
  });

  it("keeps a newer frame's position when an older frame's content shrinks", () => {
    const old = scrolled(800);
    const shown = open();
    shown.resize(2000);
    shown.wheel(1200);
    old.resize(500);
    assert.strictEqual(old.scrollY, 400);

    const latest = open();
    latest.resize(2000);
    assert.strictEqual(latest.scrollY, 1200);
  });
});
