/**
 * Run a value or output element's lifecycle: follow its target in the
 * notebook's state, hold the read `Lifecycle.transition` asks for until the
 * next one replaces it, and hand every other effect to the host.
 *
 * @module
 */
import type { Scope } from "effect";

import * as Notebook from "@marimo-studio/notebook/Notebook";
import { Effect, FiberHandle, Queue } from "effect";
import { AtomRegistry } from "effect/reactivity";

import type { Key, Target } from "./Target.ts";

import * as Lifecycle from "./Lifecycle.ts";
import { observe, sameKey } from "./Target.ts";

/** The effects an element performs itself: everything but reads. */
export type Visible<P> = Exclude<Lifecycle.Effect<P>, { readonly _tag: "Read" | "Cancel" }>;

/** What an element gives its driver. */
export interface Host<P> {
  /** Fold `message` into the host's state, and return the step's effects. */
  readonly fold: (message: Lifecycle.Message<P>) => ReadonlyArray<Lifecycle.Effect<P>>;
  /** Hold the answer to the read of `key` until the scope closes. */
  readonly read: (key: Key) => Effect.Effect<Lifecycle.Answer<P>, never, Scope.Scope>;
  /** Perform a step's effects other than reads. */
  readonly perform: (effects: ReadonlyArray<Visible<P>>) => Effect.Effect<void>;
}

/** The effects of a step other than reads. */
export const visible = <P>(effects: ReadonlyArray<Lifecycle.Effect<P>>): Array<Visible<P>> =>
  effects.filter(
    (effect): effect is Visible<P> => effect._tag !== "Read" && effect._tag !== "Cancel",
  );

/**
 * Fold every message `inbox` delivers through `host`, until interrupted.
 * The element holds one read at a time: a `Read` replaces the one it holds and
 * a `Cancel` lets it go. A read's answer comes back through `inbox`.
 */
export const drive = Effect.fnUntraced(function* <P>(
  inbox: Queue.Queue<Lifecycle.Message<P>>,
  host: Host<P>,
) {
  const reading = yield* FiberHandle.make<void, never>();
  while (true) {
    const effects = host.fold(yield* Queue.take(inbox));
    for (const effect of effects) {
      if (effect._tag === "Read") {
        const { read } = effect;
        yield* FiberHandle.run(
          reading,
          host.read(read.key).pipe(
            Effect.flatMap((answer) =>
              Queue.offer(inbox, Lifecycle.Message.Answered({ read, answer })),
            ),
            Effect.andThen(Effect.never),
            Effect.scoped,
          ),
        );
      } else if (effect._tag === "Cancel") {
        yield* FiberHandle.clear(reading);
      }
    }
    yield* host.perform(visible(effects));
  }
}, Effect.scoped);

/**
 * Follow the target of an element whose value reads the variable `root`, and
 * drive the element's lifecycle with each observation, until interrupted.
 * `subscribe` adds a source of observations, such as output element ownership,
 * and `override` replaces the target it observes.
 */
export const follow = Effect.fnUntraced(function* <P>(
  options: Host<P> & {
    readonly root: string;
    readonly override?: ((target: Target) => Target) | undefined;
    readonly subscribe?: ((listener: () => void) => () => void) | undefined;
  },
) {
  // The runtime can be built already and run this synchronously. Yield so
  // that no event fires before the code that inserted the element returns.
  yield* Effect.yieldNow;
  const notebook = yield* Notebook.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  const inbox = yield* Queue.unbounded<Lifecycle.Message<P>>();
  const current = () => {
    const target = observe(registry.get(notebook.state), options.root);
    return options.override?.(target) ?? target;
  };
  const observed = () => {
    Queue.offerUnsafe(inbox, Lifecycle.Message.Observed({ target: current() }));
  };
  yield* Effect.acquireRelease(
    Effect.sync(() => registry.subscribe(notebook.state, observed, { immediate: true })),
    (stop) => Effect.sync(stop),
  );
  if (options.subscribe !== undefined) {
    const subscribe = options.subscribe;
    yield* Effect.acquireRelease(
      Effect.sync(() => subscribe(observed)),
      (stop) => Effect.sync(stop),
    );
  }
  return yield* drive(inbox, {
    ...options,
    fold: (message) => {
      if (message._tag === "Answered") {
        const target = current();
        if (target.kind !== "bound" || !sameKey(target.key, message.read.key)) {
          return [];
        }
      }
      return options.fold(message);
    },
  });
}, Effect.scoped);
