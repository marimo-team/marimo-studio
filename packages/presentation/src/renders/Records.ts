/**
 * Where a page's render elements learn the `Render` record of each render its
 * view declares.
 *
 * A served view's page reads them from its view stream, which carries one
 * `render` event per render and a new one on every change. The gateway
 * renders the view's renders while the stream is open, so the elements hold the
 * page's `ViewStream` from the first element's connection until the last one
 * leaves. The renders of recorded notebooks were made with the recordings,
 * one for each combination of their states, and the page reads the ones that
 * match the states it shows from their index.
 *
 * @module
 */
import type { ManagedRuntime } from "effect";

import * as Render from "@marimo-studio/protocol/Render";
import { Effect, Fiber, Schema, Stream } from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import * as ViewStream from "../ViewStream.ts";

/** The records of a view's renders at one moment. */
export interface Snapshot {
  /** Whether the records are complete: the stream passed its snapshot. */
  readonly ready: boolean;
  /** Each render's record, by its source, such as `main.typ`. */
  readonly renders: ReadonlyMap<string, Render.Render>;
  /** The URL a record's file URLs resolve against. */
  readonly base: URL;
}

/** A source of render records that elements subscribe to. */
export interface Records {
  /** Call `listener` now and with each new snapshot. Returns the unsubscribe. */
  subscribe(listener: (snapshot: Snapshot) => void): () => void;
}

/** Fan one changing snapshot out to listeners, starting `open` for the first. */
function shared(
  initial: Snapshot,
  open: (publish: (next: Snapshot) => void) => () => void,
): Records {
  let current = initial;
  let close: (() => void) | null = null;
  const listeners = new Set<(snapshot: Snapshot) => void>();
  const publish = (next: Snapshot) => {
    current = next;
    for (const listener of Array.from(listeners)) {
      listener(next);
    }
  };
  return {
    subscribe: (listener) => {
      listeners.add(listener);
      if (close === null) {
        close = open(publish);
      }
      listener(current);
      return () => {
        listeners.delete(listener);
        if (listeners.size === 0 && close !== null) {
          const stop = close;
          close = null;
          current = initial;
          stop();
        }
      };
    },
  };
}

/** The records of the view stream that `runtime` holds, with file URLs below `root`. */
export function live(
  root: URL,
  runtime: ManagedRuntime.ManagedRuntime<ViewStream.Service | AtomRegistry.AtomRegistry, never>,
): Records {
  const initial: Snapshot = { ready: false, renders: new Map(), base: root };
  return shared(initial, (publish) => {
    const follow = Effect.gen(function* () {
      const records = yield* (yield* ViewStream.Service).acquire;
      yield* AtomRegistry.toStream(yield* AtomRegistry.AtomRegistry, records).pipe(
        Stream.runForEach((result) =>
          Effect.sync(() => {
            if (AsyncResult.isSuccess(result)) {
              publish({ ready: true, renders: result.value.renders, base: root });
            }
          }),
        ),
      );
    });
    const fiber = runtime.runFork(Effect.scoped(follow));
    return () => void runtime.runFork(Fiber.interrupt(fiber));
  });
}

/**
 * The records of `parts` together, which render different files: the page's
 * view stream, and the renders made with its recordings. They are ready once
 * every part is. File URLs resolve against `base`.
 */
export function merged(parts: ReadonlyArray<Records>, base: URL): Records {
  const initial: Snapshot = { ready: false, renders: new Map(), base };
  return shared(initial, (publish) => {
    const current: Array<Snapshot> = parts.map(() => initial);
    const releases = parts.map((part, index) =>
      part.subscribe((snapshot) => {
        current[index] = snapshot;
        publish({
          ready: current.every(({ ready }) => ready),
          renders: new Map(current.flatMap(({ renders }) => [...renders])),
          base,
        });
      }),
    );
    return () => {
      for (const release of releases) {
        release();
      }
    };
  });
}

/** A recording's states: the one the page shows, and each switch to another. */
export interface RecordedStates {
  readonly shown: () => { readonly id: string };
  readonly subscribe: (listener: () => void) => () => void;
}

const decodeIndex = Schema.decodeUnknownPromise(Render.RecordedRenders);

/**
 * The renders made with the recordings of a page's notebooks, in the states
 * those notebooks show, from the index below `root`. A switch to another
 * state publishes its records in the same step.
 */
export function recorded(
  root: URL,
  notebooks: ReadonlyMap<string | null, Promise<RecordedStates>>,
): Records {
  const initial: Snapshot = { ready: false, renders: new Map(), base: root };
  return shared(initial, (publish) => {
    const stops: Array<() => void> = [];
    let open = true;
    const readIndex = async () => {
      const response = await fetch(new URL(Render.RECORDED_RENDERS, root));
      if (!response.ok) {
        throw new Error(`The index of recorded renders answered ${response.status}.`);
      }
      return decodeIndex(await response.json());
    };
    const load = async () => {
      const [index, ...loaded] = await Promise.all([
        readIndex(),
        ...Array.from(notebooks, async ([name, page]) => [name, await page] as const),
      ]);
      const pages = new Map(loaded);
      const show = () => {
        const renders = new Map<string, Render.Render>();
        for (const { source, sources, entries } of index.renders) {
          const states = sources.map((name) => pages.get(name)?.shown().id);
          const entry = entries.find((item) =>
            item.states.every((state, position) => state === states[position]),
          );
          const record = entry === undefined ? undefined : index.records[entry.record];
          if (record !== undefined) {
            renders.set(source, record);
          }
        }
        publish({ ready: true, renders, base: root });
      };
      if (open) {
        stops.push(...Array.from(pages.values(), (page) => page.subscribe(show)));
        show();
      }
    };
    // Recordings that cannot be read leave every render unknown.
    load().catch(() => open && publish({ ready: true, renders: new Map(), base: root }));
    return () => {
      open = false;
      for (const stop of stops) {
        stop();
      }
    };
  });
}
