import type { Cause } from "effect";

/**
 * The `fake` host: an in-memory Studio API for tests, served by handlers
 * built from Studio's `HttpApi` and reached through `fetch`.
 *
 * A test steers it. The catalog stream lists one notebook. Each notebook
 * stream the client opens is reported by `connected`, carries the events a
 * test `send`s, and ends on `drop`. After `refuse`, the next stream the
 * client opens is answered with a `forbidden` problem. While `unavailable`
 * holds, every notebook stream is answered as the gateway answers for a
 * host that does not answer. Each command waits for the reply a test
 * gives with `answer`, and each value read for the one it gives with `read`.
 * A widget send is a command. A widget state read waits until a test takes it
 * with `widgetRead` and replies. Accepted requests keep their receipt for
 * their `Idempotency-Key`, as a host's retry window does. A handle's bytes
 * stay fetchable for the life of the fake.
 *
 * @module
 */
import * as Client from "@marimo-studio/protocol/Client";
import * as Lens from "@marimo-studio/protocol/experimental/Lens";
import * as Values from "@marimo-studio/protocol/experimental/Values";
import * as Widgets from "@marimo-studio/protocol/experimental/Widgets";
import * as Host from "@marimo-team/host-protocol/Host";
import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Context, Deferred, Effect, Layer, Queue, Schema, Stream } from "effect";
import {
  FetchHttpClient,
  HttpClient,
  HttpClientRequest,
  HttpRouter,
  HttpServer,
} from "effect/http";
import { HttpApiBuilder } from "effect/http-api";

/** An event as a host writes it on a stream, with `data` as decoded JSON. */
export interface WireEvent {
  readonly event: string;
  readonly id?: string | undefined;
  readonly data: unknown;
}

/** A command the client sent. */
export interface Command {
  /** The operation, such as `runtime.run`. */
  readonly operation: string;
  readonly idempotencyKey: string;
  readonly payload: unknown;
}

/**
 * How the host answers a command. `accept` answers with a record built from
 * the request, `reject` with the problem, and `drop` accepts the work but
 * loses the response, so the client sees a transport failure.
 */
export type Reply =
  | { readonly kind: "accept" }
  | { readonly kind: "reject"; readonly problem: typeof Problems.Mutation.Type }
  | { readonly kind: "drop" };

/** A value read the client sent, with its query as the host received it. */
export interface ValueRequest {
  readonly name: string;
  readonly accept: string | undefined;
  readonly revision?: typeof S.Revision.Encoded;
}

export interface ValueRead extends ValueRequest {
  readonly reply: (reply: ValueReply) => Effect.Effect<void>;
}

/** A problem a value read can answer with. */
export type ValueProblem =
  | typeof Problems.Common.Type
  | Values.NotAcceptableProblem
  | Values.TooLargeProblem
  | Values.NondeterministicProblem
  | Values.ReadFailedProblem
  | Problems.ConflictProblem
  | Problems.NoRuntimeProblem
  | Problems.UnsupportedOperationProblem;

/** What every answer to a value read names: the variable item, `v1` unless given, and its revision. */
interface Read {
  readonly variableId?: string | undefined;
  readonly revision: typeof S.Revision.Encoded;
  /**
   * The accept entry that produced the value. Defaults to the media type when
   * the request lists it, and to `*\/*` otherwise.
   */
  readonly accepted?: string | undefined;
  readonly metadata?: typeof Values.MediaMetadata.Encoded;
}

/**
 * How the host answers a value read: with embedded `media`, with a handle
 * to `bytes` (whose `size` defaults to their length), or with a problem.
 */
export type ValueReply =
  | (Read & { readonly kind: "media"; readonly media: typeof S.Media.Encoded })
  | (Read & {
      readonly kind: "bytes";
      readonly mimetype: string;
      readonly bytes: Uint8Array;
      readonly size?: number | undefined;
    })
  | { readonly kind: "reject"; readonly problem: ValueProblem };

/** How the host answers a widget state read: with `state`, or with a problem. */
export type WidgetReply =
  | { readonly kind: "state"; readonly state: typeof Widgets.WidgetState.Encoded }
  | {
      readonly kind: "reject";
      readonly problem: typeof Problems.Common.Type | Problems.NoRuntimeProblem;
    };

/** A widget state read the client sent, waiting for its answer. */
export interface WidgetRead {
  readonly reply: (reply: WidgetReply) => Effect.Effect<void>;
}

