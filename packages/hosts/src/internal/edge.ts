/**
 * The HTTP edge the in-page hosts share: an `HttpClient` that a host answers
 * in the page, problem responses, relayed replies, server-sent event streams
 * with their heartbeat, and the same-origin `fetch` a page host reaches its
 * server with.
 *
 * A host fails with a problem, and `client` turns it into the response at
 * one point. A problem is one of the protocol's problem classes, which render
 * themselves as `application/problem+json`, or a `Relayed` reply that carries
 * a worker's own status and body verbatim.
 *
 * @module
 */
import type { HttpClientResponse } from "effect/http";

import * as Problems from "@marimo-team/host-protocol/Problems";
import { Effect, Layer, Schema, Stream } from "effect";
import { Sse } from "effect/encoding";
import {
  FetchHttpClient,
  HttpClient,
  HttpClientRequest,
  HttpServerRespondable,
  HttpServerResponse,
} from "effect/http";

/** How a page host's requests reach its own server: on the page's origin, following no redirect. */
export const REQUEST_INIT = { credentials: "same-origin", redirect: "error" } as const;

/** `fetch` with `REQUEST_INIT`, for an `HttpClient`. */
export const fetchLayer: Layer.Layer<HttpClient.HttpClient> = FetchHttpClient.layer.pipe(
  Layer.provide(Layer.succeed(FetchHttpClient.RequestInit, REQUEST_INIT)),
);

/** A status and JSON body as a worker answered them. */
const reply = (status: number, body: Schema.Json) =>
  HttpServerResponse.jsonUnsafe(body, {
    status,
    contentType: status >= 400 ? "application/problem+json" : "application/json",
  });

/** A refusal a worker answered, relayed with its own status and body. */
export class Relayed extends Schema.TaggedError<Relayed>()("Relayed", {
  status: Schema.Number,
  body: Schema.Json,
}) {
  [HttpServerRespondable.symbol]() {
    return Effect.succeed(reply(this.status, this.body));
  }
}

/** What a host refuses a request with. */
export type Problem = HttpServerRespondable.Respondable;

/** The response to `request` with JSON `body`. */
export const json = (
  request: HttpClientRequest.HttpClientRequest,
  body: unknown,
  status?: number,
): HttpClientResponse.HttpClientResponse =>
  HttpServerResponse.toClientResponse(
    HttpServerResponse.jsonUnsafe(body, status === undefined ? {} : { status }),
    { request },
  );

/** The response to `request` with a worker's `status` and `body`, verbatim. */
export const relay = (
  request: HttpClientRequest.HttpClientRequest,
  status: number,
  body: Schema.Json,
): HttpClientResponse.HttpClientResponse =>
  HttpServerResponse.toClientResponse(reply(status, body), { request });

/** The response to `request` with `bytes` of type `mimetype`. */
export const bytes = (
  request: HttpClientRequest.HttpClientRequest,
  bytes: Uint8Array,
  mimetype: string,
): HttpClientResponse.HttpClientResponse =>
  HttpServerResponse.toClientResponse(
    HttpServerResponse.uint8Array(bytes, { contentType: mimetype }),
    { request },
  );

const respond = (request: HttpClientRequest.HttpClientRequest, problem: Problem) =>
  Effect.map(HttpServerRespondable.toResponse(problem), (response) =>
    HttpServerResponse.toClientResponse(response, { request }),
  );

/**
 * An `HttpClient` that `answer` answers in the page, with each request's URL
 * and decoded path segments below `base`. A problem `answer` fails with
 * becomes the response.
 */
export const client = <E extends Problem>(
  base: string,
  answer: (
    request: HttpClientRequest.HttpClientRequest,
    url: URL,
    path: ReadonlyArray<string>,
  ) => Effect.Effect<HttpClientResponse.HttpClientResponse, E>,
): HttpClient.HttpClient =>
  HttpClient.make((request, url) => {
    const path = url.pathname
      .split("/")
      .filter((segment) => segment !== "")
      .map(decodeURIComponent);
    return answer(request, url, path).pipe(Effect.catch((cause) => respond(request, cause)));
  }).pipe(HttpClient.mapRequestInput(HttpClientRequest.prependUrl(base)));

/**
 * The event kinds a stream query selects, or null for every kind. Repeated
 * `kinds` parameters add to one selection. `marimo` is not a kind a client
 * may select.
 */
export const kindsOf = (
  url: URL,
): Effect.Effect<ReadonlySet<string> | null, Problems.InvalidRequestProblem> => {
  const kinds = new Set(
    url.searchParams
      .getAll("kinds")
      .flatMap((value) => value.split(","))
      .filter(Boolean),
  );
  if (kinds.has("marimo")) {
    return Effect.fail(
      Problems.InvalidRequestProblem.make({
        detail: "kinds lists marimo, which is not an event kind",
      }),
    );
  }
  return Effect.succeed(kinds.size === 0 ? null : kinds);
};

/** One stream event, as a host writes it. */
export interface Event {
  readonly event: string;
  readonly id?: string | undefined;
  readonly data: unknown;
}

/** `event` as a server-sent event, with its data as JSON. */
export const frame = (event: Event): string =>
  Sse.encoder.write({
    _tag: "Event",
    event: event.event,
    id: event.id,
    data: JSON.stringify(event.data),
  });

/** How long a stream waits between heartbeat comments. */
const HEARTBEAT = "15 seconds";

const heartbeat = Stream.tick(HEARTBEAT).pipe(
  Stream.drop(1),
  Stream.map(() => ": ping\n\n"),
);

/**
 * The response to `request` that streams `events`, with a heartbeat comment
 * every 15 seconds until `events` ends.
 */
export const eventStream = <E>(
  request: HttpClientRequest.HttpClientRequest,
  events: Stream.Stream<string, E>,
): HttpClientResponse.HttpClientResponse =>
  HttpServerResponse.toClientResponse(
    HttpServerResponse.stream(
      Stream.merge(events, heartbeat, { haltStrategy: "left" }).pipe(Stream.encodeText),
      { contentType: "text/event-stream", headers: { "cache-control": "no-store" } },
    ),
    { request },
  );
