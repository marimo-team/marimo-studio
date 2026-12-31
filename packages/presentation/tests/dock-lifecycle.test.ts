import { describe, it } from "@effect/vitest";
import * as Widgets from "@marimo-studio/notebook/Widgets";
import * as Overlay from "@marimo-studio/protocol/experimental/Widgets";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema } from "effect";

import * as Dock from "../src/dock/Lifecycle.ts";
import { closed, lens, lens02, opened } from "./fake-notebook.ts";

/** What happens to the kernel and to the page that follows it. */
const Command = Schema.Union([
  Schema.TaggedStruct("Open", { kind: Schema.Literals(["0.3", "0.2", "other"]) }),
  Schema.TaggedStruct("Close", { index: Schema.Literals([0, 1, 2]) }),
  Schema.TaggedStruct("Restart", {}),
  Schema.TaggedStruct("End", {}),
  Schema.TaggedStruct("Reset", {}),
  Schema.TaggedStruct("Read", {}),
  Schema.TaggedStruct("StaleRead", {}),
]);
type Command = typeof Command.Type;

const decodeState = Schema.decodeUnknownSync(Overlay.WidgetState);
const decodeRuntimeId = Schema.decodeUnknownSync(S.RuntimeId);

const states = { "0.3": lens, "0.2": lens02, other: { count: 0 } } as const;

interface Model {
  readonly id: string;
  readonly kind: keyof typeof states;
}

/**
 * Drive the kernel and the page's lifecycle together. The stream carries each
 * model that opens or closes once the page has read the runtime's widgets.
 * After every step the page docks the oldest open Lens of the kernel, and none
 * while the notebook has no runtime or its widgets are unread. A `reset` leaves
 * the dock as it was until the next read.
 */
const model = (commands: ReadonlyArray<Command>): boolean => {
  let state = Dock.initial;
  let ids = 0;
  let runtime: string | null = null;
  let open: Array<Model> = [];
  // The runtime whose widgets the page read last.
  let read: string | null = null;

  const widgets = (event: Widgets.Event) => {
    state = Dock.transition(state, Dock.Message.Widgets({ event }));
  };
  const synced = (runtimeId: string, models: ReadonlyArray<Model>) => {
    read = runtimeId;
    widgets(
      Widgets.Event.Synced({
        state: decodeState({
          runtime_id: runtimeId,
          values: {},
          models: models.map(({ id, kind }) => opened(id, states[kind])),
        }),
      }),
    );
  };
  const message = (body: Schema.Json) => {
    if (runtime !== null && read === runtime) {
      widgets(
        Widgets.Event.Message({
          runtimeId: decodeRuntimeId(runtime),
          requestId: null,
          message: body,
        }),
      );
    }
  };
  const follow = (runtimeId: string | null) => {
    runtime = runtimeId;
    open = [];
    state = Dock.transition(state, Dock.Message.Runtime({ runtimeId }));
  };

  for (const command of commands) {
    switch (command._tag) {
      case "Open": {
        if (runtime !== null) {
          const next = { id: `m-${(ids += 1)}`, kind: command.kind };
          open = [...open, next];
          message(opened(next.id, states[next.kind]));
        }
        break;
      }
      case "Close": {
        const gone = open[command.index];
        if (gone !== undefined) {
          open = open.filter(({ id }) => id !== gone.id);
          message(closed(gone.id));
        }
        break;
      }
      case "Restart":
        follow(`rt-${(ids += 1)}`);
        break;
      case "End":
        follow(null);
        break;
      case "Reset":
        widgets(Widgets.Event.Reset());
        break;
      case "Read":
        if (runtime !== null) {
          synced(runtime, open);
        }
        break;
      case "StaleRead":
        synced("rt-earlier", [{ id: "m-earlier", kind: "0.3" }]);
        break;
    }
    const oldest = open.find(({ kind }) => kind !== "other")?.id ?? null;
    if (Dock.docked(state) !== (runtime !== null && read === runtime ? oldest : null)) {
      return false;
    }
  }
  return true;
};

describe("the Lens dock's lifecycle", () => {
  it.prop(
    "docks the oldest open Lens of the runtime the page follows",
    [Schema.Array(Command).check(Schema.isMaxLength(40))],
    ([commands]) => model(commands),
    { arbitrary: { runs: 10_000, size: 40 } },
  );
});