/** How the host answers a Lens dock read: with `dock`, or with a problem. */
export type LensReply =
  | { readonly kind: "dock"; readonly dock: typeof Lens.LensDock.Encoded }
  | { readonly kind: "reject"; readonly problem: typeof Problems.Common.Type };

/** A Lens dock read the client sent, waiting for its answer. */
export interface LensRead {
  readonly reply: (reply: LensReply) => Effect.Effect<void>;
}

export interface Interface {
  /** The next notebook stream the client opens, with the cursor it resumes from. */
  readonly connected: Effect.Effect<string | null>;
  /** Write events to the newest notebook stream. */
  readonly send: (...events: ReadonlyArray<WireEvent>) => Effect.Effect<void>;
  /** End the newest notebook stream. */
  readonly drop: Effect.Effect<void>;
  /** Answer the next notebook stream the client opens with a `forbidden` problem. */
  readonly refuse: Effect.Effect<void>;
  /**
   * While `down`, answer each notebook stream the client opens with
   * `502 host-unavailable`, without reporting it to `connected`.
   */
  readonly unavailable: (down: boolean) => Effect.Effect<void>;
  /** Answer the next command the client sends, and return that command. */
  readonly answer: (reply: Reply) => Effect.Effect<Command>;
  /** Answer the next value read the client sends, and return that read. */
  readonly read: (reply: ValueReply) => Effect.Effect<ValueRequest>;
  /** The next value read the client sends. It waits until the test replies. */
  readonly valueRead: Effect.Effect<ValueRead>;
  /** The next widget state read the client sends. It waits until the test replies. */
  readonly widgetRead: Effect.Effect<WidgetRead>;
  /** The next Lens dock read the client sends. It waits until the test replies. */
  readonly lensRead: Effect.Effect<LensRead>;
}

export class Service extends Context.Service<Service, Interface>()(
  "@marimo-studio/hosts/testing/Fake/Service",
) {}

const decodeCatalog = Schema.decodeUnknownSync(Client.CatalogEvent);
const decodeEvent = Schema.decodeUnknownSync(Client.NotebookEvent);
const decodeRun = Schema.decodeUnknownSync(S.Run);
const decodeRuntime = Schema.decodeUnknownSync(S.Runtime);
const decodeRevision = Schema.decodeUnknownSync(S.Revision);
const decodeItemId = Schema.decodeUnknownSync(S.ItemId);
const decodeMediaId = Schema.decodeUnknownSync(Values.MediaId);
const decodeWidgetState = Schema.decodeUnknownSync(Widgets.WidgetState);
const decodeLensDock = Schema.decodeUnknownSync(Lens.LensDock);

/** A request the client sent, and the reply it waits on. */
interface Pending<A, R> {
  readonly request: A;
  readonly reply: Deferred.Deferred<R>;
}

/** Hand `request` to the test through `queue`, and wait for the reply the test gives. */
const pending = <A, R>(queue: Queue.Queue<Pending<A, R>>, request: A) =>
  Effect.gen(function* () {
    const reply = yield* Deferred.make<R>();
    yield* Queue.offer(queue, { request, reply });
    return yield* Deferred.await(reply);
  });

/** Give the next pending request in `queue` `reply`, and return that request. */
const give = <A, R>(queue: Queue.Queue<Pending<A, R>>, reply: R) =>
  Effect.gen(function* () {
    const next = yield* Queue.take(queue);
    yield* Deferred.succeed(next.reply, reply);
    return next.request;
  });

const admit = Layer.succeed(Host.HostToken, { hostToken: (effect) => effect });
const unsupported = () => Effect.fail(Problems.UnsupportedOperationProblem.make());

