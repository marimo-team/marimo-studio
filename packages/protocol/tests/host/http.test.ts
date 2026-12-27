import { it } from "@effect/vitest";
import * as Host from "@marimo-team/host-protocol/Host";
import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Effect, Layer, Redacted, Schema, Stream } from "effect";
import { FetchHttpClient, HttpRouter, HttpServer } from "effect/http";
import { HttpApiBuilder, HttpApiClient } from "effect/http-api";
import { afterAll, describe, expect, test, vi } from "vite-plus/test";

import { MediaId } from "../../src/experimental/Values.ts";
import * as Values from "../../src/experimental/Values.ts";
import * as Studio from "../../src/Studio.ts";

const runtime = Schema.decodeSync(S.Runtime)({
  id: "rt-123",
  notebook_id: "nb-123",
  marimo_version: "0.25.0",
  created_at: "2026-11-23T11:58:00Z",
  state: { status: "ready" },
});
const value = {
  variable_id: "v-metrics",
  revision: { execution_id: "e12", update: 0 },
  accepted: "application/json",
  value: { kind: "media", media: { mimetype: "application/json", data: "42" } },
};
const unavailable = () => Effect.fail(Problems.UnsupportedOperationProblem.make());

const sendWidgetHandler = HttpApiBuilder.handler(Studio.Api, "Notebook", "sendWidget", () =>
  Effect.succeed(runtime),
);
const sendWidget = vi.fn<typeof sendWidgetHandler>(sendWidgetHandler);
const readValueHandler = HttpApiBuilder.handler(Studio.Api, "Notebook", "readValue", () =>
  Effect.succeed(Schema.decodeUnknownSync(Values.ValueAnswer)(value)),
);
const readValue = vi.fn<typeof readValueHandler>(readValueHandler);
const host = HttpApiBuilder.group(Studio.Api, "Host", (handlers) =>
  handlers.handle("create", unavailable).handle("events", () => Effect.succeed(Stream.empty)),
);
const notebook = HttpApiBuilder.group(Studio.Api, "Notebook", (handlers) =>
  handlers.handleAll({
    delete: unavailable,
    edit: unavailable,
    events: () => Effect.succeed(Stream.empty),
    open: unavailable,
    reply: unavailable,
    interrupt: unavailable,
    cancel: unavailable,
    restart: unavailable,
    run: unavailable,
    execute: unavailable,
    start: unavailable,
    stop: unavailable,
    save: unavailable,
    update: unavailable,
    readValue,
    readMedia: () => Effect.fail(Problems.NotFoundProblem.make()),
    sendWidget,
    readWidgets: () => Effect.fail(Problems.NoRuntimeProblem.make()),
    readLens: () => Effect.fail(Problems.NotFoundProblem.make()),
  }),
);
const token = Layer.succeed(
  Host.HostToken,
  Host.HostToken.of({
    hostToken: (effect, { credential }) =>
      Redacted.value(credential) === "token"
        ? effect
        : Effect.fail(Problems.UnauthorizedProblem.make()),
  }),
);
const app = HttpRouter.toWebHandler(
  HttpApiBuilder.layer(Studio.Api).pipe(
    Layer.provide(
      Layer.mergeAll(host, notebook).pipe(
        Layer.provideMerge(Layer.merge(token, Host.RequestValidation.layer)),
      ),
    ),
    Layer.provide(HttpServer.layerServices),
  ),
  { disableLogger: true },
);
afterAll(() => app.dispose());

const request = (path: string, init: RequestInit = {}, bearer = "token") => {
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${bearer}`);
  return app.handler(new Request(`http://localhost${path}`, { ...init, headers }));
};
const send = (body: Schema.Json, key: string | null = "6f1c2b") => {
  const headers = new Headers({ "Content-Type": "application/json" });
  if (key !== null) {
    headers.set("Idempotency-Key", key);
  }
  return request("/notebooks/nb-123/runtime/studio/widgets/send", {
    method: "POST",
    headers,
    body: JSON.stringify(body),
  });
};

