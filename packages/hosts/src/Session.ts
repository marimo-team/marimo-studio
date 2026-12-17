/**
 * The `server` host: a view page's requests to the Studio API that its
 * gateway serves beside the view.
 *
 * The browser's session cookie authenticates each request, so requests stay
 * on the page's own origin and follow no redirect.
 *
 * @module
 */
import { Effect, Layer } from "effect";
import { HttpClient, HttpClientRequest } from "effect/http";

import { fetchLayer } from "./internal/edge.ts";

export interface Options {
  /** The view's API base, such as `http://127.0.0.1:8123/report/api/marimo/v1/`. */
  readonly baseUrl: URL;
}

export const layer = (options: Options): Layer.Layer<HttpClient.HttpClient> =>
  Layer.effect(
    HttpClient.HttpClient,
    Effect.map(HttpClient.HttpClient, (client) =>
      client.pipe(HttpClient.mapRequestInput(HttpClientRequest.prependUrl(options.baseUrl.href))),
    ),
  ).pipe(Layer.provide(fetchLayer));
