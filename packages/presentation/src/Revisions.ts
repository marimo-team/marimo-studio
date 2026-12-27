/**
 * Reload a view page when its view publishes another revision.
 *
 * The page follows its view's stream through `ViewStream` and compares the
 * `view` record's `revision` with the revision its entry document was served
 * at. The gateway already serves the new revision's files at the page's URLs,
 * so a reload shows them. A reload keeps the person's place on the page: the
 * page saves the element at the top of its viewport, and the next page holds
 * that element at the same place while its content renders.
 *
 * @module
 */
import type { Types } from "effect";

import * as Entry from "@marimo-studio/protocol/Entry";
import { Effect, Option, Schema, Stream } from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import * as ViewStream from "./ViewStream.ts";

/**
 * Hold the page's view stream until the scope closes, and call `reload` once,
 * when the view's revision is no longer `loaded`. A view without a
 * publication, or a removed view, leaves the page as it is.
 */
export const follow = Effect.fnUntraced(function* (options: {
  readonly loaded: string;
  readonly reload: () => void;
}) {
  const records = yield* (yield* ViewStream.Service).acquire;
  const changed = yield* AtomRegistry.toStream(yield* AtomRegistry.AtomRegistry, records).pipe(
    Stream.filter(AsyncResult.isSuccess),
    Stream.map((result) => result.value.view?.revision ?? null),
    Stream.filter((revision) => revision !== null && revision !== options.loaded),
    Stream.runHead,
  );
  if (Option.isSome(changed)) {
    options.reload();
  }
});

/**
 * One element on the way from `<body>` to the deepest element that spans the
 * viewport's top edge: its index among its parent's element children, its
 * tag and id, and how far the top edge sits below the element's top.
 */
const Step = Schema.Struct({
  index: Schema.Number,
  tag: Schema.String,
  id: Schema.optional(Schema.String),
  offset: Schema.Number,
});

/**
 * A person's place on a page: the elements that span the viewport's top
 * edge, outermost first, and the window's scroll offsets, which place a page
 * where none of those elements remain.
 */
const Position = Schema.Struct({ x: Schema.Number, y: Schema.Number, path: Schema.Array(Step) });
type Position = typeof Position.Type;

/**
 * A position saved for a path, with the time origin of the page that saved
 * it. A page never replaces a position that a later page saved.
 */
const Saved = Schema.fromJsonString(Schema.Struct({ ...Position.fields, page: Schema.Number }));
const decodeSaved = Schema.decodeUnknownOption(Saved);
const encodeSaved = Schema.encodeSync(Saved);

/** Where a page saves its position across a reload. */
const scrollKey = (path: string) => `marimo-studio:scroll:${path}`;

function readScroll(window: Window): typeof Saved.Type | null {
  try {
    const saved = window.sessionStorage.getItem(scrollKey(window.location.pathname));
    return Option.getOrNull(decodeSaved(saved));
  } catch {
    return null;
  }
}

function saveScroll(window: Window, position: Position): void {
  const page = window.performance.timeOrigin;
  if ((readScroll(window)?.page ?? page) > page) {
    return;
  }
  try {
    window.sessionStorage.setItem(
      scrollKey(window.location.pathname),
      encodeSaved({ ...position, page }),
    );
  } catch {
    // A browser that refuses storage reloads at the top of the page.
  }
}

/**
 * Whether `element` spans the viewport's top edge in the page's flow. A fixed
 * or sticky element stays at the edge wherever the page scrolls, so it marks
 * no place.
 */
function spansTop(window: Window, element: Element): boolean {
  const { top, bottom } = element.getBoundingClientRect();
  return (
    top <= 0 && bottom > 0 && !/^(fixed|sticky)$/.test(window.getComputedStyle(element).position)
  );
}

