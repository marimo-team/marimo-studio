/**
 * Show one view's published page in preview frames, and load its new
 * revision when the view publishes one.
 *
 * Each view's origin serves the view's page only to a frame that redeems a
 * launch link, so every frame load starts with `view.launch`: when the frame first
 * shows, and each time the view's `revision` changes on the workspace
 * stream. A new frame loads behind the one on screen, which stays until the
 * new frame has loaded the view's page. A frame first loads the launch page,
 * which redeems its key and then loads the view's page, so the second load
 * shows the view.
 *
 * `transition` is the model's pure lifecycle. Messages are past-tense facts.
 *
 * @module
 */
import { Data, Effect, Option, Queue, Stream } from "effect";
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
  /** How many documents the frame has loaded. */
  readonly loads: number;
}

export interface Model {
  /** The frame on screen. */
  readonly shown: Frame | null;
  /** A frame loading a newer revision behind the one on screen. */
  readonly loading: Frame | null;
  /** Why the last launch failed, until the next one succeeds. */
  readonly failure: string | null;
  readonly next: number;
}

export type Message = Data.TaggedEnum<{
  Launched: { readonly url: string; readonly revision: Revision };
  LaunchFailed: { readonly message: string };
  FrameLoaded: { readonly key: number };
}>;
export const Message = Data.taggedEnum<Message>();

export const initial: Model = { shown: null, loading: null, failure: null, next: 1 };

export function transition(model: Model, message: Message): Model {
  switch (message._tag) {
    case "Launched": {
      const frame = { key: model.next, url: message.url, revision: message.revision, loads: 0 };
      // The first frame shows while it loads: there is nothing to keep on screen.
      return model.shown === null
        ? { ...model, shown: frame, failure: null, next: model.next + 1 }
        : { ...model, loading: frame, failure: null, next: model.next + 1 };
    }
    case "LaunchFailed":
      return { ...model, failure: message.message };
    case "FrameLoaded": {
      if (model.shown?.key === message.key) {
        return { ...model, shown: { ...model.shown, loads: model.shown.loads + 1 } };
      }
      if (model.loading?.key !== message.key) {
        return model;
      }
      const loading = { ...model.loading, loads: model.loading.loads + 1 };
      return loading.loads >= 2
        ? { ...model, shown: loading, loading: null }
        : { ...model, loading };
    }
  }
}

/** The frames to render, the one on screen first. */
export const frames = (model: Model): ReadonlyArray<Frame> =>
  [model.shown, model.loading].filter((frame) => frame !== null);

export interface Interface {
  readonly model: Atom.Atom<Model>;
  /** Report that the frame `key` finished loading a document. */
  readonly loaded: (key: number) => void;
  /** Launch the current revision again. */
  readonly retry: () => void;
}

/** The preview of view `name`, until the scope that runs `make` closes. */
export const make = Effect.fnUntraced(function* (name: State.ViewName) {
  const workspace = yield* Workspace.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  const current = Atom.make<Model>(initial);
  yield* Atom.mount(current);
  const dispatch = (message: Message) =>
    registry.update(current, (model) => transition(model, message));
  const retries = yield* Queue.unbounded<void>();

  const view = Effect.map(workspace.current, (state) =>
    Option.getOrUndefined(state)?.views.get(name),
  );
  const revision = (record: State.View | undefined) => record?.revision ?? null;

  const launch = (at: Revision) =>
    Effect.flatMap(view, (record) =>
      record === undefined
        ? Effect.void
        : workspace.launchView(record).pipe(
            Effect.match({
              onSuccess: (launch) => dispatch(Message.Launched({ url: launch.url, revision: at })),
              onFailure: (error) => dispatch(Message.LaunchFailed({ message: describe(error) })),
            }),
          ),
    );

  const revisions = workspace.changes.pipe(
    Stream.map((state) => revision(state.views.get(name))),
    Stream.filter((revision): revision is Revision => revision !== null),
    Stream.changes,
  );
  const retried = Stream.fromQueue(retries).pipe(
    Stream.mapEffect(() => Effect.map(view, revision)),
    Stream.filter((revision): revision is Revision => revision !== null),
  );
  // A newer revision supersedes a launch still in flight.
  yield* Effect.forkScoped(
    Stream.merge(revisions, retried).pipe(
      Stream.switchMap((revision: Revision) => Stream.fromEffect(launch(revision))),
      Stream.runDrain,
    ),
  );

  return {
    model: Atom.readable((get) => get(current)),
    loaded: (key) => dispatch(Message.FrameLoaded({ key })),
    retry: () => Queue.offerUnsafe(retries, undefined),
  } satisfies Interface;
});
