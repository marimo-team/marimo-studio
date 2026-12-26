/**
 * The lifecycle of a host that shows one read of a variable, as pure data:
 * a `mo-value` host and a `<marimo-output value>` host.
 *
 * The host follows its target. When the target's record first appears, and
 * whenever its id or revision changes, `transition` asks for a read of it.
 * While a read is on its way the host is `loading`, or `updating` when it
 * shows an earlier value, which it keeps. A read answered at an older revision
 * than it asked for is read again, up to `RETRIES` times. One answered at a
 * newer revision waits for the record that names it. An error clears what
 * the host shows.
 *
 * `P` is what a read delivers: a decoded value, or media to render.
 *
 * @module
 */
import type { Freshness } from "@marimo-studio/notebook/Freshness";

import { Data } from "effect";

import type { Source } from "../Lens.ts";
import type { Problem } from "../problems.ts";
import type { Phase } from "../Readiness.ts";
import type { Key, Target } from "./Target.ts";

import { sameKey } from "./Target.ts";

/** How often a read that answered an older revision is read again. */
export const RETRIES = 3;

/** What the host shows: the read it came from and how to tell it apart. */
export interface Shown {
  readonly key: Key;
  /** Equal for equal values. */
  readonly fingerprint: string;
  readonly mimetype: string | null;
  readonly cellId: string | null;
}

export interface State {
  readonly target: Target;
  readonly shown: Shown | null;
  /** Whether the host has reached `ready` before. */
  readonly readied: boolean;
  /** The read on its way, which is for the bound key. */
  readonly reading: { readonly key: Key; readonly attempts: number } | null;
  /** Why the host shows an error: its target, or the read of `key`. */
  readonly failed: { readonly key: Key | null; readonly failure: Problem } | null;
}

/** A read's answer: the revision it was read at, and what it delivers. */
export type Answer<P> =
  | {
      readonly ok: true;
      readonly revision: { readonly executionId: string; readonly update: number };
      readonly fingerprint: string;
      readonly mimetype: string | null;
      readonly payload: P;
    }
  | { readonly ok: false; readonly failure: Problem };

export type Message<P> = Data.TaggedEnum<{
  /** The target was observed in a new notebook state. */
  Observed: { readonly target: Target };
  /** The read of `key` at `attempt` answered. */
  Answered: { readonly key: Key; readonly attempt: number; readonly answer: Answer<P> };
  /** The host's selector changed, so it starts over with its new target. */
  Retargeted: {};
  /** The host left the document, which emptied it. */
  Released: {};
}>;
interface MessageDefinition extends Data.TaggedEnum.WithGenerics<1> {
  readonly taggedEnum: Message<this["A"]>;
}
export const Message = Data.taggedEnum<MessageDefinition>();

export type Effect<P> = Data.TaggedEnum<{
  /**
   * Start the read of `key`, in place of the one on its way. `attempt` counts
   * the reads of `key` before it that answered an older revision.
   */
  Read: { readonly key: Key; readonly attempt: number };
  /** Stop the read on its way. */
  Cancel: {};
  /** Show `payload` in place of what the host shows. */
  Show: { readonly payload: P; readonly shown: Shown };
  /** Empty the host. */
  Clear: {};
  /**
   * The host reached `ready`: for the first time when `first`, from another
   * phase when `entering`, with a value it did not show before when `changed`.
   */
  Ready: {
    readonly shown: Shown;
    readonly first: boolean;
    readonly entering: boolean;
    readonly changed: boolean;
  };
  /** The host entered its current error. */
  Failed: { readonly failure: Problem };
}>;
interface EffectDefinition extends Data.TaggedEnum.WithGenerics<1> {
  readonly taggedEnum: Effect<this["A"]>;
}
export const Effect = Data.taggedEnum<EffectDefinition>();

export interface Step<P> {
  readonly state: State;
  readonly effects: ReadonlyArray<Effect<P>>;
}

export const initial: State = {
  target: { kind: "connecting" },
  shown: null,
  readied: false,
  reading: null,
  failed: null,
};

export function phase(state: State): Phase {
  if (state.failed !== null) {
    return "error";
  }
  const { target, shown } = state;
  switch (target.kind) {
    case "connecting":
      return shown === null ? "connecting" : "updating";
    case "unavailable":
      return "error";
    case "missing":
      return "missing";
    case "pending":
      return shown === null ? "loading" : "updating";
    case "bound":
      if (shown !== null && sameKey(shown.key, target.key) && state.reading === null) {
        return "ready";
      }
      return shown === null ? "loading" : "updating";
  }
}

/**
 * Whether the value the host shows is outdated: as a result that read it is
 * by the protocol's rule. A value whose record is gone or bound again was
 * replaced, one with a later update was updated, and any other is as fresh
 * as the execution that bound it. Null while the host shows no value.
 */
export const freshness = ({ shown, target }: State): Freshness | null => {
  if (shown === null || target.kind === "connecting") {
    return null;
  }
  if (target.kind !== "bound" || target.key.executionId !== shown.key.executionId) {
    return { kind: "outdated", reason: "replaced" };
  }
  return target.key.update === shown.key.update
    ? target.freshness
    : { kind: "outdated", reason: "updated" };
};

