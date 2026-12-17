/**
 * The lifecycle of the page's Lens dock, as pure data.
 *
 * The dock is the display of the Lens the notebook's runtime holds, which
 * `studio.lens.read` returns. `transition` folds what the notebook stream
 * reports, and each read's answer, into the dock's state and returns the
 * effects the dock's owner performs: reads and mounts. It touches no DOM.
 *
 * The page shows at most one dock, and only the dock of the runtime it
 * follows. A dock stays mounted while reads of its runtime keep answering
 * with a Lens, so a `reset` or a run leaves the widget in place. The owner
 * reads the dock when the stream reaches `ready`, when the runtime changes,
 * and, while it shows no dock, when a run completes, since a cell that
 * imports marimo-lens can open a Lens later. A run that completes while a
 * read is on its way may open a Lens after the read looked, so a read that
 * then finds none reads once more. A runtime that cannot import marimo-lens
 * shows no Lens until it is replaced, so runs leave it unread.
 *
 * @module
 */
import type * as S from "@marimo-team/host-protocol/Schemas";

import { Data } from "effect";

type Media = typeof S.Media.Type;

export type State = Data.TaggedEnum<{
  /** The page may not read the dock: its notebook does not list `studio.lens.read`. */
  Unavailable: {};
  /**
   * The page shows no dock. `runtimeId` is the ready runtime, or null without
   * one. `recheck` says whether a completed run reads the dock again: true
   * while the runtime can open a Lens later.
   */
  Absent: { readonly runtimeId: string | null; readonly recheck: boolean };
  /**
   * A read of runtime `runtimeId`'s dock is on its way. `shown` is that
   * runtime's dock the page shows meanwhile. `again` says whether a run
   * completed after the read started.
   */
  Reading: { readonly runtimeId: string; readonly shown: Media | null; readonly again: boolean };
  /** The page shows runtime `runtimeId`'s dock. */
  Mounted: { readonly runtimeId: string; readonly media: Media };
}>;
export const State = Data.taggedEnum<State>();

/** What a read answered. */
export type Answer = Data.TaggedEnum<{
  /** The runtime `runtimeId` holds a Lens whose display is `media`. */
  Dock: { readonly runtimeId: string; readonly media: Media };
  /** The runtime holds no open Lens. `installed` says whether it can import marimo-lens. */
  Missing: { readonly installed: boolean };
  /** The read failed otherwise. */
  Failed: {};
}>;
export const Answer = Data.taggedEnum<Answer>();

export type Message = Data.TaggedEnum<{
  /**
   * The notebook stream reached `ready`, on connecting and after a `reset`.
   * `offered` says whether the notebook lists `studio.lens.read`, and
   * `runtimeId` names the ready runtime, or null.
   */
  Ready: { readonly offered: boolean; readonly runtimeId: string | null };
  /** The notebook's ready runtime is now `runtimeId`, or null without one. */
  Runtime: { readonly runtimeId: string | null };
  /** A run of the runtime completed. */
  RunCompleted: {};
  /** The latest read answered. */
  Answered: { readonly answer: Answer };
}>;
export const Message = Data.taggedEnum<Message>();

export type Effect = Data.TaggedEnum<{
  /** Read the dock, in place of any read on its way. */
  Read: {};
  /** Drop the read on its way. */
  Cancel: {};
  /** Mount `media` as the dock. */
  Mount: { readonly media: Media };
  /** Show `media` in the mounted dock. */
  Replace: { readonly media: Media };
  /** Remove the mounted dock. */
  Unmount: {};
}>;
export const Effect = Data.taggedEnum<Effect>();

/** The dock's next state and the effects that take it there. */
export interface Step {
  readonly state: State;
  readonly effects: ReadonlyArray<Effect>;
}

export const initial: State = State.Unavailable();

const shownOf = (state: State): Media | null => {
  switch (state._tag) {
    case "Mounted":
      return state.media;
    case "Reading":
      return state.shown;
    default:
      return null;
  }
};

const runtimeOf = (state: State): string | null =>
  state._tag === "Unavailable" ? null : state.runtimeId;

const sameMedia = (a: Media, b: Media) => a.mimetype === b.mimetype && a.data === b.data;

/** Read runtime `runtimeId`'s dock, keeping the dock shown when it belongs to that runtime. */
const read = (state: State, runtimeId: string): Step => {
  const shown = runtimeOf(state) === runtimeId ? shownOf(state) : null;
  return {
    state: State.Reading({ runtimeId, shown, again: false }),
    effects: [
      ...(shownOf(state) !== null && shown === null ? [Effect.Unmount()] : []),
      Effect.Read(),
    ],
  };
};

/** Settle in `next`, which reads nothing and shows no dock. */
const settle = (state: State, next: State): Step => ({
  state: next,
  effects: [
    ...(state._tag === "Reading" ? [Effect.Cancel()] : []),
    ...(shownOf(state) === null ? [] : [Effect.Unmount()]),
  ],
});

/** No runtime, so nothing to read until one is ready. */
const idle = State.Absent({ runtimeId: null, recheck: false });

const answered = (state: State, answer: Answer): Step => {
  if (state._tag !== "Reading") {
    return { state, effects: [] };
  }
  const { runtimeId, shown, again } = state;
  const absent = (recheck: boolean): Step => {
    const unmount = shown === null ? [] : [Effect.Unmount()];
    const next = State.Absent({ runtimeId, recheck });
    if (!(recheck && again)) {
      return { state: next, effects: unmount };
    }
    // A run completed during the read, so read again as after a run.
    const step = read(next, runtimeId);
    return { state: step.state, effects: [...unmount, ...step.effects] };
  };
  switch (answer._tag) {
    case "Dock": {
      // The host answered for another runtime than the stream names. The
      // stream reports that runtime next, which reads its dock.
      if (answer.runtimeId !== runtimeId) {
        return absent(true);
      }
      const mounted = State.Mounted({ runtimeId, media: answer.media });
      if (shown === null) {
        return { state: mounted, effects: [Effect.Mount({ media: answer.media })] };
      }
      return {
        state: mounted,
        effects: sameMedia(shown, answer.media) ? [] : [Effect.Replace({ media: answer.media })],
      };
    }
    case "Missing":
      return absent(answer.installed);
    case "Failed":
      // A dock already shown stays until a read says its Lens is gone.
      return shown === null
        ? absent(true)
        : { state: State.Mounted({ runtimeId, media: shown }), effects: [] };
  }
};

/** Fold one message into the dock's state. */
export function transition(state: State, message: Message): Step {
  switch (message._tag) {
    case "Ready":
      if (!message.offered) {
        return settle(state, State.Unavailable());
      }
      if (message.runtimeId === null) {
        return settle(state, idle);
      }
      return read(state, message.runtimeId);
    case "Runtime":
      if (state._tag === "Unavailable" || message.runtimeId === runtimeOf(state)) {
        return { state, effects: [] };
      }
      if (message.runtimeId === null) {
        return settle(state, idle);
      }
      return read(state, message.runtimeId);
    case "RunCompleted":
      if (state._tag === "Reading") {
        return { state: State.Reading({ ...state, again: true }), effects: [] };
      }
      return state._tag === "Absent" && state.recheck && state.runtimeId !== null
        ? read(state, state.runtimeId)
        : { state, effects: [] };
    case "Answered":
      return answered(state, message.answer);
  }
}
