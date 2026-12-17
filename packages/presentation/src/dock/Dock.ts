/**
 * The page's Lens dock: the notebook's
 * [Lens](https://github.com/marimo-team/marimo-lens), mounted beside the
 * page's content while the notebook lists `studio.lens.read`, so selections
 * made on the page reach the same Lens as selections made in the notebook.
 *
 * `follow` runs the dock's lifecycle for one notebook connection. It turns
 * the notebook stream into `Lifecycle` messages, reads the dock with
 * `Notebook.readLens`, and mounts it with the page's `OutputRenderer` into an
 * element of its own at the end of `parent`, outside `#app-shell`. Lens
 * draws its dock fixed in the viewport, and the element is fixed with no
 * height, so the page keeps its layout.
 *
 * @module
 */
import type * as State from "@marimo-studio/notebook/State";
import type { LensDock } from "@marimo-studio/protocol/experimental/Lens";

import * as Notebook from "@marimo-studio/notebook/Notebook";
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import * as Operations from "@marimo-studio/protocol/Operations";
import { Effect, Exit, FiberHandle, PubSub, Queue, Scope } from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import * as Lifecycle from "./Lifecycle.ts";

/** Marks the element that holds the dock. */
export const DOCK_ATTRIBUTE = "data-marimo-studio-lens-dock";

const readyRuntime = (state: State.State | null): string | null =>
  state?.runtime?.state.status === "ready" ? state.runtime.id : null;

const answerOf = (exit: Exit.Exit<typeof LensDock.Type, unknown>): Lifecycle.Answer => {
  if (Exit.isFailure(exit)) {
    return Lifecycle.Answer.Failed();
  }
  const { runtime_id: runtimeId, media, installed } = exit.value;
  return media === null
    ? Lifecycle.Answer.Missing({ installed })
    : Lifecycle.Answer.Dock({ runtimeId, media });
};

/** A message for the lifecycle, and for an answer, the number of the read it answers. */
interface Input {
  readonly message: Lifecycle.Message;
  readonly read: number | null;
}

/** Run the Lens dock of the connection's notebook in `parent`, until interrupted. */
export const follow = Effect.fnUntraced(function* (parent: HTMLElement) {
  const notebook = yield* Notebook.Service;
  const renderer = yield* OutputRenderer.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  const owner = yield* Effect.scope;
  const inbox = yield* Queue.unbounded<Input>();

  const reader = yield* FiberHandle.make<void, never>();
  let state = Lifecycle.initial;
  // The number of the latest read. An answer to an earlier one is dropped.
  let latest = 0;
  let mounted: {
    readonly scope: Scope.Closeable;
    readonly mount: OutputRenderer.Mount;
  } | null = null;

  const current = () => {
    const result = registry.get(notebook.state);
    return AsyncResult.isSuccess(result) ? result.value : null;
  };
  const post = (message: Lifecycle.Message) => Queue.offerUnsafe(inbox, { message, read: null });
  const postReady = () => {
    const value = current();
    if (value === null || value.notebook === null) {
      return;
    }
    post(
      Lifecycle.Message.Ready({
        offered: value.notebook.operations.includes(Operations.LensRead),
        runtimeId: readyRuntime(value),
      }),
    );
  };

  const stopReading = Effect.suspend(() => {
    latest += 1;
    return FiberHandle.clear(reader);
  });

  const perform = (effect: Lifecycle.Effect): Effect.Effect<void> => {
    switch (effect._tag) {
      case "Read":
        return Effect.gen(function* () {
          yield* stopReading;
          const read = latest;
          yield* FiberHandle.run(
            reader,
            Effect.flatMap(Effect.exit(notebook.readLens), (exit) =>
              Queue.offer(inbox, {
                message: Lifecycle.Message.Answered({ answer: answerOf(exit) }),
                read,
              }),
            ).pipe(Effect.asVoid),
          );
        });
      case "Cancel":
        return stopReading;
      case "Mount":
        return Effect.gen(function* () {
          const element = document.createElement("div");
          element.setAttribute(DOCK_ATTRIBUTE, "");
          element.style.setProperty("position", "fixed");
          element.style.setProperty("inset", "auto 0 0 0");
          element.style.setProperty("height", "0");
          const scope = yield* Scope.fork(owner);
          yield* Scope.addFinalizer(
            scope,
            Effect.sync(() => element.remove()),
          );
          parent.append(element);
          const mount = yield* renderer.mount(element, effect.media).pipe(Scope.provide(scope));
          mounted = { scope, mount };
        });
      case "Replace":
        return mounted === null ? Effect.void : mounted.mount.replace(effect.media);
      case "Unmount":
        return Effect.suspend(() => {
          const closing = mounted;
          mounted = null;
          return closing === null ? Effect.void : Scope.close(closing.scope, Exit.void);
        });
    }
  };

  // Subscribe before reading the notebook's state, so no event falls between them.
  const applied = yield* notebook.subscribe;
  postReady();
  yield* Effect.forkScoped(
    Effect.forever(
      Effect.flatMap(PubSub.take(applied), (taken) =>
        Effect.sync(() => {
          // The `ready` that ends the next opening reads the runtime again.
          if (taken.kind === "restarted" || "_tag" in taken.event) {
            return;
          }
          const { event, ready } = taken;
          if (event.event === "ready") {
            return postReady();
          }
          if (!ready) {
            return;
          }
          if (event.event === "runtime" || event.event === "runtime.removed") {
            post(Lifecycle.Message.Runtime({ runtimeId: readyRuntime(current()) }));
          } else if (event.event === "run" && event.data.run.state.status === "completed") {
            post(Lifecycle.Message.RunCompleted());
          }
        }),
      ),
    ),
  );
  while (true) {
    const { message, read } = yield* Queue.take(inbox);
    if (read !== null && read !== latest) {
      continue;
    }
    const step = Lifecycle.transition(state, message);
    state = step.state;
    yield* Effect.forEach(step.effects, perform, { concurrency: 1, discard: true });
  }
}, Effect.scoped);
