import type { Stream } from "effect";
import type { HttpApiClient } from "effect/http-api";

import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Effect } from "effect";
import { HttpApiBuilder } from "effect/http-api";
import { expectTypeOf } from "vite-plus/test";

import type * as Values from "../../src/experimental/Values.ts";
import type * as Widgets from "../../src/experimental/Widgets.ts";

import { MediaId } from "../../src/experimental/Values.ts";
import * as Studio from "../../src/Studio.ts";

HttpApiBuilder.handler(Studio.Api, "Notebook", "readValue", ({ params, query }) => {
  expectTypeOf(params.notebookId).toEqualTypeOf<typeof S.NotebookId.Type>();
  expectTypeOf(params.name).toEqualTypeOf<string>();
  expectTypeOf(query.accept).toEqualTypeOf<string | undefined>();
  return Effect.die("Type check only");
});

HttpApiBuilder.handler(Studio.Api, "Notebook", "sendWidget", ({ headers, payload }) => {
  expectTypeOf(headers.idempotencyKey).toEqualTypeOf<string>();
  expectTypeOf(payload).toEqualTypeOf<typeof Widgets.WidgetRequest.Type>();
  return Effect.die("Type check only");
});

HttpApiBuilder.handler(Studio.Api, "Notebook", "readWidgets", () =>
  // @ts-expect-error A widget read answers the widget state, not the runtime.
  Effect.succeed({ id: "rt-1" }),
);

HttpApiBuilder.handler(Studio.Api, "Notebook", "readValue", () =>
  // @ts-expect-error A value read cannot answer a problem its route does not declare.
  Effect.fail(Problems.MethodNotAllowedProblem.make()),
);

export function checkClient(client: HttpApiClient.ForApi<typeof Studio.Api>) {
  const params = { notebookId: S.NotebookId.make("nb-123") };

  expectTypeOf(
    client.Notebook.readValue({ params: { ...params, name: "order-counts" }, query: {} }),
  ).toExtend<Effect.Effect<typeof Values.ValueAnswer.Type, unknown>>();
  expectTypeOf(
    client.Notebook.readMedia({ params: { ...params, mediaId: MediaId.make("m1") } }),
  ).toExtend<Effect.Effect<Stream.Stream<Uint8Array, unknown>, unknown>>();
  expectTypeOf(client.Notebook.readWidgets({ params })).toExtend<
    Effect.Effect<typeof Widgets.WidgetState.Type, unknown>
  >();

  client.Notebook.sendWidget({
    params,
    headers: { idempotencyKey: "6f1c2b" },
    query: { runtimeId: S.RuntimeId.make("rt-1") },
    payload: { kind: "set_values", values: { "Xref-0": 55 } },
  });
  client.Notebook.sendWidget({
    params,
    query: {},
    // @ts-expect-error Widget requests require an idempotency key.
    headers: {},
    payload: { kind: "set_values", values: {} },
  });
  client.Notebook.sendWidget({
    params,
    headers: { idempotencyKey: "6f1c2b" },
    query: {},
    // @ts-expect-error A function call carries no caller id; the key identifies it.
    payload: { kind: "invoke", call: "c1", namespace: "Hstk-0", name: "search", args: {} },
  });
  // @ts-expect-error A value read names the value.
  client.Notebook.readValue({ params, query: {} });
  // @ts-expect-error A value read carries media preferences, never code.
  client.Notebook.readValue({ params: { ...params, name: "orders" }, query: { transform: "x" } });
  // @ts-expect-error Media ids are branded, not plain strings.
  client.Notebook.readMedia({ params: { ...params, mediaId: "m1" } });
}