/** A fake host whose catalog lists `notebook`, given as a host sends it. */
export const make = Effect.fnUntraced(function* (notebook: typeof S.Notebook.Encoded) {
  const record = yield* Schema.decodeEffect(S.Notebook)(notebook).pipe(Effect.orDie);
  const connections = yield* Queue.unbounded<string | null>();
  const streams: Array<Queue.Queue<Client.NotebookEvent, Cause.Done>> = [];
  const commands = yield* Queue.unbounded<Pending<Command, Reply>>();
  const reads = yield* Queue.unbounded<Pending<ValueRequest, ValueReply>>();
  const widgetReads = yield* Queue.unbounded<WidgetRead>();
  const lensReads = yield* Queue.unbounded<LensRead>();
  const media = new Map<string, Uint8Array>();
  const runs = new Map<string, typeof S.Run.Type>();
  const runtimes = new Map<string, typeof S.Runtime.Type>();
  const lost = new Set<string>();
  let refusing = false;
  let down = false;

  const newest = Effect.suspend(() => {
    const stream = streams.at(-1);
    return stream === undefined
      ? Effect.die(new Error("The client has not opened a notebook stream."))
      : Effect.succeed(stream);
  });

  const command = <A>(
    request: Command,
    receipts: Map<string, A>,
    accepted: () => A,
  ): Effect.Effect<A, typeof Problems.Mutation.Type> =>
    Effect.gen(function* () {
      const reply = yield* pending(commands, request);
      if (reply.kind === "reject") {
        return yield* reply.problem;
      }
      const value = receipts.get(request.idempotencyKey) ?? accepted();
      receipts.set(request.idempotencyKey, value);
      if (reply.kind === "drop") {
        lost.add(request.idempotencyKey);
      }
      return value;
    });

  const runtime = () =>
    decodeRuntime({
      id: "rt-fake",
      notebook_id: record.id,
      marimo_version: "0.0.0",
      created_at: "2026-11-23T12:00:00Z",
      state: { status: "ready" },
    });
  const run = (key: string, cellIds: ReadonlyArray<string>) =>
    decodeRun({
      id: `run-${key}`,
      notebook_id: record.id,
      runtime_id: "rt-fake",
      origin: { kind: "cells", cell_ids: cellIds },
      created_at: "2026-11-23T12:00:00Z",
      state: { status: "queued" },
    });

  const hostGroup = HttpApiBuilder.group(Client.Api, "Host", (handlers) =>
    handlers
      .handle("create", unsupported)
      .handle("events", () =>
        Effect.succeed(
          Stream.make(
            decodeCatalog({ event: "notebook", data: { notebook } }),
            decodeCatalog({ event: "ready", id: "catalog-1", data: {} }),
          ),
        ),
      ),
  );
  const readValue = (request: ValueRequest) =>
    Effect.gen(function* () {
      const reply = yield* pending(reads, request);
      if (reply.kind === "reject") {
        return yield* reply.problem;
      }
      const revision = decodeRevision(reply.revision);
      const variable_id = decodeItemId(reply.variableId ?? "v1");
      const mimetype = reply.kind === "media" ? reply.media.mimetype : reply.mimetype;
      const accepted =
        reply.accepted ?? ((request.accept ?? "").split(",").includes(mimetype) ? mimetype : "*/*");
      const { metadata } = reply;
      const shown = <A extends object>(value: A) =>
        metadata === undefined ? value : { ...value, metadata };
      if (reply.kind === "media") {
        return {
          variable_id,
          revision,
          accepted,
          value: shown({ kind: "media" as const, media: reply.media }),
        };
      }
      const id = decodeMediaId(`m-${media.size + 1}`);
      media.set(id, reply.bytes);
      return {
        variable_id,
        revision,
        accepted,
        value: shown({
          kind: "handle" as const,
          media_id: id,
          mimetype: reply.mimetype,
          size: reply.size ?? reply.bytes.byteLength,
        }),
      };
    });

  const notebookGroup = HttpApiBuilder.group(Client.Api, "Notebook", (handlers) =>
    handlers.handleAll({
      delete: unsupported,
      edit: unsupported,
      open: unsupported,
      reply: unsupported,
      execute: unsupported,
      stop: unsupported,
      save: unsupported,
      update: unsupported,
      restart: unsupported,
      events: ({ headers }) =>
        Effect.gen(function* () {
          yield* Queue.offer(connections, headers.cursor ?? null);
          if (refusing) {
            refusing = false;
            return yield* Problems.ForbiddenProblem.make();
          }
          const events = yield* Queue.unbounded<Client.NotebookEvent, Cause.Done>();
          streams.push(events);
          return Stream.fromQueue(events);
        }),
      run: ({ headers, payload }) =>
        command(
          { operation: "runtime.run", idempotencyKey: headers.idempotencyKey, payload },
          runs,
          () =>
            run(
              headers.idempotencyKey,
              payload.cells.map((cell) => cell.id),
            ),
        ),
      interrupt: ({ headers }) =>
        command(
          { operation: "runtime.interrupt", idempotencyKey: headers.idempotencyKey, payload: null },
          runtimes,
          runtime,
        ),
      cancel: ({ headers, params }) =>
        command(
          {
            operation: "runtime.cancel",
            idempotencyKey: headers.idempotencyKey,
            payload: params.runId,
          },
          runs,
          () => run(headers.idempotencyKey, []),
        ),
      start: ({ headers, payload }) =>
        command(
          { operation: "runtime.start", idempotencyKey: headers.idempotencyKey, payload },
          runtimes,
          runtime,
        ).pipe(Effect.map((body) => ({ status: 202 as const, body }))),
      readValue: ({ params, query }) => {
        const { accept, executionId, update } = query;
        const request = { name: params.name, accept };
        return readValue(
          executionId !== undefined && update !== undefined
            ? { ...request, revision: { execution_id: executionId, update } }
            : request,
        );
      },
      readMedia: ({ params }) => {
        const bytes = media.get(params.mediaId);
        return bytes === undefined
          ? Effect.fail(Problems.NotFoundProblem.make())
          : Effect.succeed(Stream.make(bytes));
      },
      sendWidget: ({ headers, payload }) =>
        command(
          { operation: "studio.widget.send", idempotencyKey: headers.idempotencyKey, payload },
          runtimes,
          runtime,
        ),
      readWidgets: () =>
        Effect.gen(function* () {
          const reply = yield* Deferred.make<WidgetReply>();
          yield* Queue.offer(widgetReads, { reply: (given) => Deferred.succeed(reply, given) });
          const given = yield* Deferred.await(reply);
          if (given.kind === "reject") {
            return yield* given.problem;
          }
          return decodeWidgetState(given.state);
        }),
      readLens: () =>
        Effect.gen(function* () {
          const reply = yield* Deferred.make<LensReply>();
          yield* Queue.offer(lensReads, { reply: (given) => Deferred.succeed(reply, given) });
          const given = yield* Deferred.await(reply);
          if (given.kind === "reject") {
            return yield* given.problem;
          }
          return decodeLensDock(given.dock);
        }),
    }),
  );
  const app = HttpRouter.toWebHandler(
    HttpApiBuilder.layer(Client.Api).pipe(
      Layer.provide(
        Layer.mergeAll(hostGroup, notebookGroup).pipe(
          Layer.provideMerge(Layer.merge(admit, Host.RequestValidation.layer)),
        ),
      ),
      Layer.provide(HttpServer.layerServices),
    ),
    { disableLogger: true },
  );
  yield* Effect.addFinalizer(() => Effect.promise(() => app.dispose()));

  const fetch: typeof globalThis.fetch = async (input, init) => {
    const request = new Request(input, init);
    if (down && /\/notebooks\/[^/]+\/events$/.test(new URL(request.url).pathname)) {
      return new Response(
        JSON.stringify({
          type: "urn:marimo-studio:problem:host-unavailable",
          title: "Host unavailable",
          status: 502,
          detail: "The notebook's host did not answer.",
        }),
        { status: 502, headers: { "content-type": "application/problem+json" } },
      );
    }
    const key = request.headers.get("idempotency-key");
    const response = await app.handler(request);
    if (key !== null && lost.delete(key)) {
      throw new TypeError("The connection was lost.");
    }
    return response;
  };
  const client = yield* HttpClient.HttpClient.pipe(
    Effect.map(HttpClient.mapRequestInput(HttpClientRequest.prependUrl("http://fake.test"))),
    Effect.provide(FetchHttpClient.layer),
    Effect.provideService(FetchHttpClient.Fetch, fetch),
  );

  const host: Interface = {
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
      refusing = true;
    }),
    unavailable: (next) =>
      Effect.sync(() => {
        down = next;
      }),
    answer: (reply) => give(commands, reply),
    read: (reply) => give(reads, reply),
    valueRead: Effect.map(Queue.take(reads), ({ request, reply }) => ({
      ...request,
      reply: (given) => Deferred.succeed(reply, given),
    })),
    widgetRead: Queue.take(widgetReads),
    lensRead: Queue.take(lensReads),
  };
  return { host, client };
});

/** The fake host and an `HttpClient` that reaches it. */
export const layer = (
  notebook: typeof S.Notebook.Encoded,
): Layer.Layer<Service | HttpClient.HttpClient> =>
  Layer.effectContext(
    Effect.map(make(notebook), ({ host, client }) =>
      Context.make(Service, host).pipe(Context.add(HttpClient.HttpClient, client)),
    ),
  );
