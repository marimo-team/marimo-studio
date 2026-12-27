import type { Cause } from "effect";

import { Context, Effect, Layer, Queue, Stream } from "effect";
import { HttpClient, HttpClientRequest, HttpServerResponse } from "effect/http";
import { AtomRegistry } from "effect/reactivity";

import * as ViewStream from "../src/ViewStream.ts";

/** The `data` of a `view` event for view `report` at `revision`. */
export const view = (revision: string | null) =>
  JSON.stringify({
    view: {
      name: "report",
      etag: "a41b7c",
      provider: "vanilla",
      default: true,
      url: "/report/",
      revision,
    },
  });

export interface Interface {
  /** The cursor the next connection resumes from, once the client opens it. */
  readonly connected: Effect.Effect<string | null>;
  /** The connections the client opened. */
  readonly opened: () => number;
  /** The recorded states each connection asked for. */
  readonly states: () => ReadonlyArray<ReadonlyArray<string>>;
  /** The connections the client closed. */
  readonly closed: () => number;
  /** Write SSE frames to the newest connection. */
  readonly send: (...frames: ReadonlyArray<string>) => Effect.Effect<void>;
  /** End the newest connection. */
  readonly drop: Effect.Effect<void>;
}

/** A view page's stream, which serves one connection at a time. */
export class ViewServer extends Context.Service<ViewServer, Interface>()(
  "@marimo-studio/presentation/tests/view-server/ViewServer",
) {}

/** The server, and the page's `ViewStream` over it, for a page that shows `states`. */
export const showing = (states?: ViewStream.States) =>
  Layer.effectContext(
    Effect.gen(function* () {
      const connections = yield* Queue.unbounded<string | null>();
      const queries: Array<ReadonlyArray<string>> = [];
      const opened: Array<Queue.Queue<string, Cause.Done>> = [];
      let closed = 0;
      const http = HttpClient.make((request) =>
        Effect.gen(function* () {
          const frames = yield* Queue.unbounded<string, Cause.Done>();
          opened.push(frames);
          queries.push(
            request.urlParams.params.flatMap(([name, value]) =>
              name === "state" && typeof value === "string" ? [value] : [],
            ),
          );
          yield* Queue.offer(connections, request.headers["last-event-id"] ?? null);
          const body = Stream.fromQueue(frames).pipe(
            Stream.encodeText,
            Stream.ensuring(Effect.sync(() => closed++)),
          );
          return HttpServerResponse.toClientResponse(
            HttpServerResponse.stream(body, { contentType: "text/event-stream" }),
            { request },
          );
        }),
      ).pipe(HttpClient.mapRequestInput(HttpClientRequest.prependUrl("http://view.test/report")));
      const newest = Effect.suspend(() => {
        const frames = opened.at(-1);
        return frames === undefined ? Effect.die("No stream is open") : Effect.succeed(frames);
      });
      const page = yield* Layer.build(
        ViewStream.layer(states).pipe(
          Layer.provide(Layer.succeed(HttpClient.HttpClient, http)),
          Layer.provideMerge(AtomRegistry.layer),
        ),
      );
      return page.pipe(
        Context.add(
          ViewServer,
          ViewServer.of({
            connected: Queue.take(connections),
            opened: () => opened.length,
            states: () => queries,
            closed: () => closed,
            send: (...frames) =>
              Effect.flatMap(newest, (queue) => Effect.asVoid(Queue.offerAll(queue, frames))),
            drop: Effect.flatMap(newest, (queue) => Effect.asVoid(Queue.end(queue))),
          }),
        ),
      );
    }),
  );

export const layer = showing();