/**
 * The cell that bound the value the host shows and the host's `selector`, as
 * Lens names them, or null while the host shows no value of a known cell.
 */
export const source = (state: State, selector: string): Source | null => {
  const cellId = state.shown?.cellId ?? null;
  return cellId === null ? null : { cellId, selector };
};

const sameFailure = (a: State["failed"], b: State["failed"]) =>
  a?.failure.code === b?.failure.code && a?.failure.message === b?.failure.message;

/** `next`, with the effects that report an error it enters. */
const settle = <P>(state: State, next: State, effects: Array<Effect<P>>): Step<P> => {
  if (next.failed !== null && (state.failed === null || !sameFailure(state.failed, next.failed))) {
    effects.push(Effect.Failed({ failure: next.failed.failure }));
  }
  return { state: next, effects };
};

/** `state` showing nothing, with the effect that empties the host when it showed something. */
const cleared = <P>(state: State, effects: Array<Effect<P>>): State => {
  if (state.shown !== null) {
    effects.push(Effect.Clear());
  }
  return { ...state, shown: null };
};

const observed = <P>(state: State, target: Target): Step<P> => {
  const effects: Array<Effect<P>> = [];
  let next: State = { ...state, target };
  if (target.kind === "bound") {
    const { key } = target;
    if (state.shown !== null && sameKey(state.shown.key, key)) {
      if (state.reading !== null) {
        effects.push(Effect.Cancel());
      }
      next = {
        ...next,
        reading: null,
        failed: null,
        shown: { ...state.shown, cellId: target.cellId },
      };
    } else if (state.reading !== null && sameKey(state.reading.key, key)) {
      // The read of this record is on its way.
    } else if (
      state.failed !== null &&
      state.failed.key !== null &&
      sameKey(state.failed.key, key)
    ) {
      // The read of this record failed, and it has not changed since.
    } else {
      effects.push(Effect.Read({ key, attempt: 0 }));
      next = { ...next, reading: { key, attempts: 0 }, failed: null };
    }
    return settle(state, next, effects);
  }
  if (state.reading !== null) {
    effects.push(Effect.Cancel());
  }
  next = { ...next, reading: null, failed: null };
  if (target.kind === "unavailable") {
    next = cleared({ ...next, failed: { key: null, failure: target.failure } }, effects);
  } else if (target.kind === "missing") {
    next = cleared(next, effects);
  }
  return settle(state, next, effects);
};

const answered = <P>(state: State, key: Key, attempt: number, answer: Answer<P>): Step<P> => {
  const { reading, target } = state;
  // The host replaced or stopped the read this answers.
  if (
    reading === null ||
    !sameKey(reading.key, key) ||
    reading.attempts !== attempt ||
    target.kind !== "bound"
  ) {
    return { state, effects: [] };
  }
  const effects: Array<Effect<P>> = [];
  const fail = (failure: Problem) =>
    settle(state, cleared({ ...state, reading: null, failed: { key, failure } }, effects), effects);
  if (!answer.ok) {
    return fail(answer.failure);
  }
  const { revision } = answer;
  if (revision.executionId === key.executionId && revision.update > key.update) {
    // The host read a later update than this record names. Its record is on
    // the way, and a read of it follows.
    return { state, effects };
  }
  if (revision.executionId !== key.executionId || revision.update < key.update) {
    if (reading.attempts >= RETRIES) {
      return fail({
        code: "value-changed",
        message: "The value kept changing while Studio read it.",
      });
    }
    const next = reading.attempts + 1;
    effects.push(Effect.Read({ key, attempt: next }));
    return { state: { ...state, reading: { key, attempts: next } }, effects };
  }
  const shown: Shown = {
    key,
    fingerprint: answer.fingerprint,
    mimetype: answer.mimetype,
    cellId: target.cellId,
  };
  const changed = state.shown === null || state.shown.fingerprint !== answer.fingerprint;
  if (changed) {
    effects.push(Effect.Show({ payload: answer.payload, shown }));
  }
  effects.push(
    Effect.Ready({
      shown,
      first: !state.readied,
      entering: phase(state) !== "ready",
      changed,
    }),
  );
  return {
    state: { ...state, shown, readied: true, reading: null, failed: null },
    effects,
  };
};

/** Fold one message into the host's state. */
export function transition<P>(state: State, message: Message<P>): Step<P> {
  switch (message._tag) {
    case "Observed":
      return observed(state, message.target);
    case "Answered":
      return answered(state, message.key, message.attempt, message.answer);
    case "Retargeted":
    case "Released": {
      const effects: Array<Effect<P>> = state.reading === null ? [] : [Effect.Cancel()];
      const next = cleared({ ...initial, shown: state.shown }, effects);
      return {
        state: message._tag === "Released" ? { ...next, readied: state.readied } : next,
        effects,
      };
    }
  }
}
