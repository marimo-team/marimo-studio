import { it } from "@effect/vitest";
import { Arbitrary, Schema } from "effect";
import { expect } from "vite-plus/test";

import type { WireEvent } from "./fixtures.ts";

import * as State from "../src/State.ts";
import { build, document, fold, view, workspace } from "./fixtures.ts";

const Name = Schema.Literals(["report", "draft"]);
const Revision = Schema.Literals(["sha256:1", "sha256:2"]);

/** The workspace stream's events over two views, each with documents and a build. */
const Event = Schema.Union([
  Schema.TaggedStruct("View", { name: Name, revision: Revision }),
  Schema.TaggedStruct("Document", {
    view: Name,
    path: Schema.Literals(["index.html", "view.toml"]),
    revision: Revision,
  }),
  Schema.TaggedStruct("Build", { view: Name }),
  Schema.TaggedStruct("Workspace", { defaultView: Name }),
  Schema.TaggedStruct("ViewRemoved", { id: Name }),
  Schema.TaggedStruct("DocumentRemoved", {
    id: Schema.Literals(["report/index.html", "draft/index.html", "draft/view.toml"]),
  }),
  Schema.TaggedStruct("BuildRemoved", { view: Name }),
  Schema.TaggedStruct("Reset", {}),
  Schema.TaggedStruct("Ready", {}),
]);

const wire = (event: typeof Event.Type): WireEvent => {
  switch (event._tag) {
    case "View":
      return {
        event: "view",
        data: {
          view: view({
            name: event.name,
            url: `/${event.name}/`,
            default: event.name === "report",
            revision: event.revision,
          }),
        },
      };
    case "Document":
      return {
        event: "document",
        data: {
          document: document({
            id: `${event.view}/${event.path}`,
            view: event.view,
            path: event.path,
            revision: event.revision,
          }),
        },
      };
    case "Build":
      return {
        event: "build",
        data: { build: build({ id: `b-${event.view}`, view: event.view }) },
      };
    case "Workspace":
      return {
        event: "workspace",
        data: { workspace: workspace({ default_view: event.defaultView }) },
      };
    case "ViewRemoved":
      return { event: "view.removed", data: { id: event.id } };
    case "DocumentRemoved":
      return { event: "document.removed", data: { id: event.id } };
    case "BuildRemoved":
      return { event: "build.removed", data: { id: `b-${event.view}` } };
    case "Reset":
      return { event: "reset", data: {} };
    case "Ready":
      return { event: "ready", id: "c-1", data: {} };
  }
};

const event = Arbitrary.map(Arbitrary.schema(Event), wire);
const stream = Arbitrary.map(
  Arbitrary.schema(Schema.Array(Event).check(Schema.isMaxLength(12))),
  (events) => events.map(wire),
);
const options = { arbitrary: { size: 12 } };
const unknown: WireEvent = { event: "comment", id: "c-9", data: { text: "later" } };

/** The records a reader of the state sees, in the order the maps hold them. */
const records = (state: State.State) => ({
  workspace: state.workspace,
  views: [...state.views],
  documents: [...state.documents],
  builds: [...state.builds],
});

it.prop(
  "reset starts the workspace records over",
  [stream, stream],
  ([before, after]) => {
    expect(
      records(fold([...before, { event: "reset", data: {} }, ...after])),
      "reset-forgets-history",
    ).toEqual(records(fold(after)));
  },
  options,
);

it.prop(
  "a redelivered workspace event changes nothing",
  [stream, Schema.Int.check(Schema.isBetween({ minimum: 0, maximum: 11 }))],
  ([events, index]) => {
    const at = Math.min(index, events.length);
    const repeated = [...events.slice(0, at + 1), ...events.slice(at)];
    expect(records(fold(repeated)), "redelivery-is-idempotent").toEqual(records(fold(events)));
  },
  options,
);

it.prop(
  "an event the client does not know leaves the workspace records as they are",
  [stream, Schema.Int.check(Schema.isBetween({ minimum: 0, maximum: 12 }))],
  ([events, index]) => {
    const at = Math.min(index, events.length);
    const mixed = [...events.slice(0, at), unknown, ...events.slice(at)];
    expect(records(fold(mixed)), "unknown-event-ignored").toEqual(records(fold(events)));
  },
  options,
);

it.prop(
  "reduce leaves the state it was given untouched",
  [stream, event],
  ([events, next]) => {
    const state = fold(events);
    const before = structuredClone(records(state));
    fold([next], state);
    expect(records(state), "reduce-is-pure").toEqual(before);
  },
  options,
);

it.prop(
  "removing a view removes its documents and build and keeps every other record",
  [stream, Name],
  ([events, name]) => {
    const before = fold(events);
    const after = fold([{ event: "view.removed", data: { id: name } }], before);
    const others = (state: State.State) => ({
      views: [...state.views].filter(([id]) => id !== name),
      documents: [...state.documents].filter(([, record]) => record.view !== name),
      builds: [...state.builds].filter(([, record]) => record.view !== name),
    });
    expect(
      {
        view: after.views.has(name),
        documents: State.documents(after, name).length,
        build: State.build(after, name) ?? null,
      },
      "removed-view-takes-its-records",
    ).toEqual({ view: false, documents: 0, build: null });
    expect(others(after), "removal-keeps-other-views").toEqual(others(before));
  },
  options,
);
