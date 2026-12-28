import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema } from "effect";
import { readFileSync, readdirSync } from "node:fs";
import { expect, test } from "vite-plus/test";

import * as Lens from "../../src/experimental/Lens.ts";
import * as Values from "../../src/experimental/Values.ts";
import * as Widgets from "../../src/experimental/Widgets.ts";

const root = new URL("../../../../protocols/studio/", import.meta.url);
const read = (name: string) =>
  Schema.decodeSync(Schema.fromJsonString(Schema.Json))(readFileSync(new URL(name, root), "utf8"));

// Hosts reject unknown members of request bodies and clients ignore them in responses.
const strict = { onExcessProperty: "error" } as const;
const requests = new Set<Schema.Top>([Widgets.WidgetRequest]);

const examples = new Map<string, Schema.Codec<unknown, unknown>>(
  Object.entries({
    "values/fixtures/value-media.json": Values.ValueAnswer,
    "values/fixtures/value-handle.json": Values.ValueAnswer,
    "values/fixtures/value-image.json": Values.ValueAnswer,
    "widgets/fixtures/set-values-request.json": Widgets.WidgetRequest,
    "widgets/fixtures/set-controls-request.json": Widgets.WidgetRequest,
    "widgets/fixtures/model-update-request.json": Widgets.WidgetRequest,
    "widgets/fixtures/model-custom-request.json": Widgets.WidgetRequest,
    "widgets/fixtures/invoke-request.json": Widgets.WidgetRequest,
    "widgets/fixtures/send-response.json": S.Runtime,
    "widgets/fixtures/state.json": Widgets.WidgetState,
    "widgets/fixtures/widget-message.json": Widgets.WidgetMessage,
    "lens/fixtures/dock.json": Lens.LensDock,
    "lens/fixtures/no-lens.json": Lens.LensDock,
    "lens/fixtures/not-installed.json": Lens.LensDock,
  }),
);

const cases = new Map<string, Schema.Codec<unknown, unknown>>([
  ["ValueAnswer", Values.ValueAnswer],
  ["WidgetRequest", Widgets.WidgetRequest],
]);

const Cases = Schema.Array(
  Schema.Struct({
    name: Schema.String,
    schema: Schema.String,
    body: Schema.Json,
    valid: Schema.Boolean,
  }),
);
const table = (name: string) => Schema.decodeUnknownSync(Cases)(read(name));

test.each([...examples])("round-trips %s", (name, schema) => {
  const input = read(name);
  const decoded = Schema.decodeSync(schema, requests.has(schema) ? strict : undefined)(input);
  expect(Schema.encodeSync(schema)(decoded)).toEqual(input);
});

const problem = Schema.Union([
  Problems.Problem,
  Values.NotAcceptableProblem,
  Values.TooLargeProblem,
  Values.NondeterministicProblem,
  Values.ReadFailedProblem,
]);

test.each(
  [
    "values/fixtures/problems/",
    "values/fixtures/media/problems/",
    "widgets/fixtures/problems/",
    "lens/fixtures/problems/",
  ].flatMap((directory) => readdirSync(new URL(directory, root)).map((file) => directory + file)),
)("decodes problem %s", (name) => {
  const input = read(name);
  expect(Schema.encodeSync(problem)(Schema.decodeUnknownSync(problem)(input))).toEqual(input);
});

test.each([
  ...table("values/conformance/cases/value-answers.json"),
  ...table("widgets/conformance/cases/widget-requests.json"),
])("$schema: $name", ({ schema: name, body, valid }) => {
  const schema = cases.get(name);
  if (schema === undefined) {
    throw new Error(`No schema for ${name}`);
  }
  const decoded = Schema.decodeResult(schema, requests.has(schema) ? strict : undefined)(body);
  expect(decoded).toMatchObject({ _tag: valid ? "Success" : "Failure" });
});
