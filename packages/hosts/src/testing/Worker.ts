/**
 * A fake of the worker behind the `browser` host, for tests.
 *
 * A test steers it through the messages a worker sends: it takes each
 * subscription, call, and command the page posts, writes events to a
 * subscription, ends a subscription's snapshot, replies, or fails the
 * worker as one that cannot start would.
 *
 * @module
 */
import { Effect, Queue } from "effect";

import type * as Messages from "../internal/browser/messages.ts";
import type { Json } from "../internal/browser/records.ts";

/** An event as marimo's host writes it, with `data` as decoded JSON. */
export interface WireEvent {
  readonly event: string;
  readonly id?: string | undefined;
  readonly data: Json;
}

/** A call or command the page posted, waiting for its reply. */
export interface Pending<A> {
  readonly request: A;
  readonly reply: (status: number, body: Json) => Effect.Effect<void>;
}

export interface Interface {
  /** The side of the worker the page talks to. */
  readonly port: Messages.Port;
  /** The `start` message the page posted. */
  readonly started: Effect.Effect<Messages.Start>;
  /** The next subscription the page opens. */
  readonly subscribed: Effect.Effect<Messages.Subscribe>;
  /** The id of the next subscription the page closes. */
  readonly unsubscribed: Effect.Effect<string>;
  /** Write events to subscription `id`. */
  readonly emit: (id: string, ...events: ReadonlyArray<WireEvent>) => Effect.Effect<void>;
  /** End the snapshot and replay of subscription `id`. */
  readonly ready: (id: string) => Effect.Effect<void>;
  /** Close subscription `id`. */
  readonly close: (id: string, message: string) => Effect.Effect<void>;
  /** The next host operation the page calls. */
  readonly call: Effect.Effect<Pending<Messages.OperationCall>>;
  /** The next kernel command the page sends. */
  readonly command: Effect.Effect<Pending<Messages.KernelCommand>>;
  /** Fail the worker, as one that cannot start does. */
  readonly fail: (message: string) => Effect.Effect<void>;
  /** Whether the page terminated the worker. */
  readonly terminated: Effect.Effect<boolean>;
}

export const make = Effect.gen(function* () {
  const messages: Array<(event: MessageEvent<Messages.FromWorker>) => void> = [];
  const starts = yield* Queue.unbounded<Messages.Start>();
  const subscriptions = yield* Queue.unbounded<Messages.Subscribe>();
  const closings = yield* Queue.unbounded<string>();
  const calls = yield* Queue.unbounded<Pending<Messages.OperationCall>>();
  const commands = yield* Queue.unbounded<Pending<Messages.KernelCommand>>();
  let terminated = false;

  const send = (message: Messages.FromWorker) =>
    Effect.sync(() => {
      for (const listener of messages) {
        listener(new MessageEvent("message", { data: message }));
      }
    });
  const reply =
    (id: string) =>
    (status: number, body: Json): Effect.Effect<void> =>
      send({ kind: "reply", id, reply: JSON.stringify({ status, body }) });

  const port: Messages.Port = {
    onerror: null,
    postMessage: (message) => {
      switch (message.kind) {
        case "start":
          Queue.offerUnsafe(starts, message);
          return;
        case "subscribe":
          Queue.offerUnsafe(subscriptions, message);
          return;
        case "unsubscribe":
          Queue.offerUnsafe(closings, message.id);
          return;
        case "call":
          Queue.offerUnsafe(calls, { request: message.call, reply: reply(message.id) });
          return;
        case "command":
          Queue.offerUnsafe(commands, { request: message.command, reply: reply(message.id) });
      }
    },
    addEventListener: (_type, listener) => {
      messages.push(listener);
    },
    terminate: () => {
      terminated = true;
    },
  };

  const worker: Interface = {
    port,
    started: Queue.take(starts),
    subscribed: Queue.take(subscriptions),
    unsubscribed: Queue.take(closings),
    emit: (id, ...events) =>
      Effect.forEach(events, (event) => send({ kind: "event", id, event: JSON.stringify(event) }), {
        concurrency: 1,
        discard: true,
      }),
    ready: (id) => send({ kind: "subscribed", id }),
    close: (id, message) => send({ kind: "closed", id, message }),
    call: Queue.take(calls),
    command: Queue.take(commands),
    fail: (message) => send({ kind: "failed", message }),
    terminated: Effect.sync(() => terminated),
  };
  return worker;
});
