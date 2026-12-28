/**
 * An in-memory workspace API for tests, served by handlers built from the
 * workspace `HttpApi` and reached through `fetch`.
 *
 * A test steers it. Each event stream the client opens is reported by
 * `connected`, carries the events a test `send`s, and ends on `drop`. After
 * `refuse`, the next stream is answered with a `forbidden` problem. Every
 * other request waits for the reply a test gives with `answer`, and
 * `waiting` lists the requests no reply has answered yet. A request the
 * client abandons stops waiting. A reply of
 * `drop` does the work and loses the response, so the client sees a transport
 * failure.
 *
 * @module
 */
import type { Cause } from "effect";

import * as StreamContract from "@marimo-studio/notebook/testing/Stream";
import * as View from "@marimo-studio/protocol/View";
import * as Api from "@marimo-studio/protocol/Workspace";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Context, Effect, Layer, Queue, Schema, Stream } from "effect";
import { SecureRandom } from "effect/crypto";
import {
  FetchHttpClient,
  HttpClient,
  HttpClientRequest,
  HttpRouter,
  HttpServer,
} from "effect/http";
import { HttpApiBuilder } from "effect/http-api";
import { AtomRegistry } from "effect/reactivity";

import * as Workspace from "../src/Workspace.ts";

/** A request the client sent, as the server received it. */
export interface Request {
  /** The operation, such as `view.update`. */
  readonly operation: string;
  readonly params: Readonly<Record<string, string>>;
  readonly idempotencyKey: string | null;
  readonly ifMatch: string | null;
  readonly payload: unknown;
}

/** A problem a workspace operation can answer with. */
export type Problem = typeof Api.Problem.Type;

/** A problem the workspace stream can answer with. */
export type StreamProblem = Problems.UnauthorizedProblem | Problems.ForbiddenProblem;

/**
 * How the server answers a request: `accept` with `body`, the encoded record
 * the operation returns, `reject` with a problem, or `drop`.
 */
export type Reply =
  | { readonly kind: "accept"; readonly body?: unknown }
  | { readonly kind: "reject"; readonly problem: Problem }
  | { readonly kind: "drop"; readonly body?: unknown };

export interface Interface extends StreamContract.UpstreamInterface {
  /** Answer the next stream the client opens with `problem`. */
  readonly refuseWith: (problem: StreamProblem) => Effect.Effect<void>;
  /**
   * Answer the next request the client sends, or the next request for
   * `operation`, and return that request.
   */
  readonly answer: (reply: Reply, operation?: string) => Effect.Effect<Request>;
  /** The first waiting request that satisfies `predicate`, once one waits. It keeps waiting. */
  readonly received: (predicate: (request: Request) => boolean) => Effect.Effect<Request>;
  /** The requests waiting for a reply, in arrival order. */
  readonly waiting: Effect.Effect<ReadonlyArray<Request>>;
}

export class Service extends Context.Service<Service, Interface>()(
  "@marimo-studio/studio/tests/Server/Service",
) {}

/** The parts of a request a handler receives. */
interface Parts {
  readonly params?: Readonly<Record<string, string>>;
  readonly headers?: { readonly idempotencyKey: string; readonly ifMatch: string };
  readonly payload?: unknown;
}

const decodeEvent = Schema.decodeUnknownSync(Api.ClientStreamEvent);
const admit = Layer.succeed(Api.Session, { session: (effect) => effect });