/** The person's place on the page in `window` now. */
function positionOf(window: Window): Position {
  const path: Array<typeof Step.Type> = [];
  let parent: Element = window.document.body;
  for (;;) {
    const index = [...parent.children].findIndex((child) => spansTop(window, child));
    const child = parent.children[index];
    if (child === undefined) {
      break;
    }
    const step: Types.Mutable<typeof Step.Type> = {
      index,
      tag: child.localName,
      offset: -child.getBoundingClientRect().top,
    };
    if (child.id !== "") {
      step.id = child.id;
    }
    path.push(step);
    parent = child;
  }
  return { x: window.scrollX, y: window.scrollY, path };
}

/**
 * The scroll offsets that bring `position` back to the viewport's top edge:
 * the same distance into the deepest element of its path that the page still
 * has, found by id, or else by index and tag, and at most that element's
 * height. A page that has none of them takes the saved offsets.
 */
function offsetsOf(window: Window, position: Position): readonly [number, number] {
  const { document } = window;
  let y = position.y;
  let parent: Element = document.body;
  for (const step of position.path) {
    const child =
      step.id === undefined ? parent.children[step.index] : document.getElementById(step.id);
    if (child === undefined || child === null || child.localName !== step.tag) {
      break;
    }
    const { top, height } = child.getBoundingClientRect();
    y = window.scrollY + top + Math.min(step.offset, height);
    parent = child;
  }
  return [position.x, y];
}

/** What a person does in a page, which only a frame on screen receives. */
const INPUT_EVENTS = ["wheel", "touchstart", "pointerdown", "keydown"] as const;

/** Whether two scroll positions are the same to the pixel. */
const near = (a: readonly [number, number], b: readonly [number, number] | null) =>
  b !== null && Math.abs(a[0] - b[0]) < 1 && Math.abs(a[1] - b[1]) < 1;

/**
 * Hold the page in `window` at `target()` while its content renders: scroll
 * there each time the page resizes, and on `place()`. The browser's scroll
 * anchoring would also move the page when content above the place renders,
 * so the hold turns it off. `moved` says whether something other than the
 * hold scrolled the page, the person or the page's own code, where a scroll
 * to the end that the page's size forces counts as the hold's.
 *
 * A chart that replaces its placeholder can empty and grow again within one
 * frame. The page then scrolls up to its shorter end, and its `scroll` event
 * arrives once the page is taller but before the resize does. So a page that
 * moved up since `place()`, measures another height, and saw no input was
 * moved by its size, and the resize puts it back.
 */
function hold(window: Window, target: () => Position | null) {
  const root = window.document.documentElement;
  root.style.overflowAnchor = "none";
  let placed: readonly [number, number] | null = null;
  let height = 0;
  let input = false;
  const place = () => {
    const position = target();
    if (position !== null) {
      window.scrollTo(...offsetsOf(window, position));
      placed = [window.scrollX, window.scrollY];
      height = root.scrollHeight;
      input = false;
    }
  };
  const observer = new ResizeObserver(place);
  observer.observe(window.document.body);
  const noteInput = () => {
    input = true;
  };
  for (const event of INPUT_EVENTS) {
    window.addEventListener(event, noteInput, { passive: true });
  }
  return {
    place,
    moved(): boolean {
      const position = target();
      if (position === null) {
        return true;
      }
      const [x, y] = offsetsOf(window, position);
      const reachable: readonly [number, number] = [
        Math.max(0, Math.min(x, root.scrollWidth - root.clientWidth)),
        Math.max(0, Math.min(y, root.scrollHeight - root.clientHeight)),
      ];
      const at: readonly [number, number] = [window.scrollX, window.scrollY];
      const resized =
        !input && placed !== null && at[1] < placed[1] && root.scrollHeight !== height;
      return !resized && !near(at, placed) && !near(at, reachable);
    },
    release(): void {
      observer.disconnect();
      for (const event of INPUT_EVENTS) {
        window.removeEventListener(event, noteInput);
      }
      root.style.removeProperty("overflow-anchor");
    },
  };
}

