/**
 * Show one view's published page in preview frames, and load its new
 * revision when the view publishes one.
 *
 * Each revision loads through its own launch link. The runtime in the new
 * frame announces the view when it starts. Until then the previous frame
 * stays visible, even if the launch page finishes loading.
 *
 * `transition` is the model's pure lifecycle. Messages are past-tense facts.
 *
 * @module
 */
import { Cause, Effect, Option, Queue, Result, Stream } from "effect";
import { Atom, AtomRegistry } from "effect/reactivity";

import type * as State from "./State.ts";

import { describe } from "./errors.ts";
import * as Workspace from "./Workspace.ts";

type Revision = NonNullable<State.View["revision"]>;

/** One frame: the launch link it loads and the revision it was issued for. */
export interface Frame {
  readonly key: number;
  readonly url: string;
  readonly revision: Revision;
}

type Phase =
  | { readonly kind: "idle" }
  | { readonly kind: "launching" }
  | { readonly kind: "loading"; readonly frame: Frame }
  | { readonly kind: "failed"; readonly message: string };

export interface Model {
  readonly shown: Frame | null;
  readonly phase: Phase;
  readonly next: number;
}

type Message =
  | { readonly kind: "requested" }
  | { readonly kind: "launched"; readonly url: string; readonly revision: Revision }
  | { readonly kind: "failed"; readonly message: string }
  | { readonly kind: "shown"; readonly key: number }
  | { readonly kind: "unpublished" };

export const initial: Model = { shown: null, phase: { kind: "idle" }, next: 1 };

export function transition(model: Model, message: Message): Model {
  switch (message.kind) {
    case "unpublished":
      return { ...initial, next: model.next };
    case "requested":
      return { ...model, phase: { kind: "launching" } };
    case "launched": {
      const frame = { key: model.next, url: message.url, revision: message.revision };
      return { ...model, phase: { kind: "loading", frame }, next: model.next + 1 };
    }
    case "failed":
      return { ...model, phase: message };
    case "shown":
      return model.phase.kind === "loading" && model.phase.frame.key === message.key
        ? { ...model, shown: model.phase.frame, phase: { kind: "idle" } }
        : model;
  }
}

/** The visible frame stays mounted until its replacement announces itself. */
export const frames = ({ shown, phase }: Model): ReadonlyArray<Frame> =>
  [shown, phase.kind === "loading" ? phase.frame : null].filter((frame) => frame !== null);

export interface Interface {
  readonly model: Atom.Atom<Model>;
  readonly shown: (key: number) => void;
  readonly retry: () => void;
}

const deadline = "15 seconds";

/** The preview of view `name`, until the scope that runs `make` closes. */
export const make = Effect.fnUntraced(function* (name: State.ViewName) {
  const workspace = yield* Workspace.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  const current = Atom.make<Model>(initial);
  yield* Atom.mount(current);
  const dispatch = (message: Message) =>
    registry.update(current, (model) => transition(model, message));
  const retries = yield* Queue.sliding<void>(1);

  const launch = Effect.fnUntraced(function* (view: State.View | undefined) {
    if (view === undefined || view.revision === null) {
      return dispatch({ kind: "unpublished" });
    }
    dispatch({ kind: "requested" });
    const result = yield* workspace.launchView(view).pipe(Effect.timeout(deadline), Effect.result);
    if (Result.isFailure(result)) {
      return dispatch({
        kind: "failed",
        message: Cause.isTimeoutError(result.failure)
          ? "Studio did not return a launch link. Retry the preview."
          : describe(result.failure),
      });
    }
    dispatch({ kind: "launched", url: result.success.url, revision: view.revision });
    yield* AtomRegistry.toStream(registry, current).pipe(
      Stream.takeWhile((model) => model.phase.kind === "loading"),
      Stream.runDrain,
      Effect.timeoutOrElse({
        duration: deadline,
        orElse: () =>
          Effect.sync(() =>
            dispatch({
              kind: "failed",
              message:
                "The page did not start. Check that Studio is running and retry the preview.",
            }),
          ),
      }),
    );
  });

  const revisions = workspace.changes.pipe(
    Stream.map((state) => state.views.get(name)),
    Stream.changesWith((a, b) => a?.revision === b?.revision),
  );
  const retried = Stream.fromQueue(retries).pipe(
    Stream.mapEffect(() =>
      Effect.map(workspace.current, (state) => Option.getOrUndefined(state)?.views.get(name)),
    ),
  );
  // Switching revisions cancels both the request and the frame deadline.
  yield* Effect.forkScoped(
    Stream.merge(revisions, retried).pipe(
      Stream.switchMap((view) => Stream.fromEffect(launch(view))),
      Stream.runDrain,
    ),
  );

  return {
    model: Atom.readable((get) => get(current)),
    shown: (key) => dispatch({ kind: "shown", key }),
    retry: () => Queue.offerUnsafe(retries, undefined),
  } satisfies Interface;
});