export const make = Effect.fnUntraced(function* () {
  const connections = yield* Queue.unbounded<string | null>();
  const streams: Array<Queue.Queue<Api.ClientStreamEvent, Cause.Done>> = [];
  // Requests wait here in arrival order, and `arrived` wakes a test waiting for one.
  const pending: Array<{ readonly request: Request; readonly reply: (reply: Reply) => void }> = [];
  const arrived = yield* Queue.unbounded<void>();
  const lost = new Set<string>();
  let refusing: StreamProblem | null = null;

  const newest = Effect.suspend(() => {
    const stream = streams.at(-1);
    return stream === undefined
      ? Effect.die(new Error("The client has not opened a workspace stream."))
      : Effect.succeed(stream);
  });

  /** Wait for the test's reply, then answer with its body decoded by `schema`. */
  const respond = <A, E, P extends Problem>(
    request: Request,
    schema: Schema.Codec<A, E>,
  ): Effect.Effect<A, P> =>
    // A request the client abandons leaves the queue, so `answer` reaches
    // only requests a client still waits on. The web handler runs
    // uninterruptibly unless the wait opts in.
    Effect.interruptible(
      Effect.callback<Reply>((resume) => {
        const entry = { request, reply: (reply: Reply) => resume(Effect.succeed(reply)) };
        pending.push(entry);
        Queue.offerUnsafe(arrived, undefined);
        return Effect.sync(() => {
          const index = pending.indexOf(entry);
          if (index >= 0) {
            pending.splice(index, 1);
          }
        });
      }),
    ).pipe(
      Effect.flatMap((reply): Effect.Effect<A, P> => {
        if (reply.kind === "reject") {
          // SAFETY: a test answers each operation with a problem its endpoint declares.
          // oxlint-disable-next-line typescript/no-unsafe-type-assertion
          return Effect.fail(reply.problem as P);
        }
        if (reply.kind === "drop" && request.idempotencyKey !== null) {
          lost.add(request.idempotencyKey);
        }
        return Schema.decodeUnknownEffect(schema)(reply.body).pipe(Effect.orDie);
      }),
    );

  const request = (operation: string, parts: Parts = {}): Request => ({
    operation,
    params: parts.params ?? {},
    idempotencyKey: parts.headers?.idempotencyKey ?? null,
    ifMatch: parts.headers?.ifMatch ?? null,
    payload: parts.payload,
  });

  const workspace = HttpApiBuilder.group(Api.ClientApi, "Workspace", (handlers) =>
    handlers.handleAll({
      events: ({ headers }) =>
        Effect.gen(function* () {
          yield* Queue.offer(connections, headers.cursor ?? null);
          const refused = refusing;
          if (refused !== null) {
            refusing = null;
            return yield* refused;
          }
          const events = yield* Queue.unbounded<Api.ClientStreamEvent, Cause.Done>();
          streams.push(events);
          return Stream.fromQueue(events);
        }),
      readWorkspace: () => respond(request("workspace.read"), Api.Workspace),
      listProviders: () => respond(request("provider.list"), Api.ProviderList),
      listStarters: () => respond(request("starter.list"), Api.StarterList),
      readStarterPreview: () => Effect.fail(Problems.NotFoundProblem.make()),
      listSources: () => respond(request("source.list"), Api.SourceList),
      addSource: ({ headers, payload }) =>
        respond(request("source.add", { headers, payload }), Schema.Void),
      openSource: ({ headers, payload }) =>
        respond(request("source.open", { headers, payload }), Api.OpenedSource),
      listViews: () => respond(request("view.list"), Api.ViewList),
      listBuilds: () => respond(request("build.list"), Api.BuildList),
      createView: ({ headers, payload }) =>
        respond(request("view.create", { headers, payload }), View.View),
      readView: ({ params }) =>
        respond(request("view.read", { params: { view: params.viewName } }), View.View),
      updateView: ({ params, headers, payload }) =>
        respond(
          request("view.update", { params: { view: params.viewName }, headers, payload }),
          View.View,
        ),
      deleteView: ({ params, headers }) =>
        respond(
          request("view.delete", { params: { view: params.viewName }, headers }),
          Schema.Void,
        ),
      launchView: ({ params, headers }) =>
        respond(
          request("view.launch", { params: { view: params.viewName }, headers }),
          Api.ViewLaunch,
        ),
      listDocuments: ({ params }) =>
        respond(request("document.list", { params: { view: params.viewName } }), Api.DocumentList),
      readDocument: ({ params }) =>
        respond(
          request("document.read", { params: { view: params.viewName, path: params.path } }),
          Api.DocumentContent,
        ),
      writeDocument: ({ params, headers, payload }) =>
        respond(
          request("document.write", {
            params: { view: params.viewName, path: params.path },
            headers,
            payload,
          }),
          Api.Document,
        ),
    }),
  );
  const app = HttpRouter.toWebHandler(
    HttpApiBuilder.layer(Api.ClientApi).pipe(
      Layer.provide(workspace.pipe(Layer.provideMerge(admit))),
      Layer.provide(HttpServer.layerServices),
    ),
    { disableLogger: true },
  );
  yield* Effect.addFinalizer(() => Effect.promise(() => app.dispose()));

  const fetch: typeof globalThis.fetch = async (input, init) => {
    const request = new Request(input, init);
    const key = request.headers.get("idempotency-key");
    const response = await app.handler(request);
    if (key !== null && lost.delete(key)) {
      throw new TypeError("The connection was lost.");
    }
    return response;
  };
  const client = yield* HttpClient.HttpClient.pipe(
    Effect.map(HttpClient.mapRequestInput(HttpClientRequest.prependUrl("http://studio.test"))),
    Effect.provide(FetchHttpClient.layer),
    Effect.provideService(FetchHttpClient.Fetch, fetch),
  );

  const first = (predicate: (request: Request) => boolean) =>
    Effect.gen(function* () {
      while (true) {
        const next = pending.find((next) => predicate(next.request));
        if (next !== undefined) {
          return next;
        }
        yield* Queue.take(arrived);
      }
    });

  const server: Interface = {
    connected: Queue.take(connections),
    send: (...events) =>
      Effect.flatMap(newest, (stream) =>
        Queue.offerAll(
          stream,
          events.map((event) => decodeEvent(event)),
        ),
      ).pipe(Effect.asVoid),
    drop: Effect.flatMap(newest, (stream) => Queue.end(stream)).pipe(Effect.asVoid),
    refuse: Effect.sync(() => {
      refusing = Problems.ForbiddenProblem.make();
    }),
    refuseWith: (problem) =>
      Effect.sync(() => {
        refusing = problem;
      }),
    answer: (reply, operation) =>
      Effect.map(
        first((request) => operation === undefined || request.operation === operation),
        (next) => {
          pending.splice(pending.indexOf(next), 1);
          next.reply(reply);
          return next.request;
        },
      ),
    received: (predicate) => Effect.map(first(predicate), (next) => next.request),
    waiting: Effect.sync(() => pending.map(({ request }) => request)),
  };
  return { server, client };
});

/** The fake server and an `HttpClient` that reaches it. */
export const layer: Layer.Layer<Service | StreamContract.Upstream | HttpClient.HttpClient> =
  Layer.effectContext(
    Effect.map(make(), ({ server, client }) =>
      Context.make(Service, server).pipe(
        Context.add(StreamContract.Upstream, server),
        Context.add(HttpClient.HttpClient, client),
      ),
    ),
  );

/** The workspace over the fake server, with the services it needs and the server's. */
export const workspaceLayer = Workspace.layer.pipe(
  Layer.provideMerge(layer),
  Layer.provideMerge(AtomRegistry.layer),
  Layer.provide(SecureRandom.layerWebCrypto),
);
