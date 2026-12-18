/**
 * Where a page's render hosts learn the `Render` record of each render its
 * view declares.
 *
 * A served view's page reads them from its view stream, which carries one
 * `render` event per render and a new one on every change. The gateway
 * renders the view's renders while the stream is open, so the hosts hold the
 * page's `ViewStream` from the first host's connection until the last one
 * leaves. An exported view's page reads the records of the recorded
 * state it shows, which the export took once every render rendered that
 * state.
 *
 * @module
 */
import type * as Render from "@marimo-studio/protocol/Render";
import type { ManagedRuntime } from "effect";

import { Effect, Fiber, Stream } from "effect";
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

/** A source of render records that hosts subscribe to. */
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

/** A recording's states: the one the page shows, and each switch to another. */
export interface RecordedStates {
  readonly shown: () => { readonly state: { readonly renders: ReadonlyArray<Render.Render> } };
  readonly subscribe: (
    listener: (shown: {
      readonly state: { readonly renders: ReadonlyArray<Render.Render> };
    }) => void,
  ) => () => void;
}

const byRender = (renders: ReadonlyArray<Render.Render>) =>
  new Map(renders.map((render) => [render.source, render] as const));

/**
 * The records of the state an exported view's page shows, from `states`,
 * with file URLs below `base`. A switch to another state publishes its
 * records in the same step.
 */
export function recorded(states: Promise<RecordedStates>, base: URL): Records {
  const initial: Snapshot = { ready: false, renders: new Map(), base };
  return shared(initial, (publish) => {
    let stop: (() => void) | null = null;
    let open = true;
    void states.then(
      (loaded) => {
        if (!open) {
          return;
        }
        publish({ ready: true, renders: byRender(loaded.shown().state.renders), base });
        stop = loaded.subscribe((shown) =>
          publish({ ready: true, renders: byRender(shown.state.renders), base }),
        );
      },
      // A recording that cannot be read leaves every render unknown.
      () => open && publish({ ready: true, renders: new Map(), base }),
    );
    return () => {
      open = false;
      stop?.();
    };
  });
}
