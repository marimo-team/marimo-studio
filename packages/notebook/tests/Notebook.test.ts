import { it } from "@effect/vitest";
import * as Fake from "@marimo-studio/hosts/testing/Fake";
import { ItemId } from "@marimo-team/host-protocol/Schemas";
import { Effect, Fiber, Latch, Layer, PubSub, Stream as EffectStream } from "effect";
import { SecureRandom } from "effect/crypto";
import { HttpClient, HttpServerResponse } from "effect/http";
import { AtomRegistry } from "effect/reactivity";
import { TestClock } from "effect/testing";
import { expect } from "vite-plus/test";

import * as Notebook from "../src/Notebook.ts";
import { contract, notebook, stream, Upstream } from "../src/testing/Contract.ts";
import * as Stream from "../src/testing/Stream.ts";

const host = Layer.effect(Upstream, Fake.Service).pipe(Layer.provideMerge(Fake.layer(notebook)));

contract("Notebook.layer over the fake host", Notebook.layer.pipe(Layer.provideMerge(host)));

Stream.contract("the notebook stream over the fake host", {
  layer: Notebook.layer.pipe(
    Layer.provideMerge(
      Layer.effect(Stream.Upstream, Fake.Service).pipe(Layer.provideMerge(Fake.layer(notebook))),
    ),
  ),
  state: Effect.map(Notebook.Service, (notebook) => notebook.state),
  fixture: stream,
});

it.effect("rejects a handle for another variable or revision before fetching bytes", () =>
  Effect.gen(function* () {
    const { host, client } = yield* Fake.make(notebook);
    const requests: Array<string> = [];
    const http = HttpClient.mapRequest(client, (request) => {
      requests.push(request.url);
      return request;
    });
    const layer = Notebook.layer.pipe(
      Layer.provide(Layer.succeed(HttpClient.HttpClient, http)),
      Layer.provide(SecureRandom.layerWebCrypto),
      Layer.provideMerge(AtomRegistry.layer),
    );
    yield* Effect.gen(function* () {
      const notebook = yield* Notebook.Service;
      const registry = yield* AtomRegistry.AtomRegistry;
      yield* Effect.acquireRelease(
        Effect.sync(() => registry.mount(notebook.state)),
        (unmount) => Effect.sync(unmount),
      );
      yield* host.connected;
      yield* host.send(...stream.snapshot("c-1", []));
      yield* AtomRegistry.getResult(registry, notebook.state);
      const revision = { execution_id: "e/:+", update: 0 };
      for (const mismatch of [
        { variableId: "other", revision },
        { variableId: "v1", revision: { ...revision, update: 1 } },
      ]) {
        const read = yield* Effect.forkChild(
          Effect.flip(
            notebook.readValue({
              name: "v1",
              accept: [],
              expected: { variableId: ItemId.make("v1"), revision },
            }),
          ),
        );
        expect(
          yield* host.read({
            kind: "bytes",
            ...mismatch,
            mimetype: "application/octet-stream",
            bytes: Uint8Array.of(1),
          }),
        ).toEqual({ name: "v1", accept: undefined, revision });
        expect(yield* Fiber.join(read)).toMatchObject({ reason: "revision-mismatch" });
      }
      expect(requests.filter((url) => url.includes("/studio/media/"))).toEqual([]);
    }).pipe(Effect.provide(layer));
  }),
);

it.effect.each(["value", "media"] as const)(
  "discards a pending %s response when replay revokes value access before ready",
  (pending) =>
    Effect.gen(function* () {
      const { host, client } = yield* Fake.make(notebook);
      const collecting = yield* Latch.make();
      const release = yield* Latch.make();
      const bytes = Uint8Array.of(1);
      const http = HttpClient.transform(client, (response, request) =>
        request.url.includes("/studio/media/")
          ? Effect.succeed(
              HttpServerResponse.toClientResponse(
                HttpServerResponse.stream(
                  EffectStream.fromEffect(
                    Effect.andThen(collecting.open, release.await).pipe(Effect.as(bytes)),
                  ),
                  { contentType: "application/octet-stream" },
                ),
                { request },
              ),
            )
          : response,
      );
      const layer = Notebook.layer.pipe(
        Layer.provide(Layer.succeed(HttpClient.HttpClient, http)),
        Layer.provide(SecureRandom.layerWebCrypto),
        Layer.provideMerge(AtomRegistry.layer),
      );
      yield* Effect.gen(function* () {
        const port = yield* Notebook.Service;
        const registry = yield* AtomRegistry.AtomRegistry;
        const applied = yield* port.subscribe;
        yield* host.connected;
        yield* host.send(...stream.snapshot("c-1", []));
        yield* PubSub.take(applied).pipe(
          Effect.repeat({ until: (event) => event.kind === "ready" }),
        );

        const request = { name: "v1", accept: [] };
        const read = yield* Effect.forkChild(Effect.flip(port.readValue(request)));
        const call = yield* host.valueRead;
        const revision = { execution_id: "e1", update: 1 };
        if (pending === "media") {
          yield* call.reply({
            kind: "bytes",
            revision,
            mimetype: "application/octet-stream",
            bytes,
          });
          yield* collecting.await;
        }

        yield* host.drop;
        yield* TestClock.adjust("250 millis");
        expect(yield* host.connected).toBe("c-1");
        yield* host.send({
          event: "notebook",
          id: "c-2",
          data: { notebook: { ...notebook, operations: [] } },
        });
        expect(yield* PubSub.take(applied)).toMatchObject({
          kind: "event",
          ready: false,
          event: { event: "notebook" },
        });
        expect(registry.get(port.state)).toMatchObject({
          waiting: true,
          value: { notebook: { operations: notebook.operations } },
        });

        if (pending === "value") {
          yield* call.reply({
            kind: "media",
            revision,
            accepted: "text/plain",
            media: { mimetype: "text/plain", data: "old response" },
          });
        } else {
          yield* release.open;
        }
        expect(yield* Fiber.join(read)).toMatchObject({ reason: "forbidden" });
        expect(yield* Effect.flip(port.readValue(request))).toMatchObject({ reason: "forbidden" });

        yield* host.send({ event: "ready", id: "c-3", data: {} });
        expect(yield* PubSub.take(applied)).toMatchObject({ kind: "ready" });
        expect(registry.get(port.state)).toMatchObject({
          waiting: false,
          value: { notebook: { operations: [] } },
        });
      }).pipe(Effect.provide(layer));
    }),
);
