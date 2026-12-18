import { it } from "@effect/vitest";
import { Effect, Layer } from "effect";
import { FetchHttpClient, HttpClient } from "effect/http";
import { expect } from "vite-plus/test";

import * as Session from "../src/Session.ts";
import { filtered } from "./transport-contract.ts";

/** The session host below `baseUrl`, reaching its server through `fetch`. */
const session = (baseUrl: string, fetch: typeof globalThis.fetch) =>
  Session.layer({ baseUrl: new URL(baseUrl) }).pipe(
    Layer.provide(Layer.succeed(FetchHttpClient.Fetch, fetch)),
  );

it.effect(
  "sends same-origin requests below the view's API base without following redirects",
  () => {
    const requests: Array<Request> = [];
    const fetch: typeof globalThis.fetch = async (input, init) => {
      requests.push(new Request(input, init));
      return new Response("{}", { headers: { "content-type": "application/json" } });
    };
    return Effect.gen(function* () {
      yield* HttpClient.get("/notebooks/nb-1/events");
      expect(requests).toHaveLength(1);
      expect(requests[0]?.url).toBe(
        "http://studio.test/report/api/marimo/v1/notebooks/nb-1/events",
      );
      expect(requests[0]).toMatchObject({ credentials: "same-origin", redirect: "error" });
    }).pipe(Effect.provide(session("http://studio.test/report/api/marimo/v1/", fetch)));
  },
);

it.effect("subscribes to one run's variable records", () => {
  const fetch: typeof globalThis.fetch = async (input) => {
    const url = new URL(new Request(input).url);
    expect(Object.fromEntries(url.searchParams)).toEqual({ kinds: "variable", run_id: "run-e1" });
    return new Response(
      'event: variable\ndata: {"variable":{"name":"days"}}\n\nevent: ready\ndata: {}\n\n',
      { headers: { "content-type": "text/event-stream" } },
    );
  };
  return Effect.flatMap(HttpClient.HttpClient, (http) => filtered(http, "n1")).pipe(
    Effect.provide(session("http://studio.test/report/", fetch)),
  );
});
