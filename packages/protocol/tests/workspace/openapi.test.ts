import * as Host from "@marimo-team/host-protocol/Host";
import { OpenApi } from "effect/http-api";
import { expect, test } from "vite-plus/test";

import * as Workspace from "../../src/Workspace.ts";

const document = OpenApi.fromApi(Workspace.Api, { referencePolicy: Host.referencePolicy });
const methods = ["get", "post", "put", "patch", "delete"] as const;
const operations = Object.entries(document.paths).flatMap(([path, item]) =>
  methods.flatMap((method) => {
    const operation = item[method];
    return operation === undefined ? [] : [{ path, method, operation }];
  }),
);

test("names every route by its operation", () => {
  expect(
    operations.map(({ path, method, operation }) => [
      operation.operationId,
      method.toUpperCase(),
      path,
    ]),
  ).toEqual(
    expect.arrayContaining([
      ["workspace.read", "GET", "/workspace"],
      ["workspace.events", "GET", "/events"],
      ["provider.list", "GET", "/providers"],
      ["starter.list", "GET", "/starters"],
      ["starter.preview", "GET", "/starters/{starter_id}/preview"],
      ["source.list", "GET", "/sources"],
      ["source.add", "POST", "/sources"],
      ["source.open", "POST", "/sources/open"],
      ["view.list", "GET", "/views"],
      ["view.create", "POST", "/views"],
      ["view.read", "GET", "/views/{view_name}"],
      ["view.update", "PATCH", "/views/{view_name}"],
      ["view.delete", "DELETE", "/views/{view_name}"],
      ["view.launch", "POST", "/views/{view_name}/launches"],
      ["build.list", "GET", "/builds"],
      ["document.list", "GET", "/views/{view_name}/documents"],
      ["document.read", "GET", "/views/{view_name}/documents/{path}"],
      ["document.write", "PUT", "/views/{view_name}/documents/{path}"],
    ]),
  );
  expect(operations).toHaveLength(18);
});

test("requires the browser session on every route", () => {
  for (const { path, method, operation } of operations) {
    expect({ path, method, security: operation.security }).toEqual({
      path,
      method,
      security: [{ session: [] }],
    });
  }
  expect(document.components.securitySchemes).toEqual({
    session: expect.objectContaining({ type: "apiKey", in: "cookie" }),
  });
});

const headers = ({ operation }: (typeof operations)[number]) =>
  (operation.parameters ?? []).flatMap((parameter) =>
    "in" in parameter && parameter.in === "header" && "name" in parameter ? [parameter.name] : [],
  );

test("keys every mutation and binds it to the state the client read", () => {
  for (const operation of operations.filter(({ method }) => method !== "get")) {
    expect(headers(operation)).toEqual(expect.arrayContaining(["idempotency-key", "if-match"]));
  }
});

test("leaves reads unkeyed", () => {
  for (const operation of operations.filter(({ method }) => method === "get")) {
    expect(headers(operation)).not.toContain("idempotency-key");
  }
});

test("answers a stale precondition with the current state", () => {
  const stale = Object.fromEntries(
    operations
      .filter(({ operation }) => operation.responses["412"] !== undefined)
      .map(({ operation }) => [operation.operationId, operation.responses["412"]]),
  );
  expect(Object.keys(stale).toSorted()).toEqual([
    "document.write",
    "source.add",
    "source.open",
    "view.create",
    "view.delete",
    "view.launch",
    "view.update",
  ]);
  const schemas = document.components.schemas;
  expect(schemas.SourceConflictProblem?.required).toEqual(
    expect.arrayContaining(["document", "status", "title", "type"]),
  );
  expect(schemas.ViewChangedProblem?.required).toEqual(expect.arrayContaining(["view"]));
  expect(schemas.WorkspaceChangedProblem?.required).toEqual(expect.arrayContaining(["workspace"]));
});

test("closes request bodies and keeps responses open", () => {
  const closed = Object.entries(document.components.schemas)
    .filter(([, schema]) => schema.additionalProperties === false)
    .map(([name]) => name);
  expect(closed.toSorted()).toEqual([
    "AddSourceRequest",
    "CreateViewRequest",
    "OpenSourceRequest",
    "UpdateViewRequest",
    "WriteDocumentRequest",
  ]);
});
