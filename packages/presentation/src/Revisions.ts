/**
 * Reload a view page when its view publishes another revision.
 *
 * The page follows its view's stream through `ViewStream` and compares the
 * `view` record's `revision` with the revision its entry document was served
 * at. The gateway already serves the new revision's files at the page's URLs,
 * so a reload shows them. A reload keeps the window's scroll position: the
 * page saves it under its path before it reloads, and the next page scrolls
 * there once it is ready.
 *
 * @module
 */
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
 * A scroll position saved for a path, with the time origin of the page that
 * saved it. A page never replaces a position that a later page saved.
 */
const Saved = Schema.fromJsonString(
  Schema.Struct({ x: Schema.Number, y: Schema.Number, page: Schema.Number }),
);
const decodeSaved = Schema.decodeUnknownOption(Saved);
const encodeSaved = Schema.encodeSync(Saved);

/** Where a page saves its scroll position across a reload. */
const scrollKey = (path: string) => `marimo-studio:scroll:${path}`;

function readScroll(window: Window): typeof Saved.Type | null {
  try {
    const saved = window.sessionStorage.getItem(scrollKey(window.location.pathname));
    return Option.getOrNull(decodeSaved(saved));
  } catch {
    return null;
  }
}

function saveScroll(window: Window): void {
  const page = window.performance.timeOrigin;
  if ((readScroll(window)?.page ?? page) > page) {
    return;
  }
  try {
    window.sessionStorage.setItem(
      scrollKey(window.location.pathname),
      encodeSaved({ x: window.scrollX, y: window.scrollY, page }),
    );
  } catch {
    // A browser that refuses storage reloads at the top of the page.
  }
}

export function reloadKeepingScroll(window: Window): void {
  saveScroll(window);
  window.location.reload();
}

/** What a person does to scroll a page. */
const INPUT_EVENTS = ["wheel", "touchstart", "pointerdown", "keydown"] as const;

/**
 * Keep a reloaded page at `target` while its content renders, until the
 * person acts in it. The browser's scroll anchoring would move the position
 * by the height that content above it gains, so the page turns anchoring off.
 * Content can also shrink below the position and grow again, so the page
 * scrolls to `target` each time its content resizes.
 */
export function followRestoredPosition(window: Window, target: readonly [number, number]): void {
  const root = window.document.documentElement;
  root.style.overflowAnchor = "none";
  const observer = new ResizeObserver(() => window.scrollTo(...target));
  const release = () => {
    observer.disconnect();
    root.style.removeProperty("overflow-anchor");
    for (const event of [...INPUT_EVENTS, "pagehide"]) {
      window.removeEventListener(event, release);
    }
  };
  for (const event of [...INPUT_EVENTS, "pagehide"]) {
    window.addEventListener(event, release, { passive: true });
  }
  observer.observe(window.document.body);
}

/** The scroll position a reload saved for the page at `path`, which this takes. */
export function takeScroll(window: Window): readonly [number, number] | null {
  const saved = readScroll(window);
  try {
    window.sessionStorage.removeItem(scrollKey(window.location.pathname));
  } catch {
    // A browser that refuses storage saved no position.
  }
  return saved === null ? null : [saved.x, saved.y];
}

/**
 * Keep a preview frame at the position the user last scrolled this view's
 * frames to. A new frame can start before its native outputs have measured
 * their height, and the shell can start the next frame before this one
 * reaches the position. So the frame scrolls to the saved position each time
 * its content resizes, and leaves that position saved for the next frame. It
 * stops when it reaches the position or the user scrolls it.
 *
 * A frame saves its scroll position once it is the frame on screen: the
 * window that frames it says so with `Entry.FRAME_SHOWN`, or the user acts
 * in it. The shell keeps a frame inert until it shows the frame, so a hidden
 * frame receives neither. A page whose cells render in frames of their own
 * never sees the wheel or touch that scrolls it, which is why the shell's
 * message counts. Scrolls a frame makes while it restores save nothing, so a
 * hidden frame never replaces the position of the frame on screen.
 */
export function previewScroll(window: Window): void {
  let phase: ScrollPhase = readScroll(window) === null ? "resting" : "restoring";
  const observer = new ResizeObserver(() => {
    const target = readScroll(window);
    if (target !== null) {
      window.scrollTo(target.x, target.y);
    }
    if (target === null || (window.scrollX === target.x && window.scrollY === target.y)) {
      step("reached");
    }
  });
  function step(event: ScrollEvent) {
    const next = scrollPhases[phase][event];
    if (restoringPhases.has(phase) && !restoringPhases.has(next)) {
      observer.disconnect();
    }
    phase = next;
  }
  for (const event of INPUT_EVENTS) {
    window.addEventListener(event, () => step("input"), { passive: true });
  }
  window.addEventListener("pagehide", () => step("reached"));
  window.addEventListener("message", (event) => {
    if (event.source === window.parent && isFrameShown(event.data)) {
      step("shown");
    }
  });
  window.addEventListener(
    "scroll",
    () => {
      if (phase === "owning") {
        saveScroll(window);
      }
    },
    { passive: true },
  );
  if (phase === "restoring") {
    observer.observe(window.document.body);
  }
}

/**
 * Where a preview frame is: scrolling to the saved position (`restoring`),
 * or done with it (`resting`), each before and after the frame is the one on
 * screen. Only `owning`, a shown frame that has stopped restoring, saves.
 */
type ScrollPhase = "restoring" | "shown-restoring" | "resting" | "owning";
type ScrollEvent = "reached" | "shown" | "input";

const scrollPhases: Readonly<Record<ScrollPhase, Readonly<Record<ScrollEvent, ScrollPhase>>>> = {
  restoring: { reached: "resting", shown: "shown-restoring", input: "owning" },
  "shown-restoring": { reached: "owning", shown: "shown-restoring", input: "owning" },
  resting: { reached: "resting", shown: "owning", input: "owning" },
  owning: { reached: "owning", shown: "owning", input: "owning" },
};
const restoringPhases: ReadonlySet<ScrollPhase> = new Set(["restoring", "shown-restoring"]);

const isFrameShown = Schema.is(Schema.Struct({ type: Schema.Literal(Entry.FRAME_SHOWN) }));
