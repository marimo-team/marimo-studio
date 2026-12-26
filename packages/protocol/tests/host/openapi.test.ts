import * as Host from "@marimo-team/host-protocol/Host";
import { OpenApi } from "effect/http-api";
import { expect, test } from "vite-plus/test";

import * as Operations from "../../src/Operations.ts";
import * as Studio from "../../src/Studio.ts";

const options = { referencePolicy: Host.referencePolicy };
const stable = OpenApi.fromApi(Host.Api, options);
const studio = OpenApi.fromApi(Studio.Api, options);
const methods = ["get", "post", "put", "patch", "delete"] as const;

const operations = (document: typeof studio, paths: Iterable<string>) =>
  [...paths].flatMap((path) =>
    methods.flatMap((method) => {
      const operation = document.paths[path]?.[method];
      return operation === undefined ? [] : [{ path, method, operation }];
    }),
  );

const studioPaths = Object.keys(studio.paths).filter((path) => !(path in stable.paths));

test("keeps every stable path and component unchanged", () => {
  for (const [path, item] of Object.entries(stable.paths)) {
    expect(studio.paths[path]).toEqual(item);
  }
  for (const [name, schema] of Object.entries(stable.components.schemas)) {
    expect(studio.components.schemas[name]).toEqual(schema);
  }
  expect(studio.components.securitySchemes).toEqual(stable.components.securitySchemes);
});

test("adds only Studio's paths and components", () => {
  expect(studioPaths.toSorted()).toEqual([
    "/notebooks/{notebook_id}/runtime/studio/widgets",
    "/notebooks/{notebook_id}/runtime/studio/widgets/send",
    "/notebooks/{notebook_id}/studio/lens",
    "/notebooks/{notebook_id}/studio/media/{media_id}",
    "/notebooks/{notebook_id}/studio/values/{name}",
  ]);
  expect(
    Object.keys(studio.components.schemas)
      .filter((name) => !(name in stable.components.schemas))
      .toSorted(),
  ).toEqual([
    "InvokeFunction",
    "LensDock",
    "MediaId",
    "MediaMetadata",
    "ModelCustom",
    "ModelId",
    "ModelMessage",
    "ModelUpdate",
    "NondeterministicProblem",
    "NotAcceptableProblem",
    "ReadFailedProblem",
    "SendModelMessage",
    "SetControls",
    "SetValues",
    "TooLargeProblem",
    "ValueAnswer",
    "ValueContent",
    "ValueHandle",
    "ValueMedia",
    "ValueName",
    "WidgetMessage",
    "WidgetRequest",
    "WidgetState",
  ]);
});

test("names each Studio route by its operation", () => {
  expect(
    new Set(operations(studio, studioPaths).map(({ operation }) => operation.operationId)),
  ).toEqual(new Set([undefined, ...Operations.all]));
});

test("requires the host token on every Studio route", () => {
  for (const { path, method, operation } of operations(studio, studioPaths)) {
    expect({ path, method, security: operation.security }).toEqual({
      path,
      method,
      security: [{ hostToken: [] }],
    });
  }
});

test("closes Studio's request bodies and keeps its responses open", () => {
  const closed = Object.entries(studio.components.schemas)
    .filter(
      ([name, schema]) =>
        !(name in stable.components.schemas) && schema.additionalProperties === false,
    )
    .map(([name]) => name);
  expect(closed.toSorted()).toEqual([
    "InvokeFunction",
    "ModelCustom",
    "ModelUpdate",
    "SendModelMessage",
    "SetControls",
    "SetValues",
  ]);
});
