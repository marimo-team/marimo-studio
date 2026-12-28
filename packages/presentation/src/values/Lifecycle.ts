/**
 * The lifecycle of an element that shows one read of a variable, as pure data:
 * a `mo-value` element and a `<marimo-output value>` element.
 *
 * The element follows its target. When the target's record first appears, and
 * whenever its id or revision changes, `transition` asks for a read of it.
 * While a read is on its way the element is `loading`, or `updating` when it
 * shows an earlier value, which it keeps. An error clears what the element shows.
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

/** One in-flight read. Its identity distinguishes separate bindings to the same key. */
export interface Reading {
  readonly key: Key;
}

/** What the element shows: the read it came from and how to tell it apart. */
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
  readonly reading: Reading | null;
  /** Why the element shows an error: its target, or the read of `key`. */
  readonly failed: { readonly key: Key | null; readonly failure: Problem } | null;
}

/** A read's answer after its variable and revision have been verified. */
export type Answer<P> =
  | {
      readonly ok: true;
      readonly fingerprint: string;
      readonly mimetype: string | null;
      readonly payload: P;
    }
  | { readonly ok: false; readonly failure: Problem };

export type Message<P> = Data.TaggedEnum<{
  /** The target was observed in a new notebook state. */
  Observed: { readonly target: Target };
  /** The read answered. */
  Answered: { readonly read: Reading; readonly answer: Answer<P> };
  /** The element's selector changed, so it starts over with its new target. */
  Retargeted: {};
  /** The element left the document, which emptied it. */
  Released: {};
}>;
interface MessageDefinition extends Data.TaggedEnum.WithGenerics<1> {
  readonly taggedEnum: Message<this["A"]>;
}
export const Message = Data.taggedEnum<MessageDefinition>();

export type Effect<P> = Data.TaggedEnum<{
  /** Start `read` in place of the one on its way. */
  Read: { readonly read: Reading };
  /** Stop the read on its way. */
  Cancel: {};
  /** Show `payload` in place of what the element shows. */
  Show: { readonly payload: P; readonly shown: Shown };
  /** Empty the element. */
  Clear: {};
  /**
   * The element reached `ready`: for the first time when `first`, from another
   * phase when `entering`, with a value it did not show before when `changed`.
   */
  Ready: {
    readonly shown: Shown;
    readonly first: boolean;
    readonly entering: boolean;
    readonly changed: boolean;
  };
  /** The element entered its current error. */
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

/** False while the element misses its value because the notebook has not run. */
export const ran = ({ target }: State): boolean => target.kind !== "missing" || target.ran;

/**
 * Whether the value the element shows is outdated: as a result that read it is
 * by the protocol's rule. A value whose record is gone or bound again was
 * replaced, one with a later update was updated, and any other is as fresh
 * as the execution that bound it. Null while the element shows no value.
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
 * The cell that bound the value the element shows and the element's `selector`, as
 * Lens names them, or null while the element shows no value of a known cell.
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

/** `state` showing nothing, with the effect that empties the element when it showed something. */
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
      const read = { key };
      effects.push(Effect.Read({ read }));
      next = { ...next, reading: read, failed: null };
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

const answered = <P>(state: State, read: Reading, answer: Answer<P>): Step<P> => {
  const { reading, target } = state;
  // An answer to a read the element replaced or stopped since is stale.
  if (reading !== read || target.kind !== "bound") {
    return { state, effects: [] };
  }
  const effects: Array<Effect<P>> = [];
  const { key } = read;
  if (!answer.ok) {
    return settle(
      state,
      cleared({ ...state, reading: null, failed: { key, failure: answer.failure } }, effects),
      effects,
    );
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
      return answered(state, message.read, message.answer);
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
