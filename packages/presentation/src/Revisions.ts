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

const Position = Schema.fromJsonString(Schema.Tuple([Schema.Number, Schema.Number]));
const decodePosition = Schema.decodeUnknownOption(Position);
const encodePosition = Schema.encodeSync(Position);

/** Where a page saves its scroll position across a reload. */
const scrollKey = (path: string) => `marimo-studio:scroll:${path}`;

function saveScroll(window: Window): void {
  try {
    window.sessionStorage.setItem(
      scrollKey(window.location.pathname),
      encodePosition([window.scrollX, window.scrollY]),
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
  try {
    const key = scrollKey(window.location.pathname);
    const saved = window.sessionStorage.getItem(key);
    window.sessionStorage.removeItem(key);
    return saved === null ? null : Option.getOrNull(decodePosition(saved));
  } catch {
    return null;
  }
}

/** A new preview can start before its native outputs have measured their height. */
export function previewScroll(window: Window): void {
  const position = takeScroll(window);
  window.addEventListener("scroll", () => saveScroll(window), { passive: true });
  if (position === null) {
    return;
  }
  const controller = new AbortController();
  const observer = new ResizeObserver(() => {
    window.scrollTo(...position);
    if (window.scrollX === position[0] && window.scrollY === position[1]) {
      stop();
    }
  });
  const timer = window.setTimeout(stop, 5000);
  function stop() {
    window.clearTimeout(timer);
    observer.disconnect();
    controller.abort();
  }
  for (const event of ["wheel", "touchstart", "pointerdown", "keydown", "pagehide"]) {
    window.addEventListener(event, stop, { passive: true, signal: controller.signal });
  }
  observer.observe(window.document.body);
}
