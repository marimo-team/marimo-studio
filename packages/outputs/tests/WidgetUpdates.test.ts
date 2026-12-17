import { describe, it } from "@effect/vitest";
import * as Overlay from "@marimo-studio/protocol/experimental/Widgets";
import { Arbitrary, Option, Schema } from "effect";

import { WidgetUpdates } from "../src/internal/WidgetUpdates.ts";

const decodeState = Schema.decodeUnknownSync(Overlay.WidgetState);
const decodeUiValue = Schema.decodeUnknownOption(
  Schema.Struct({ ui_element: Schema.String, message: Schema.Struct({ value: Schema.Json }) }),
);

/**
 * What happens to one control: the page edits it to one of a few values,
 * as a checkbox or a select repeats them, the runtime applies the oldest
 * edit it has not applied and may echo its value, or a read reports the
 * runtime's value.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Edit", { value: Schema.Literals([0, 1, 2]) }),
  Schema.TaggedStruct("Apply", { echo: Schema.Boolean }),
  Schema.TaggedStruct("Read", {}),
]);
type Command = typeof Command.Type;

const CONTROL = "Xref-0";

/** While the runtime applies the page's edits in order, the page shows its newest edit. */
const showsTheNewestEdit = (commands: ReadonlyArray<Command>) => {
  const updates = new WidgetUpdates();
  let shown: Schema.Json | undefined;
  const show = (notifications: ReadonlyArray<Schema.Json>) => {
    for (const notification of notifications) {
      const update = Option.getOrUndefined(decodeUiValue(notification));
      if (update?.ui_element === CONTROL) {
        shown = update.message.value;
      }
    }
  };
  const read = (value: number) =>
    updates.sync(decodeState({ runtime_id: "rt-1", values: { [CONTROL]: value }, models: [] }));

  let runtime = 0;
  const edits: Array<number> = [];
  let applied = 0;
  show(read(runtime));
  for (const command of commands) {
    switch (command._tag) {
      case "Edit": {
        const { value } = command;
        edits.push(value);
        updates.begin({ kind: "set_values", values: { [CONTROL]: value } }, `key-${edits.length}`);
        shown = value;
        break;
      }
      case "Apply": {
        const value = edits[applied];
        if (value === undefined) {
          break;
        }
        applied += 1;
        runtime = value;
        if (command.echo) {
          const message = {
            op: "send-ui-element-message",
            ui_element: CONTROL,
            message: { type: "marimo-ui-value-update", value },
          };
          const change = updates.receive(message);
          show(change === null ? [] : [change]);
        }
        break;
      }
      case "Read":
        show(read(runtime));
        break;
    }
    if (shown !== (edits.at(-1) ?? runtime)) {
      return false;
    }
  }
  return true;
};

describe("WidgetUpdates", () => {
  it.prop(
    "shows the newest edit while the runtime applies and reports older ones",
    [Arbitrary.array(Arbitrary.schema(Command), { maxLength: 30 })],
    ([commands]) => showsTheNewestEdit(commands),
    { arbitrary: { runs: 5000, size: 30 } },
  );
});
