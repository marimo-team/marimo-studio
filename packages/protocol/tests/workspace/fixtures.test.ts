import { Schema } from "effect";
import { readFileSync, readdirSync } from "node:fs";
import { expect, test } from "vite-plus/test";

import * as Render from "../../src/Render.ts";
import * as View from "../../src/View.ts";
import * as Workspace from "../../src/Workspace.ts";

const root = new URL("../../../../protocols/workspace/", import.meta.url);
const text = (name: string) => readFileSync(new URL(name, root), "utf8");
const read = (name: string) => Schema.decodeSync(Schema.fromJsonString(Schema.Json))(text(name));

// The gateway rejects unknown members of request bodies and clients ignore them in responses.
const strict = { onExcessProperty: "error" } as const;
const requests = new Map<string, Schema.Codec<unknown, unknown>>([
  ["CreateViewRequest", Workspace.CreateViewRequest],
  ["UpdateViewRequest", Workspace.UpdateViewRequest],
  ["WriteDocumentRequest", Workspace.WriteDocumentRequest],
]);
const requestSchemas = new Set<Schema.Top>(requests.values());

const examples = new Map<string, Schema.Codec<unknown, unknown>>(
  Object.entries({
    "fixtures/workspace.json": Workspace.Workspace,
    "fixtures/view.json": View.View,
    "fixtures/view-list.json": Workspace.ViewList,
    "fixtures/view-launch.json": Workspace.ViewLaunch,
    "fixtures/build-running.json": Workspace.Build,
    "fixtures/build-succeeded.json": Workspace.Build,
    "fixtures/build-failed.json": Workspace.Build,
    "fixtures/build-list.json": Workspace.BuildList,
    "fixtures/document.json": Workspace.Document,
    "fixtures/document-content.json": Workspace.DocumentContent,
    "fixtures/document-list.json": Workspace.DocumentList,
    "fixtures/render-ready.json": Render.Render,
    "fixtures/render-rendering.json": Render.Render,
    "fixtures/render-failed.json": Render.Render,
    "fixtures/provider-list.json": Workspace.ProviderList,
    "fixtures/starter-list.json": Workspace.StarterList,
    "fixtures/create-view-request.json": Workspace.CreateViewRequest,
    "fixtures/update-view-request.json": Workspace.UpdateViewRequest,
    "fixtures/write-document-request.json": Workspace.WriteDocumentRequest,
  }),
);

test("names a schema for every fixture", () => {
  const files = readdirSync(new URL("fixtures/", root)).filter((name) => name.endsWith(".json"));
  expect(files.map((name) => `fixtures/${name}`).toSorted()).toEqual(
    [...examples.keys()].toSorted(),
  );
});

test.each([...examples])("round-trips %s", (name, schema) => {
  const input = read(name);
  const decoded = Schema.decodeSync(schema, requestSchemas.has(schema) ? strict : undefined)(input);
  expect(Schema.encodeSync(schema)(decoded)).toEqual(input);
});

test.each(
  readdirSync(new URL("fixtures/problems/", root)).map((file) => `fixtures/problems/${file}`),
)("decodes problem %s", (name) => {
  const input = read(name);
  expect(
    Schema.encodeSync(Workspace.Problem)(Schema.decodeUnknownSync(Workspace.Problem)(input)),
  ).toEqual(input);
});

interface Frame {
  event: string;
  data: Schema.Json;
  id?: string;
}

const frames = (source: string) =>
  source
    .trim()
    .split("\n\n")
    .map((block) => {
      const fields = new Map(
        block.split("\n").map((line) => {
          const index = line.indexOf(": ");
          return [line.slice(0, index), line.slice(index + 2)] as const;
        }),
      );
      const frame: Frame = {
        event: fields.get("event") ?? "",
        data: JSON.parse(fields.get("data") ?? "null"),
      };
      const id = fields.get("id");
      if (id !== undefined) {
        frame.id = id;
      }
      return frame;
    });

test("decodes every frame of the example stream", () => {
  const events = frames(text("fixtures/workspace-events.sse")).map((frame) =>
    Schema.decodeUnknownSync(Workspace.StreamEvent)(frame),
  );
  const ready = events.findIndex((event) => event.event === "ready");
  expect(events.slice(0, ready).every((event) => event.id === undefined)).toBe(true);
  expect(events.slice(ready).every((event) => event.id !== undefined)).toBe(true);
});

test("a client keeps an event it does not know", () => {
  const event = Schema.decodeSync(Workspace.ClientStreamEvent)({
    event: "marimo.studio.later",
    id: "e1f3-11",
    data: { anything: true },
  });
  expect(event).toMatchObject({ _tag: "UnknownEvent", id: "e1f3-11" });
});

const Cases = Schema.Array(
  Schema.Struct({
    name: Schema.String,
    schema: Schema.String,
    body: Schema.Json,
    valid: Schema.Boolean,
  }),
);

test.each(Schema.decodeUnknownSync(Cases)(read("cases/requests.json")))(
  "$schema: $name",
  ({ schema: name, body, valid }) => {
    const schema = requests.get(name);
    if (schema === undefined) {
      throw new Error(`No schema for ${name}`);
    }
    const decoded = Schema.decodeResult(schema, strict)(body);
    expect(decoded).toMatchObject({ _tag: valid ? "Success" : "Failure" });
  },
);

test.each(["render-ready", "render-rendering", "render-failed"])(
  "a view page's stream carries %s as a render event",
  (name) => {
    const event = Schema.decodeUnknownSync(View.ViewStreamEvent)({
      event: "render",
      id: "e1f3-9",
      data: { render: read(`fixtures/${name}.json`) },
    });
    expect(event.event).toBe("render");
  },
);

test.each(Schema.decodeUnknownSync(Cases)(read("cases/renders.json")))(
  "$schema: $name",
  ({ body, valid }) => {
    const decoded = Schema.decodeUnknownResult(Render.Render)(body);
    expect(decoded).toMatchObject({ _tag: valid ? "Success" : "Failure" });
  },
);