describe("Studio's routes", () => {
  test.each([
    ["GET", "/notebooks/nb-123/studio/values/order-counts"],
    ["GET", "/notebooks/nb-123/studio/media/m-7f3a"],
    ["POST", "/notebooks/nb-123/runtime/studio/widgets/send"],
    ["GET", "/notebooks/nb-123/runtime/studio/widgets"],
  ])("%s %s rejects a wrong host token", async (method, path) => {
    const response = await request(path, { method }, "wrong");
    expect(response.status).toBe(401);
    expect(await response.json()).toMatchObject({ type: "urn:marimo:problem:unauthorized" });
  });

  test("decodes a widget request into the typed handler", async () => {
    const response = await send({ kind: "set_values", values: { "Xref-0": 55 } });
    expect(response.status).toBe(202);
    expect(await response.json()).toEqual(Schema.encodeSync(S.Runtime)(runtime));
    expect(sendWidget.mock.lastCall?.[0]).toMatchObject({
      params: { notebookId: "nb-123" },
      headers: { idempotencyKey: "6f1c2b" },
      payload: { kind: "set_values", values: { "Xref-0": 55 } },
    });
  });

  test.each([
    { kind: "set_values", values: {}, future: true },
    {
      kind: "model",
      model_id: "w1",
      message: { kind: "update", state: {}, buffer_paths: [], future: true },
      buffers: [],
    },
  ])("rejects a widget request with an unknown member: %j", async (body) => {
    const calls = sendWidget.mock.calls.length;
    const response = await send(body);
    expect(response.status).toBe(400);
    expect(sendWidget).toHaveBeenCalledTimes(calls);
  });

  test("rejects a widget request without an idempotency key", async () => {
    const calls = sendWidget.mock.calls.length;
    const response = await send({ kind: "set_values", values: {} }, null);
    expect(response.status).toBe(400);
    expect(sendWidget).toHaveBeenCalledTimes(calls);
  });

  test("decodes the name and accept list of a value read", async () => {
    const response = await request(
      "/notebooks/nb-123/studio/values/report.rows%5B0%5D%5B%22a%2Fb%22%5D?accept=application%2Fjson%2Cimage%2Fpng",
    );
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(value);
    expect(readValue.mock.lastCall?.[0]).toMatchObject({
      params: { notebookId: "nb-123", name: 'report.rows[0]["a/b"]' },
      query: { accept: "application/json,image/png" },
    });
  });

  test("decodes the revision query without interpreting the execution ID", async () => {
    const response = await request(
      "/notebooks/nb-123/studio/values/total?execution_id=e%2F%3A%2B&update=9007199254740991",
    );
    expect(response.status).toBe(200);
    expect(readValue.mock.lastCall?.[0].query).toEqual({
      executionId: "e/:+",
      update: Number.MAX_SAFE_INTEGER,
    });
  });

  test.each([
    "execution_id=e",
    "update=0",
    "execution_id=&update=0",
    "execution_id=e&update=",
    "execution_id=e&update=01",
    "execution_id=e&update=-0",
    "execution_id=e&update=%2B1",
    "execution_id=e&update=1.0",
    "execution_id=e&update=1e2",
    "execution_id=e&update=%201",
    "execution_id=e&update=1%0A",
    "execution_id=e&update=9007199254740992",
    "execution_id=e&update=0&update=0",
    "execution_id=e&execution_id=e&update=0",
  ])("rejects a malformed revision query: %s", async (query) => {
    const calls = readValue.mock.calls.length;
    const response = await request(`/notebooks/nb-123/studio/values/total?${query}`);
    expect(response.status).toBe(400);
    expect(await response.json()).toMatchObject({ type: "urn:marimo:problem:invalid-request" });
    expect(readValue).toHaveBeenCalledTimes(calls);
  });

  test("answers a read with the problem its handler fails with", async () => {
    const response = await request("/notebooks/nb-123/runtime/studio/widgets");
    expect(response.status).toBe(409);
    expect(response.headers.get("content-type")).toContain("application/problem+json");
    expect(await response.json()).toMatchObject({
      type: "urn:marimo:problem:no-runtime",
      status: 409,
    });
  });
});

describe("the typed client", () => {
  it.effect("streams the bytes of a media handle whatever their media type", () =>
    Effect.gen(function* () {
      const bytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a]);
      const requested: Array<string> = [];
      const fetch: typeof globalThis.fetch = async (input) => {
        requested.push(new Request(input).url);
        return new Response(bytes, { headers: { "Content-Type": "image/png" } });
      };
      const received = yield* Effect.gen(function* () {
        const client = yield* HttpApiClient.make(Studio.Api, { baseUrl: "http://localhost" });
        const stream = yield* client.Notebook.readMedia({
          params: { notebookId: S.NotebookId.make("nb-123"), mediaId: MediaId.make("m-7f3a") },
        });
        return yield* Stream.runCollect(stream);
      }).pipe(
        Effect.provide(
          FetchHttpClient.layer.pipe(Layer.provide(Layer.succeed(FetchHttpClient.Fetch, fetch))),
        ),
      );
      expect(requested).toEqual(["http://localhost/notebooks/nb-123/studio/media/m-7f3a"]);
      expect(new Uint8Array(received.flatMap((chunk) => [...chunk]))).toEqual(bytes);
    }),
  );

  it.effect("reads a declared value through the same API", () =>
    Effect.gen(function* () {
      const forward: typeof globalThis.fetch = (input, init) => {
        const forwarded = new Request(input, init);
        forwarded.headers.set("Authorization", "Bearer token");
        return app.handler(forwarded);
      };
      const result = yield* Effect.gen(function* () {
        const client = yield* HttpApiClient.make(Studio.Api, { baseUrl: "http://localhost" });
        return yield* client.Notebook.readValue({
          params: { notebookId: S.NotebookId.make("nb-123"), name: "order-counts" },
          query: { accept: "application/json", executionId: "e12", update: 0 },
        });
      }).pipe(
        Effect.provide(
          FetchHttpClient.layer.pipe(Layer.provide(Layer.succeed(FetchHttpClient.Fetch, forward))),
        ),
      );
      expect(result.value).toEqual(value.value);
      expect(result.revision).toEqual(value.revision);
      expect(result.accepted).toBe("application/json");
    }),
  );
});
