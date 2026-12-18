import { it } from "@effect/vitest";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Effect, Layer, Stream } from "effect";
import { SecureRandom } from "effect/crypto";
import { HttpClient, HttpClientRequest, HttpServerResponse } from "effect/http";
import { AtomRegistry } from "effect/reactivity";
import { TestClock } from "effect/testing";
import { expect } from "vite-plus/test";

import type { WireEvent } from "../src/testing/Stream.ts";

import * as Notebook from "../src/Notebook.ts";
import { notebook } from "../src/testing/Contract.ts";
import * as Widgets from "../src/Widgets.ts";

const record = (id: string) => ({ event: "notebook", data: { notebook: { ...notebook, id } } });
const ready = (id: string) => ({ event: "ready", id, data: {} });
const sse = (...events: ReadonlyArray<WireEvent>) =>
  HttpServerResponse.text(
    events
      .map(
        ({ event, id, data }) =>
          `${id === undefined ? "" : `id: ${id}\n`}event: ${event}\ndata: ${JSON.stringify(data)}\n\n`,
      )
      .join(""),
    { contentType: "text/event-stream" },
  );
const missing = HttpServerResponse.jsonUnsafe(
  { type: "urn:marimo:problem:not-found", title: "Not Found", status: 404 },
  { status: 404, contentType: "application/problem+json" },
);

const runtime = (id: string) => ({
  event: "runtime",
  data: {
    runtime: {
      id: "shared",
      notebook_id: id,
      marimo_version: null,
      created_at: "2026-11-23T12:00:00Z",
      state: { status: "ready" },
    },
  },
});
const document = (order: ReadonlyArray<string>, version = 1) => ({
  event: "document",
  data: {
    document: {
      notebook_id: notebook.id,
      order,
      version,
      etag: `doc-${version}`,
      order_etag: "order",
      app_config: {},
      app_config_etag: "config",
      saved_etag: null,
    },
  },
});

/**
 * Follow the notebook and its widgets over a host that answers its streams
 * with `replies`, in order, for three seconds.
 */
const follow = (replies: Array<HttpServerResponse.HttpServerResponse>) =>
  Effect.gen(function* () {
    const requests: Array<[string, string | undefined]> = [];
    const http = HttpClient.make((request, url) => {
      requests.push([url.pathname, request.headers["last-event-id"]]);
      if (url.pathname.endsWith("/studio/widgets")) {
        const old = url.pathname.includes("/nb-1/");
        const response = HttpServerResponse.jsonUnsafe({
          runtime_id: "shared",
          values: { slider: old ? 1 : 2 },
          models: [],
        });
        return Effect.succeed(HttpServerResponse.toClientResponse(response, { request })).pipe(
          Effect.delay(old ? "1 second" : "0 seconds"),
        );
      }
      const reply = replies.shift();
      return reply === undefined
        ? Effect.never
        : Effect.succeed(HttpServerResponse.toClientResponse(reply, { request }));
    }).pipe(HttpClient.mapRequestInput(HttpClientRequest.prependUrl("http://reader.test/")));
    const synced: Array<Widgets.Event> = [];
    const widgets = Widgets.layer({
      id: S.NotebookId.make(notebook.id),
      operations: ["studio.widget.send", "studio.widget.read"],
    });
    return yield* Effect.gen(function* () {
      const port = yield* Notebook.Service;
      const registry = yield* AtomRegistry.AtomRegistry;
      yield* (yield* Widgets.Service).messages.pipe(
        Stream.runForEach((event) =>
          Effect.sync(() => {
            synced.push(event);
          }),
        ),
        Effect.forkScoped,
      );
      for (let tick = 0; tick < 12; tick++) {
        yield* TestClock.adjust("250 millis");
      }
      return { state: registry.get(port.state), requests, synced };
    }).pipe(
      Effect.provide(
        widgets.pipe(
          Layer.provideMerge(Notebook.layer),
          Layer.provide(Layer.succeed(HttpClient.HttpClient, http)),
          Layer.provideMerge(Layer.merge(AtomRegistry.layer, SecureRandom.layerWebCrypto)),
        ),
      ),
    );
  });

it.effect.each([{ events: [] }, { events: [record("partial")] }])(
  "retries a catalog that ends before ready (%j)",
  ({ events }) =>
    Effect.gen(function* () {
      const { state, requests } = yield* follow([
        sse(...events),
        sse(record(notebook.id), ready("catalog")),
        sse(record(notebook.id), ready("head")),
      ]);
      expect(state).toMatchObject({ value: { notebook: { id: notebook.id } } });
      expect(requests.slice(0, 3).map(([path]) => path)).toEqual([
        "/events",
        "/events",
        "/notebooks/nb-1/events",
      ]);
    }),
);

const replacement = () => [
  sse(record(notebook.id), ready("catalog")),
  sse(record(notebook.id), runtime(notebook.id), document([]), ready("old")),
  missing,
  sse(record("replacement"), ready("catalog")),
  sse(record("replacement"), runtime("replacement"), ready("new")),
];

it.effect(
  "rediscovers a replaced notebook and opens its snapshot without the previous cursor",
  () =>
    Effect.gen(function* () {
      const { state, requests } = yield* follow(replacement());
      expect(state).toMatchObject({ value: { notebook: { id: "replacement" }, document: null } });
      expect(requests.filter(([path]) => path.endsWith("/events")).slice(2, 5)).toEqual([
        ["/notebooks/nb-1/events", "old"],
        ["/events", undefined],
        ["/notebooks/replacement/events", undefined],
      ]);
    }),
);

it.effect("discards the previous reader's pending widget read when runtime ids coincide", () =>
  Effect.gen(function* () {
    const { requests, synced } = yield* follow(replacement());
    expect(requests.filter(([path]) => path.endsWith("/widgets")).map(([path]) => path)).toEqual([
      "/notebooks/nb-1/runtime/studio/widgets",
      "/notebooks/replacement/runtime/studio/widgets",
    ]);
    expect(synced).toMatchObject([
      { _tag: "Synced", state: { runtime_id: "shared", values: { slider: 2 } } },
    ]);
  }),
);

it.effect("stops when the catalog confirms the missing notebook's id", () =>
  Effect.gen(function* () {
    const { state, requests } = yield* follow([
      sse(record(notebook.id), ready("catalog")),
      missing,
      sse(record(notebook.id), ready("catalog")),
    ]);
    expect(state).toMatchObject({ _tag: "Failure", waiting: false });
    expect(requests.map(([path]) => path)).toEqual([
      "/events",
      "/notebooks/nb-1/events",
      "/events",
    ]);
  }),
);

it.effect("publishes the final document of a compacted replay at ready", () =>
  Effect.gen(function* () {
    const { state, requests } = yield* follow([
      sse(record(notebook.id), ready("catalog")),
      sse(record(notebook.id), document([]), ready("old")),
      sse(document(["transient"], 2), document([], 3), ready("new")),
    ]);
    expect(state).toMatchObject({ value: { document: { version: 3, cells: [] } } });
    expect(requests).toContainEqual(["/notebooks/nb-1/events", "new"]);
  }),
);

it.effect("rejects a compacted replay whose final document is incomplete", () =>
  Effect.gen(function* () {
    const { state } = yield* follow([
      sse(record(notebook.id), ready("catalog")),
      sse(record(notebook.id), document([]), ready("old")),
      sse(document(["missing"], 2), ready("new")),
    ]);
    expect(state).toMatchObject({ _tag: "Failure", waiting: false });
  }),
);
