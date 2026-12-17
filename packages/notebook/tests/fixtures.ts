import * as Client from "@marimo-studio/protocol/Client";
import { Schema } from "effect";
import { readFileSync } from "node:fs";

import * as State from "../src/State.ts";

const decode = Schema.decodeUnknownSync(Client.NotebookEvent);

/** A stream event as an SSE frame carries it, with `data` parsed. */
interface Frame {
  event: string | undefined;
  data: Schema.Json;
  id?: string;
}

/** The events of an SSE capture in `fixtures/`, decoded as a client decodes them. */
export function events(name: string): Array<Client.NotebookEvent> {
  const text = readFileSync(new URL(`fixtures/${name}`, import.meta.url), "utf8");
  return text
    .split(/\n\n+/)
    .map((frame) => frame.split("\n").filter((line) => line !== "" && !line.startsWith(":")))
    .filter((lines) => lines.length > 0)
    .map((lines) => {
      const field = (name: string) =>
        lines
          .find((line) => line.startsWith(`${name}:`))
          ?.slice(name.length + 1)
          .trim();
      const frame: Frame = {
        event: field("event"),
        data: Schema.decodeUnknownSync(Schema.Json)(JSON.parse(field("data") ?? "null")),
      };
      const id = field("id");
      if (id !== undefined) {
        frame.id = id;
      }
      return decode(frame);
    });
}

/** Fold `events` into records, starting from `records`. */
export function fold(
  sequence: ReadonlyArray<Client.NotebookEvent>,
  records: State.Records = State.initial(),
): State.Records {
  return sequence.reduce(State.reduce, records);
}

/** A wire event decoded as a client decodes it. */
export function event(name: string, data: Schema.Json, id?: string): Client.NotebookEvent {
  const frame: Frame = { event: name, data };
  if (id !== undefined) {
    frame.id = id;
  }
  return decode(frame);
}
