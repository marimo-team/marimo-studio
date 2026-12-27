/**
 * Pages with a block layout for scroll tests. jsdom lays nothing out, so a
 * page here stacks every element below the one before it: an element with
 * `data-height` measures that many pixels, and any other element measures
 * the sum of its children. As in Chromium, a change in height above the
 * element at the viewport's top edge moves the scroll offset with it, unless
 * the page sets `overflow-anchor: none` on its root.
 */
import * as Entry from "@marimo-studio/protocol/Entry";
import { JSDOM, VirtualConsole } from "jsdom";
import { vi } from "vite-plus/test";

export const VIEWPORT = 600;

const resizes = new Map<Element, () => void>();

/** Calls back when a page's `render` changes the size of the observed body. */
class PageResizeObserver {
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
 * Give the pages a test opens one tab's session storage and the resize
 * observer their `render` calls. Call it before each test.
 */
export function install(): Storage {
  resizes.clear();
  vi.stubGlobal("ResizeObserver", PageResizeObserver);
  return new JSDOM("", { url: "http://view.test/" }).window.sessionStorage;
}

/** What a test sees of a page: its element at the viewport's top edge, by `data-name`. */
export interface Place {
  readonly element: string;
  readonly offset: number;
}

/**
 * Open a page with `body` at `/` in a tab with session storage `storage`, and
 * call `start` with its window, as the runtime starts on it. A later page
 * has a later time origin. As in a browser, the page fires `scroll` once a
 * step ends, after the page's own handlers ran.
 */
export function open(storage: Storage, body: string, start: (window: Window) => void) {
  const window = new JSDOM(`<!doctype html><html><body>${body}</body></html>`, {
    url: "http://view.test/",
    virtualConsole: new VirtualConsole(),
  }).window.document.defaultView;
  if (window === null) {
    throw new Error("jsdom opened no window");
  }
  const { document } = window;
  const root = document.documentElement;
  const heightOf = (element: Element): number => {
    const height = element.getAttribute("data-height");
    return height === null
      ? [...element.children].reduce((sum, child) => sum + heightOf(child), 0)
      : Number(height);
  };
  const topOf = (element: Element): number => {
    const parent = element.parentElement;
    if (parent === null || element === document.body) {
      return 0;
    }
    let top = topOf(parent);
    for (const sibling of parent.children) {
      if (sibling === element) {
        break;
      }
      top += heightOf(sibling);
    }
    return top;
  };
  let y = 0;
  let scrolled = false;
  const max = () => Math.max(0, heightOf(document.body) - VIEWPORT);
  const scrollTo = (next: number) => {
    const clamped = Math.max(0, Math.min(Math.round(next), max()));
    if (clamped !== y) {
      y = clamped;
      scrolled = true;
    }
  };
  /** The first leaf that reaches below the top edge, which Chromium's anchoring keeps in place. */
  const anchor = () =>
    [...document.body.querySelectorAll("[data-height]")].find(
      (leaf) => leaf.children.length === 0 && topOf(leaf) + heightOf(leaf) > y,
    );
  const flush = () => {
    if (scrolled) {
      scrolled = false;
      window.dispatchEvent(new window.Event("scroll"));
    }
  };
  const named = (name: string) => {
    const element = document.querySelector(`[data-name="${name}"]`);
    if (element === null) {
      throw new Error(`no element named ${name}`);
    }
    return element;
  };
  const finalOf = (name: string) => Number(named(name).getAttribute("data-final"));
  /** Lay the page out with the element named `name` at `height`, or at its final height. */
  const layout = (name: string, height = finalOf(name)) => {
    const element = named(name);
    const kept = root.style.overflowAnchor === "none" ? undefined : anchor();
    const before = kept === undefined ? 0 : topOf(kept);
    element.setAttribute("data-height", String(height));
    element.removeAttribute("data-final");
    if (kept !== undefined && y > 0) {
      scrollTo(y + topOf(kept) - before);
    }
    scrollTo(y);
  };
  window.Element.prototype.getBoundingClientRect = function (this: Element) {
    const top = topOf(this) - y;
    const height = heightOf(this);
    return window.DOMRect.fromRect({ x: 0, y: top, width: 800, height });
  };
  Object.defineProperties(root, {
    scrollHeight: { get: () => heightOf(document.body) },
    clientHeight: { get: () => VIEWPORT },
    scrollWidth: { get: () => 800 },
    clientWidth: { get: () => 800 },
  });
  Object.defineProperties(window, {
    sessionStorage: { value: storage },
    performance: { value: { timeOrigin: (opened += 1) } },
    scrollX: { value: 0 },
    scrollY: { get: () => y },
    scrollTo: { value: (_x: number, next: number) => scrollTo(next) },
  });
  start(window);
  resizes.get(document.body)?.();
  flush();
  return {
    window,
    get scrollY() {
      return y;
    },
    /** The element at the viewport's top edge, and how far the edge sits into it. */
    get place(): Place {
      const leaf = anchor();
      return {
        element: leaf?.getAttribute("data-name") ?? "",
        offset: leaf === undefined ? 0 : y - topOf(leaf),
      };
    },
    /** Whether every element of the page measures its final height. */
    get rendered() {
      return document.querySelector("[data-final]") === null;
    },
    /**
     * The element named `name` measures `height`, as an output does once it
     * renders. Without a height it takes the one its `data-final` names.
     */
    render(name: string, height?: number) {
      layout(name, height);
      resizes.get(document.body)?.();
      flush();
    },
    /**
     * The element named `name` measures `placeholder`, then empties and
     * measures its final height, as a chart does when it draws. The browser
     * lays out the last two in one frame, which reports the scroll they force
     * before it reports the resize.
     */
    redraw(name: string, placeholder: number) {
      const final = finalOf(name);
      this.render(name, placeholder);
      layout(name, 0);
      layout(name, final);
      flush();
      resizes.get(document.body)?.();
      flush();
    },
    /** The user scrolls the page to `next` with the mouse wheel. */
    wheel(next: number) {
      window.dispatchEvent(new window.Event("wheel"));
      scrollTo(next);
      flush();
    },
    /** The user scrolls the page to `next` in the frame that lays out the element named `name`. */
    wheelDuring(next: number, name: string) {
      window.dispatchEvent(new window.Event("wheel"));
      layout(name);
      scrollTo(next);
      flush();
      resizes.get(document.body)?.();
      flush();
    },
    /** The page scrolls to `next` with no input of its own, as under a cell's frame. */
    scroll(next: number) {
      scrollTo(next);
      flush();
    },
    /** The shell shows the page's frame. */
    show() {
      window.dispatchEvent(
        new window.MessageEvent("message", {
          source: window.parent,
          data: { type: Entry.FRAME_SHOWN },
        }),
      );
    },
  };
}

export type Page = ReturnType<typeof open>;

/**
 * A view page: three cells, which render later, above forty sections. Each
 * cell starts at no height and measures `data-final` once it renders.
 */
export const article = (options: { readonly header?: number } = {}) =>
  `<main>
    <header data-name="header" data-height="${options.header ?? 100}"></header>
    <section>${CELLS.map(
      ([name, height]) => `<div data-name="${name}" data-height="0" data-final="${height}"></div>`,
    ).join("")}</section>
    ${Array.from({ length: 40 }, (_, index) => `<section data-name="s${index}" data-height="180"></section>`).join("")}
  </main>`;

/** The article's cells and the height each measures once it renders. */
export const CELLS = [
  ["threshold", 28],
  ["summary", 28],
  ["table", 536],
] as const;

/** Render each of the article's cells, in page order. */
export const renderCells = (page: Page) => {
  for (const [name] of CELLS) {
    page.render(name);
  }
};
