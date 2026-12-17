/**
 * The page's side of a `browser` worker: calls with one reply each, and
 * subscriptions as streams of the worker's events.
 *
 * @module
 */
import { Cause, Deferred, Effect, Option, Queue, Schema, Stream } from "effect";

import type * as Messages from "./messages.ts";
import type { Frame } from "./records.ts";

import { decodeFrame, Json } from "./records.ts";

/** The worker failed to start or stopped, so it answers nothing more. */
export class WorkerError extends Schema.TaggedError<WorkerError>()("WorkerError", {
  message: Schema.String,
}) {}

/** A subscription's events, then `subscribed` after its snapshot and replay. */
export type Item =
  | { readonly kind: "frame"; readonly frame: Frame }
  | { readonly kind: "subscribed" };

export const Reply = Schema.Struct({ status: Schema.Number, body: Json });
export type Reply = typeof Reply.Type;

const decodeReply = Schema.decodeUnknownOption(Schema.fromJsonString(Reply));

export interface Channel {
  readonly call: (call: Messages.OperationCall) => Effect.Effect<Reply, WorkerError>;
  readonly command: (command: Messages.KernelCommand) => Effect.Effect<Reply, WorkerError>;
  /**
   * The stream's events from `cursor`. It fails when the worker closes the
   * subscription or stops.
   */
  readonly subscribe: (
    stream: Messages.Subscribe["stream"],
    cursor: string | null,
    kinds: string | null,
    runId?: string | null,
  ) => Stream.Stream<Item, WorkerError>;
}

/** A channel over `port`. Closing the scope terminates the worker. */
export const make = Effect.fnUntraced(function* (port: Messages.Port) {
  const failure = yield* Deferred.make<never, WorkerError>();
  const replies = new Map<string, Deferred.Deferred<Reply, WorkerError>>();
  const subscriptions = new Map<string, Queue.Queue<Item, WorkerError | Cause.Done>>();
  let next = 0;
  const id = () => `m${++next}`;

  const fail = (message: string) => {
    const error = WorkerError.make({ message });
    Deferred.doneUnsafe(failure, Effect.fail(error));
    for (const reply of replies.values()) {
      Deferred.doneUnsafe(reply, Effect.fail(error));
    }
    for (const queue of subscriptions.values()) {
      Queue.failCauseUnsafe(queue, Cause.fail(error));
    }
    replies.clear();
    subscriptions.clear();
  };

  port.addEventListener("message", (event: MessageEvent<Messages.FromWorker>) => {
    const message = event.data;
    switch (message.kind) {
      case "event": {
        const queue = subscriptions.get(message.id);
        // A client skips an event it cannot read, as it skips one it does
        // not know.
        const frame = decodeFrame(message.event);
        if (queue !== undefined && Option.isSome(frame)) {
          Queue.offerUnsafe(queue, { kind: "frame", frame: frame.value });
        }
        return;
      }
      case "subscribed": {
        const queue = subscriptions.get(message.id);
        if (queue !== undefined) {
          Queue.offerUnsafe(queue, { kind: "subscribed" });
        }
        return;
      }
      case "closed": {
        const queue = subscriptions.get(message.id);
        subscriptions.delete(message.id);
        if (queue !== undefined) {
          Queue.failCauseUnsafe(queue, Cause.fail(WorkerError.make({ message: message.message })));
        }
        return;
      }
      case "reply": {
        const reply = replies.get(message.id);
        replies.delete(message.id);
        const decoded = decodeReply(message.reply);
        if (reply !== undefined) {
          Deferred.doneUnsafe(
            reply,
            Effect.fromOption(decoded, () =>
              WorkerError.make({ message: "The worker answered an unreadable reply." }),
            ),
          );
        }
        return;
      }
      case "failed":
        fail(message.message);
    }
  });
  port.onerror = (event) => fail(event.message || "The notebook's worker failed to load.");
  yield* Effect.addFinalizer(() =>
    Effect.sync(() => {
      fail("The page closed the notebook's worker.");
      port.terminate();
    }),
  );

  const request = (message: (id: string) => Messages.Call | Messages.Command) =>
    Effect.suspend(() => {
      if (Deferred.isDoneUnsafe(failure)) {
        return Deferred.await(failure);
      }
      const reply = Deferred.makeUnsafe<Reply, WorkerError>();
      const sent = message(id());
      replies.set(sent.id, reply);
      port.postMessage(sent);
      return Deferred.await(reply);
    });

  const channel: Channel = {
    call: (call) => request((id) => ({ kind: "call", id, call })),
    command: (command) => request((id) => ({ kind: "command", id, command })),
    subscribe: (stream, cursor, kinds, runId = null) =>
      Stream.callback<Item, WorkerError>((queue) =>
        Effect.gen(function* () {
          if (Deferred.isDoneUnsafe(failure)) {
            return yield* Deferred.await(failure);
          }
          const subscription = id();
          subscriptions.set(subscription, queue);
          port.postMessage({ kind: "subscribe", id: subscription, stream, cursor, kinds, runId });
          yield* Effect.addFinalizer(() =>
            Effect.sync(() => {
              if (subscriptions.delete(subscription)) {
                port.postMessage({ kind: "unsubscribe", id: subscription });
              }
            }),
          );
        }),
      ),
  };
  return channel;
});
