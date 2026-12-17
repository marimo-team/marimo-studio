/** Workspace records and streams from `protocols/workspace/fixtures/`. @module */
import * as View from "@marimo-studio/protocol/View";
import * as Api from "@marimo-studio/protocol/Workspace";
import { Schema } from "effect";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import * as State from "../src/State.ts";

const root = join(import.meta.dirname, "../../../protocols/workspace/fixtures");
const text = (name: string) => readFileSync(join(root, name), "utf8");

/** The fixture `name`, decoded with `schema`. */
export const read = <T, E>(schema: Schema.Codec<T, E>, name: string): T =>
  Schema.decodeUnknownSync(schema)(JSON.parse(text(name)));

/** The fixture `name` with `fields` replaced, as the wire carries them. */
const record =
  <T, E extends object>(schema: Schema.Codec<T, E>, name: string) =>
  (fields: Partial<E> = {}): T =>
    Schema.decodeUnknownSync(schema)({
      ...Schema.encodeSync(schema)(read(schema, name)),
      ...fields,
    });

export const view = record(View.View, "view.json");
export const workspace = record(Api.Workspace, "workspace.json");
export const document = record(Api.Document, "document.json");
export const content = record(Api.DocumentContent, "document-content.json");
export const build = record(Api.Build, "build-failed.json");

/** An event as the gateway writes it, with `data` as decoded JSON. */
export interface WireEvent {
  readonly event: string;
  readonly id?: string | undefined;
  readonly data: unknown;
}

/** A frame as a capture holds it, with `id` only when the frame has one. */
interface Frame {
  event: string;
  id?: string;
  data: unknown;
}

const decodeEvent = Schema.decodeUnknownSync(Api.ClientStreamEvent);

/** The frames of an SSE capture in the fixtures. */
export function frames(name: string): Array<WireEvent> {
  return text(name)
    .split(/\n\n+/)
    .map((frame) => frame.split("\n").filter((line) => line !== "" && !line.startsWith(":")))
    .filter((lines) => lines.length > 0)
    .map((lines) => {
      const field = (key: string) =>
        lines
          .find((line) => line.startsWith(`${key}:`))
          ?.slice(key.length + 1)
          .trim();
      const frame: Frame = {
        event: field("event") ?? "message",
        data: JSON.parse(field("data") ?? "null"),
      };
      const id = field("id");
      if (id !== undefined) {
        frame.id = id;
      }
      return frame;
    });
}

/** Fold wire events into a state, starting from `state`. */
export const fold = (events: ReadonlyArray<WireEvent>, state = State.initial()): State.State =>
  events.map((event) => decodeEvent(event)).reduce(State.reduce, state);

/** The records of a workspace snapshot. */
export interface Snapshot {
  readonly cursor?: string;
  readonly workspace?: State.Workspace;
  readonly views?: ReadonlyArray<State.View>;
  readonly documents?: ReadonlyArray<State.Document>;
  readonly builds?: ReadonlyArray<State.Build>;
}

/** A snapshot of `views` and their records, ending in `ready` with `cursor`. */
export const snapshot = (records: Snapshot): Array<WireEvent> => [
  { event: "workspace", data: { workspace: records.workspace ?? workspace() } },
  ...(records.views ?? [view()]).map((item) => ({ event: "view", data: { view: item } })),
  ...(records.documents ?? []).map((item) => ({ event: "document", data: { document: item } })),
  ...(records.builds ?? []).map((item) => ({ event: "build", data: { build: item } })),
  { event: "ready", id: records.cursor ?? "c-1", data: {} },
];
