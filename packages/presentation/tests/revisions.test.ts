import { afterEach, assert, beforeEach, describe, it, layer, vi } from "@effect/vitest";
import * as Entry from "@marimo-studio/protocol/Entry";
import { Effect } from "effect";
import { TestClock } from "effect/testing";
import { JSDOM } from "jsdom";

import * as Revisions from "../src/Revisions.ts";
import * as ScrollPage from "./scroll-page.ts";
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

describe("a person's place across revisions", () => {
  let storage: Storage;
  beforeEach(() => {
    storage = ScrollPage.install();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const preview = (body = ScrollPage.article()) =>
    ScrollPage.open(storage, body, Revisions.previewScroll);

  /** The frame on screen, rendered, where the user scrolled down and then part of the way up. */
  const readPreview = () => {
    const shown = preview();
    ScrollPage.renderCells(shown);
    shown.show();
    shown.wheel(1800);
    shown.wheel(900);
    return shown;
  };

  it("holds the section a preview showed while the cells above it render", () => {
    const left = readPreview();
    const next = preview();
    next.show();
    ScrollPage.renderCells(next);
    assert.deepStrictEqual(next.place, left.place);
    assert.strictEqual(next.scrollY, left.scrollY);
  });

  it("holds the section while the cells of a hidden replacement render", () => {
    const left = readPreview();
    const next = preview();
    ScrollPage.renderCells(next);
    next.show();
    assert.deepStrictEqual(next.place, left.place);
  });

  it("keeps the section at the top when the next revision adds content above it", () => {
    const left = readPreview();
    const next = preview(ScrollPage.article({ header: 400 }));
    next.show();
    ScrollPage.renderCells(next);
    assert.deepStrictEqual(next.place, left.place);
    assert.strictEqual(next.scrollY, left.scrollY + 300);
  });

  it("finds the element by its id when the next revision inserts elements before it", () => {
    const sections = (names: ReadonlyArray<string>) =>
      `<main>${names.map((name) => `<section id="${name}" data-name="${name}" data-height="180"></section>`).join("")}</main>`;
    const names = Array.from({ length: 20 }, (_, index) => `s${index}`);
    const shown = preview(sections(names));
    shown.show();
    shown.wheel(1850);
    const next = preview(sections(["new-a", "new-b", ...names]));
    next.show();
    assert.deepStrictEqual(next.place, { element: "s10", offset: 50 });
  });

  it("goes to the end of the nearest remaining ancestor when the element is gone", () => {
    const sections = (paragraphs: (section: number) => number) =>
      `<main>${Array.from(
        { length: 10 },
        (_, section) =>
          `<section>${Array.from(
            { length: paragraphs(section) },
            (_, paragraph) => `<p data-name="s${section}p${paragraph}" data-height="60"></p>`,
          ).join("")}</section>`,
      ).join("")}</main>`;
    const shown = preview(sections(() => 4));
    shown.show();
    shown.wheel(5 * 240 + 3 * 60 + 10);
    assert.deepStrictEqual(shown.place, { element: "s5p3", offset: 10 });
    const next = preview(sections((section) => (section === 5 ? 2 : 4)));
    next.show();
    assert.deepStrictEqual(next.place, { element: "s6p0", offset: 0 });
  });

  it("hands the shown frame its place once something other than the hold scrolls it", () => {
    readPreview();
    const next = preview();
    next.show();
    next.render("threshold");
    next.scroll(3000);
    const chosen = next.place;
    next.render("summary");
    next.render("table");
    assert.deepStrictEqual(next.place, chosen);

    const latest = preview();
    latest.show();
    ScrollPage.renderCells(latest);
    assert.deepStrictEqual(latest.place, chosen);
  });

  it("holds the end of the page while a cell empties and draws in one frame", () => {
    const left = readPreview();
    left.wheel(9000);
    const next = preview();
    next.show();
    next.redraw("table", 200);
    next.render("threshold");
    next.render("summary");
    assert.deepStrictEqual(next.place, left.place);
    assert.strictEqual(next.scrollY, left.scrollY);
  });

  it("hands the shown frame its place when the user scrolls up as a cell renders", () => {
    readPreview().wheel(9000);
    const next = preview();
    next.show();
    next.wheelDuring(3000, "table");
    assert.strictEqual(next.scrollY, 3000);
    const chosen = next.place;
    next.render("threshold");
    assert.deepStrictEqual(next.place, chosen);
  });

  it("keeps holding the place when the user's wheel scrolls nothing in a frame not yet laid out", () => {
    const text = (final: string) =>
      `<main><section data-name="text" data-height="0" ${final}></section></main>`;
    const shown = preview(text('data-final="7000"'));
    shown.render("text");
    shown.show();
    shown.wheel(3000);
    const next = preview(text('data-final="7000"'));
    next.show();
    next.wheel(300);
    next.render("text");
    assert.deepStrictEqual(next.place, { element: "text", offset: 3000 });
  });

  /** Open the page at `/` on its own, as a tab does, keeping the reload it makes. */
  const standalone = () => {
    let reload = () => {};
    const page = ScrollPage.open(storage, ScrollPage.article(), (window) => {
      reload = Revisions.keepScroll(window);
    });
    return { page, reload: () => reload() };
  };

  it("holds the section a reloaded page showed while the cells above it render", () => {
    const first = standalone();
    ScrollPage.renderCells(first.page);
    first.page.wheel(1800);
    first.page.wheel(900);
    first.reload();

    const second = standalone();
    ScrollPage.renderCells(second.page);
    assert.deepStrictEqual(second.page.place, first.page.place);
    assert.strictEqual(second.page.scrollY, first.page.scrollY);
  });

  it("saves the place a reloaded page still holds when it reloads again", () => {
    const first = standalone();
    ScrollPage.renderCells(first.page);
    first.page.wheel(400);
    assert.deepStrictEqual(first.page.place, { element: "table", offset: 244 });
    first.reload();

    const second = standalone();
    second.reload();
    const third = standalone();
    ScrollPage.renderCells(third.page);
    assert.deepStrictEqual(third.page.place, { element: "table", offset: 244 });
  });
});
