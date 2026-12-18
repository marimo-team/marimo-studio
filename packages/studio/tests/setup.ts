import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vite-plus/test";

class ResizeObserverStub implements ResizeObserver {
  constructor(private readonly callback: ResizeObserverCallback) {}

  observe(target: Element): void {
    this.callback(
      [
        {
          target,
          contentRect: target.getBoundingClientRect(),
          borderBoxSize: [],
          contentBoxSize: [],
          devicePixelContentBoxSize: [],
        },
      ],
      this,
    );
  }

  disconnect(): void {}
  unobserve(): void {}
}

// jsdom implements <dialog> without its modal methods, so tests open and close
// it through the `open` attribute that a browser's showModal() and close() set.
HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) {
  this.open = true;
};
HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) {
  if (!this.open) {
    return;
  }
  this.open = false;
  this.dispatchEvent(new Event("close"));
};

// jsdom has no layout. The workspace measures as a wide window, so both
// panes show.
const measure = Element.prototype.getBoundingClientRect;
Element.prototype.getBoundingClientRect = function getBoundingClientRect(this: Element) {
  return this.classList.contains("studio-workspace")
    ? DOMRect.fromRect({ x: 0, y: 0, width: 1280, height: 760 })
    : measure.call(this);
};

// jsdom has no layout, so CodeMirror measures text ranges as empty.
Range.prototype.getClientRects ??= function getClientRects() {
  return document.createElement("div").getClientRects();
};
Range.prototype.getBoundingClientRect ??= function getBoundingClientRect() {
  return new DOMRect();
};

// jsdom has no layout, so scrolling a focused starter into view does nothing.
Element.prototype.scrollIntoView ??= function scrollIntoView() {};

// CodeMirror measures text ranges to scroll the cursor into view. jsdom has
// no layout, so every range measures empty.
Range.prototype.getClientRects ??= function getClientRects() {
  return Object.assign([], { item: () => null });
};
Range.prototype.getBoundingClientRect ??= function getBoundingClientRect() {
  return DOMRect.fromRect();
};

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: vi.fn<() => void>(),
    removeEventListener: vi.fn<() => void>(),
    addListener: vi.fn<() => void>(),
    removeListener: vi.fn<() => void>(),
    dispatchEvent: vi.fn<() => boolean>(() => false),
  }));
});

afterEach(() => {
  cleanup();
  globalThis.localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
