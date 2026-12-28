import { assert, describe, expect, it } from "@effect/vitest";
import * as Overlay from "@marimo-studio/protocol/experimental/Widgets";
import { Arbitrary, Option, Schema } from "effect";

import type { Receipt } from "../src/internal/WidgetUpdates.ts";

import { WidgetUpdates } from "../src/internal/WidgetUpdates.ts";

const decodeState = Schema.decodeUnknownSync(Overlay.WidgetState);
const decodeUiValue = Schema.decodeUnknownOption(
  Schema.Struct({ ui_element: Schema.String, message: Schema.Struct({ value: Schema.Json }) }),
);

/**
 * What happens to one control: the page edits it to one of a few values,
 * as a checkbox or a select repeats them, the host answers the oldest send
 * it has not answered, the runtime applies the oldest edit it has not
 * applied and may echo its value, or a read reports the runtime's value.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Edit", { value: Schema.Literals([0, 1, 2]) }),
  Schema.TaggedStruct("Answer", {}),
  Schema.TaggedStruct("Apply", { echo: Schema.Boolean }),
  Schema.TaggedStruct("Read", {}),
]);
type Command = typeof Command.Type;

const CONTROL = "Xref-0";

const read = (updates: WidgetUpdates, value: Schema.Json) =>
  updates.sync(decodeState({ runtime_id: "rt-1", values: { [CONTROL]: value }, models: [] }));

/** The value of `CONTROL` after `notifications`, starting from `shown`. */
const shownAfter = (notifications: ReadonlyArray<Schema.Json>, shown?: Schema.Json) => {
  for (const notification of notifications) {
    const update = Option.getOrUndefined(decodeUiValue(notification));
    if (update?.ui_element === CONTROL) {
      shown = update.message.value;
    }
  }
  return shown;
};

const edit = (updates: WidgetUpdates, value: Schema.Json, key: string) => {
  const receipt = updates.begin({ kind: "set_values", values: { [CONTROL]: value } }, key);
  assert.isNotNull(receipt);
  return receipt;
};

/** While the runtime applies the page's edits in order, the page shows its newest edit. */
const showsTheNewestEdit = (commands: ReadonlyArray<Command>) => {
  const updates = new WidgetUpdates();
  let shown: Schema.Json | undefined;
  const show = (notifications: ReadonlyArray<Schema.Json>) => {
    shown = shownAfter(notifications, shown);
  };

  let runtime = 0;
  const edits: Array<number> = [];
  const receipts: Array<Receipt> = [];
  let applied = 0;
  let answered = 0;
  show(read(updates, runtime));
  for (const command of commands) {
    switch (command._tag) {
      case "Edit": {
        const { value } = command;
        edits.push(value);
        const receipt = updates.begin(
          { kind: "set_values", values: { [CONTROL]: value } },
          `key-${edits.length}`,
        );
        assert.isNotNull(receipt);
        receipts.push(receipt);
        shown = value;
        break;
      }
      case "Answer": {
        const receipt = receipts[answered];
        if (receipt !== undefined) {
          answered += 1;
          show(receipt.answer());
        }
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
        show(read(updates, runtime));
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

  it("shows another page's value once the host answers its own send", () => {
    const updates = new WidgetUpdates();
    let shown = shownAfter(read(updates, 10));
    const receipts = [11, 12, 13].map((value) => {
      shown = value;
      return edit(updates, value, `key-${value}`);
    });
    // Another page set 9 and then 8 while this page's sends were on their way.
    shown = shownAfter(read(updates, 9), shown);
    for (const receipt of receipts) {
      shown = shownAfter(receipt.answer(), shown);
    }
    expect(shown).toBe(9);
    shown = shownAfter(read(updates, 8), shown);
    expect(shown).toBe(8);
  });

  it("shows another page's value when it matches an earlier edit once the wait ends", () => {
    const updates = new WidgetUpdates();
    expect(shownAfter(read(updates, false))).toBe(false);
    edit(updates, true, "key-1");
    const newest = edit(updates, false, "key-2");
    let shown = shownAfter(newest.answer(), false);
    // The runtime applies this page's edits, then another page sets true.
    for (const value of [true, false, true]) {
      shown = shownAfter(read(updates, value), shown);
    }
    expect(shown).toBe(false);
    shown = shownAfter(newest.expire(), shown);
    expect(shown).toBe(true);
  });
});
