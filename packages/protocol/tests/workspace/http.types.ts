import type { Stream } from "effect";
import type { HttpApiClient } from "effect/http-api";

import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Effect } from "effect";
import { HttpApiBuilder } from "effect/http-api";
import { expectTypeOf } from "vite-plus/test";

import * as View from "../../src/View.ts";
import * as Workspace from "../../src/Workspace.ts";

HttpApiBuilder.handler(
  Workspace.Api,
  "Workspace",
  "writeDocument",
  ({ params, headers, payload }) => {
    expectTypeOf(params.viewName).toEqualTypeOf<typeof View.ViewName.Type>();
    expectTypeOf(params.path).toEqualTypeOf<typeof Workspace.DocumentPath.Type>();
    expectTypeOf(headers.idempotencyKey).toEqualTypeOf<string>();
    expectTypeOf(headers.ifMatch).toEqualTypeOf<typeof S.Etag.Type>();
    expectTypeOf(payload).toEqualTypeOf<typeof Workspace.WriteDocumentRequest.Type>();
    return Effect.die("Type check only");
  },
);

HttpApiBuilder.handler(Workspace.Api, "Workspace", "writeDocument", () =>
  // @ts-expect-error A stale document answers its own problem, not the host's.
  Effect.fail(Problems.PreconditionFailedProblem.make({ index: 0, cell: null, document: null })),
);

HttpApiBuilder.handler(Workspace.Api, "Workspace", "readView", () =>
  // @ts-expect-error A read cannot answer a precondition problem.
  Effect.fail(Workspace.ViewChangedProblem.make({ view: null })),
);

export function checkClient(client: HttpApiClient.ForApi<typeof Workspace.ClientApi>) {
  const viewName = View.ViewName.make("report");
  const ifMatch = S.Etag.make("a41b7c");

  expectTypeOf(client.Workspace.listViews()).toExtend<
    Effect.Effect<typeof Workspace.ViewList.Type, unknown>
  >();
  expectTypeOf(client.Workspace.events({ headers: {} })).toExtend<
    Effect.Effect<Stream.Stream<Workspace.ClientStreamEvent, unknown>, unknown>
  >();
  expectTypeOf(
    client.Workspace.readDocument({
      params: { viewName, path: Workspace.DocumentPath.make("index.html") },
    }),
  ).toExtend<Effect.Effect<typeof Workspace.DocumentContent.Type, unknown>>();

  client.Workspace.updateView({
    params: { viewName },
    headers: { idempotencyKey: "6f1c2b", ifMatch },
    payload: { default: true },
  });
  client.Workspace.updateView({
    params: { viewName },
    // @ts-expect-error A view mutation names the view etag it read.
    headers: { idempotencyKey: "6f1c2b" },
    payload: {},
  });
  client.Workspace.updateView({
    params: { viewName },
    headers: { idempotencyKey: "6f1c2b", ifMatch },
    // @ts-expect-error A view cannot be made not the default; another view is.
    payload: { default: false },
  });
  // @ts-expect-error View names are branded, not plain strings.
  client.Workspace.readView({ params: { viewName: "report" } });
}
