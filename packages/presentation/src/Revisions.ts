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
 * stops when it reaches the position or the user scrolls it, and saves its
 * own scroll position from then on.
 */
export function previewScroll(window: Window): void {
  const restoring = new AbortController();
  window.addEventListener(
    "scroll",
    () => {
      if (restoring.signal.aborted) {
        saveScroll(window);
      }
    },
    { passive: true },
  );
  if (readScroll(window) === null) {
    restoring.abort();
    return;
  }
  const observer = new ResizeObserver(() => {
    const target = readScroll(window);
    if (target !== null) {
      window.scrollTo(target.x, target.y);
    }
    if (target === null || (window.scrollX === target.x && window.scrollY === target.y)) {
      stop();
    }
  });
  function stop() {
    observer.disconnect();
    restoring.abort();
  }
  for (const event of ["wheel", "touchstart", "pointerdown", "keydown", "pagehide"]) {
    window.addEventListener(event, stop, { passive: true, signal: restoring.signal });
  }
  observer.observe(window.document.body);
}
