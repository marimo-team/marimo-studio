import { it } from "@effect/vitest";
import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Effect, Layer, Schema } from "effect";
import { FetchHttpClient } from "effect/http";
import { HttpApiClient } from "effect/http-api";
import { readFileSync } from "node:fs";
import { expect } from "vite-plus/test";

import * as View from "../../src/View.ts";
import * as Workspace from "../../src/Workspace.ts";

const fixture = (name: string) =>
  Schema.decodeUnknownSync(Schema.Json)(
    JSON.parse(
      readFileSync(
        new URL(`../../../../protocols/workspace/fixtures/${name}`, import.meta.url),
        "utf8",
      ),
    ),
  );

// A gateway that answers every request with `status` and `body`.
const answering = (status: number, body: Schema.Json) => {
  const requests: Array<Request> = [];
  const fetch: typeof globalThis.fetch = async (input, init) => {
    requests.push(new Request(input, init));
    return new Response(JSON.stringify(body), {
      status,
      headers: {
        "Content-Type": status < 400 ? "application/json" : "application/problem+json",
      },
    });
  };
  const layer = FetchHttpClient.layer.pipe(
    Layer.provide(Layer.succeed(FetchHttpClient.Fetch, fetch)),
  );
  return { requests, layer };
};

const client = HttpApiClient.make(Workspace.ClientApi, {
  baseUrl: `http://localhost${Workspace.BASE_PATH}`,
});

it.effect("a stale write fails with the document as it now is", () =>
  Effect.gen(function* () {
    const conflict = fixture("problems/source-conflict.json");
    const { document } = yield* Schema.decodeUnknownEffect(
      Schema.Struct({ document: Schema.Struct({ content: Schema.String }) }),
    )(conflict);
    const { requests, layer } = answering(412, conflict);

    const error = yield* Effect.flatMap(client, (api) =>
      api.Workspace.writeDocument({
        params: {
          viewName: View.ViewName.make("report"),
          path: Workspace.DocumentPath.make("src/app.js"),
        },
        headers: { idempotencyKey: "6f1c2b", ifMatch: S.Etag.make("sha256:e3b0c442") },
        payload: { content: "x" },
      }),
    ).pipe(Effect.flip, Effect.provide(layer));

    const [request] = requests;
    expect(request?.method).toBe("PUT");
    expect(request?.url).toBe("http://localhost/api/views/report/documents/src%2Fapp.js");
    expect(request?.headers.get("if-match")).toBe("sha256:e3b0c442");
    expect(request?.headers.get("idempotency-key")).toBe("6f1c2b");
    expect(Schema.is(Workspace.SourceConflictProblem)(error) && error.document?.content).toBe(
      document.content,
    );
  }),
);

it.effect("a request without the session fails as unauthorized", () =>
  Effect.gen(function* () {
    const { layer } = answering(401, {
      type: "urn:marimo:problem:unauthorized",
      title: "Unauthorized",
      status: 401,
    });

    const error = yield* Effect.flatMap(client, (api) => api.Workspace.listViews()).pipe(
      Effect.flip,
      Effect.provide(layer),
    );

    expect(Schema.is(Problems.UnauthorizedProblem)(error)).toBe(true);
  }),
);
