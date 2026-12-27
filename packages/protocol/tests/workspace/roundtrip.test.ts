import { describe, it } from "@effect/vitest";
import { Schema } from "effect";

import * as View from "../../src/View.ts";
import * as Workspace from "../../src/Workspace.ts";

const records = {
  ClientStreamEvent: Workspace.ClientStreamEvent,
  View: View.View,
  Build: Workspace.Build,
  DocumentContent: Workspace.DocumentContent,
  CreateViewRequest: Workspace.CreateViewRequest,
  Problem: Workspace.Problem,
} satisfies Record<string, Schema.Codec<unknown, unknown>>;

describe("workspace records", () => {
  for (const [name, schema] of Object.entries(records) as Array<
    [string, Schema.Codec<unknown, unknown>]
  >) {
    const json = Schema.fromJsonString(schema);
    const encode = Schema.encodeSync(json);
    const decode = Schema.decodeUnknownSync(json);
    const equivalent = Schema.toEquivalence(schema);
    it.prop(`a ${name} survives encoding, JSON, and decoding`, [schema], ([value]) =>
      equivalent(decode(encode(value)), value),
    );
  }
});
