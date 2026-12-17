import type { Atom } from "effect/reactivity";

import { assert, describe, it, layer } from "@effect/vitest";
import * as View from "@marimo-studio/protocol/View";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Effect, Option, Schema, Stream } from "effect";
import { SecureRandom } from "effect/crypto";
import { HttpClient, HttpClientError, HttpClientRequest, HttpClientResponse } from "effect/http";
import { AsyncResult, AtomRegistry } from "effect/reactivity";
import { TestClock } from "effect/testing";

import * as Client from "../src/Client.ts";

// The statuses of the problems the host protocol defines, and others a later
// host can send.
const Status = Schema.Union([
  Schema.Literals([400, 401, 403, 404, 405, 409, 412, 500, 501]),
  Schema.Int.check(Schema.isBetween({ minimum: 400, maximum: 599 })),
]);

describe("Client.commands", () => {
  it.effect.prop(
    "a mutation keeps its key only across a problem whose outcome is uncertain",
    [Status],
    ([status]) =>
      Effect.gen(function* () {
        const commands = yield* Client.commands();
        const keys: Array<string> = [];
        const problem = { type: "urn:example:problem", title: "Problem", status };
        const command = commands.mutation((key) =>
          Effect.suspend(() => {
            keys.push(key);
            return Effect.fail(problem);
          }),
        );
        yield* Effect.flip(command);
        yield* Effect.flip(command);
        // A 5xx leaves the outcome unknown, except `501`: the host does not
        // offer the operation, so it did no work.
        const uncertain = status >= 500 && status !== 501;
        assert.strictEqual(keys[0] === keys[1], uncertain);
      }).pipe(Effect.scoped, Effect.provide(SecureRandom.layerWebCrypto)),
  );

  it.effect("a fresh keyed request replaces the key its identity held across a lost answer", () =>
    Effect.gen(function* () {
      const commands = yield* Client.commands();
      const keys: Array<string> = [];
      const unavailable = { type: "urn:example:unavailable", title: "Unavailable", status: 503 };
      const lost = (key: string) =>
        Effect.suspend(() => {
          keys.push(key);
          return Effect.fail(unavailable);
        });
      yield* Effect.flip(commands.keyed("write", lost));
      yield* Effect.flip(commands.keyed("write", lost));
      yield* Effect.flip(commands.keyed("write", lost, { fresh: true }));
      yield* Effect.flip(commands.keyed("write", lost));
      assert.deepStrictEqual(
        keys.map((key) => keys.indexOf(key)),
        [0, 0, 2, 2],
      );
    }).pipe(Effect.scoped, Effect.provide(SecureRandom.layerWebCrypto)),
  );
});

/** The view stream over a server that answers every request with `body` as its event stream. */
const viewStream = (body: () => ReadableStream<Uint8Array>) =>
  Effect.gen(function* () {
    const client = yield* Client.api(View.ViewEventsApi, Problems.Problem);
    return yield* Client.follow({
      initial: () => 0,
      reduce: (count: number) => count + 1,
      resume: (count) => count,
      value: (count) => count,
      open: (cursor) =>
        client.View.events({ headers: cursor === undefined ? {} : { cursor }, query: {} }),
    });
  }).pipe(
    Effect.provideService(
      HttpClient.HttpClient,
      HttpClient.make((request) =>
        Effect.succeed(
          HttpClientResponse.fromWeb(
            request,
            new Response(body(), { headers: { "content-type": "text/event-stream" } }),
          ),
        ),
      ).pipe(HttpClient.mapRequestInput(HttpClientRequest.prependUrl("http://view.test"))),
    ),
  );

/** The first result `state` holds that satisfies `predicate`. */
const until = <A, E>(
  state: Atom.Atom<AsyncResult.AsyncResult<A, E>>,
  predicate: (result: AsyncResult.AsyncResult<A, E>) => boolean,
) =>
  Effect.flatMap(AtomRegistry.AtomRegistry, (registry) =>
    AtomRegistry.toStream(registry, state).pipe(
      Stream.filter(predicate),
      Stream.runHead,
      Effect.flatMap(Effect.fromOption),
    ),
  );

/** The `HttpClientError` that ended the connection behind `result`. */
const transportError = (result: AsyncResult.AsyncResult<unknown, unknown>) => {
  const value = Option.getOrUndefined(AsyncResult.error(result));
  assert.isTrue(HttpClientError.isHttpClientError(value));
  return HttpClientError.isHttpClientError(value) ? value : undefined;
};

const encoder = new TextEncoder();

layer(AtomRegistry.layer, { buildPerTest: true })("Client.follow", (it) => {
  it.effect("fails a connection that receives nothing for 45 seconds and reconnects", () =>
    Effect.gen(function* () {
      const state = yield* viewStream(
        () =>
          new ReadableStream({
            start: (controller) => {
              controller.enqueue(encoder.encode("event: ready\nid: c-1\ndata: {}\n\n"));
            },
          }),
      );
      yield* until(state, AsyncResult.isSuccess);
      yield* TestClock.adjust("45 seconds");
      const failed = yield* until(state, AsyncResult.isFailure);

      assert.isTrue(failed.waiting);
      assert.strictEqual(
        transportError(failed)?.reason.description,
        "The event stream stopped receiving heartbeats.",
      );
    }),
  );

  it.effect("fails a connection with the transport's own error", () =>
    Effect.gen(function* () {
      const lost = new TypeError("The network connection was lost.");
      const state = yield* viewStream(
        () =>
          new ReadableStream({
            start: (controller) => {
              controller.error(lost);
            },
          }),
      );
      const failed = yield* until(state, AsyncResult.isFailure);

      assert.isTrue(failed.waiting);
      assert.strictEqual(transportError(failed)?.reason.cause, lost);
    }),
  );

  it.effect("stops following when a connection dies", () =>
    Effect.gen(function* () {
      let opened = 0;
      const state = yield* Client.follow({
        initial: () => 0,
        reduce: (count: number, _event: Client.Event) => count,
        resume: (count) => count,
        value: (count) => count,
        open: () =>
          Effect.suspend(() => {
            opened += 1;
            return Effect.die(new Error("The follower has a bug."));
          }).pipe(Effect.as(Stream.empty)),
      });
      yield* until(state, (result) => AsyncResult.isFailure(result) && !result.waiting);
      yield* TestClock.adjust("10 seconds");

      assert.strictEqual(opened, 1);
    }),
  );
});