/**
 * Keep a page the window loads on its own at the place a reload for a new
 * revision saved, and return the function that makes that reload. The page
 * holds the place until the person scrolls it. A reload before then saves the
 * place the page still holds. The browser would restore the earlier page's
 * scroll offsets on its own, before content above the place renders, so a
 * reload for a new revision turns that off until the person scrolls.
 */
export function keepScroll(window: Window): () => void {
  let held = readScroll(window);
  try {
    window.sessionStorage.removeItem(scrollKey(window.location.pathname));
  } catch {
    // A browser that refuses storage saved no position.
  }
  if (held !== null) {
    const saved = held;
    const holder = hold(window, () => saved);
    const scrolled = () => {
      if (holder.moved()) {
        holder.release();
        held = null;
        window.history.scrollRestoration = "auto";
        window.removeEventListener("scroll", scrolled);
      }
    };
    window.addEventListener("scroll", scrolled, { passive: true });
  }
  return () => {
    saveScroll(window, held ?? positionOf(window));
    window.history.scrollRestoration = "manual";
    window.location.reload();
  };
}

/**
 * Keep a preview frame at the place the user last scrolled this view's
 * frames to. A new frame can start before its native outputs have measured
 * their height, and the user can scroll the frame on screen while the next
 * one loads, so a frame holds the place saved now, read again each time the
 * frame resizes and once more when it shows, until the user scrolls it.
 *
 * A frame saves its place once it is the frame on screen and the user
 * scrolled it. The window that frames it says the frame is on screen with
 * `Entry.FRAME_SHOWN`, and the user's input says so too: the shell keeps a
 * frame inert until it shows the frame. A page whose cells render in frames
 * of their own never sees the wheel or touch that scrolls it, so any scroll
 * the hold did not make counts as the user's. A hidden frame never saves, so
 * it never replaces the place of the frame on screen.
 */
export function previewScroll(window: Window): void {
  let phase: ScrollPhase = "restoring";
  const holder = hold(window, () => readScroll(window));
  function step(event: ScrollEvent) {
    const next = scrollPhases[phase][event];
    if (holding.has(phase) && !holding.has(next)) {
      holder.release();
    }
    if (phase === "restoring" && next === "shown-restoring") {
      holder.place();
    }
    phase = next;
  }
  for (const event of INPUT_EVENTS) {
    window.addEventListener(event, () => step("shown"), { passive: true });
  }
  window.addEventListener("pagehide", () => step("left"));
  window.addEventListener("message", (event) => {
    if (event.source === window.parent && isFrameShown(event.data)) {
      step("shown");
    }
  });
  window.addEventListener(
    "scroll",
    () => {
      if (holding.has(phase) && holder.moved()) {
        step("moved");
      }
      if (phase === "owning") {
        saveScroll(window, positionOf(window));
      }
    },
    { passive: true },
  );
}

/**
 * Where a preview frame is: holding the saved place, before the frame is the
 * one on screen (`restoring`) and after (`shown-restoring`), owning its place
 * (`owning`), or `gone`. Only `owning` saves.
 */
type ScrollPhase = "restoring" | "shown-restoring" | "owning" | "gone";
/**
 * `shown`: the frame is on screen. `moved`: something other than the hold
 * scrolled the frame. `left`: the frame's page went away.
 */
type ScrollEvent = "shown" | "moved" | "left";

const scrollPhases: Readonly<Record<ScrollPhase, Readonly<Record<ScrollEvent, ScrollPhase>>>> = {
  restoring: { shown: "shown-restoring", moved: "restoring", left: "gone" },
  "shown-restoring": { shown: "shown-restoring", moved: "owning", left: "gone" },
  owning: { shown: "owning", moved: "owning", left: "gone" },
  gone: { shown: "gone", moved: "gone", left: "gone" },
};
const holding: ReadonlySet<ScrollPhase> = new Set(["restoring", "shown-restoring"]);

/** Whether a message says that this page's frame is the one on screen in Studio's Preview. */
export const isFrameShown = Schema.is(Schema.Struct({ type: Schema.Literal(Entry.FRAME_SHOWN) }));
