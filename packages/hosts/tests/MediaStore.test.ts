import { it } from "@effect/vitest";
import { Schema } from "effect";
import { expect } from "vite-plus/test";

import { BUDGET, COUNT, MediaStore, Tracker } from "../src/internal/browser/values.ts";

// One allocation backs every handle's bytes. Untouched pages stay unmapped,
// so holding the budget costs no real memory.
const backing = new Uint8Array(BUDGET + 1);

const revisionOf = (update: number) => ({ execution_id: "e-1", update });

const Variable = Schema.Literals(["x", "y"]);
const Update = Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: 3 }));

/**
 * A read that stores a value's bytes, a change of the revision the tracker
 * names as a variable's current one, or enough small reads of one revision
 * to reach the handle count.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Put", {
    variable: Variable,
    update: Update,
    size: Schema.Literals([0, 1, BUDGET / 4, BUDGET / 2, BUDGET - 1, BUDGET, BUDGET + 1]),
  }),
  Schema.TaggedStruct("Current", { variable: Variable, update: Schema.NullOr(Update) }),
  Schema.TaggedStruct("Fill", {}),
]);

interface Issued {
  readonly id: string;
  readonly variable: string;
  readonly update: number;
  readonly size: number;
}

it.prop(
  "the media store keeps the newest handles within its byte and count budgets",
  [Schema.Array(Command).check(Schema.isMaxLength(10))],
  ([commands]) => {
    const tracker = new Tracker();
    const store = new MediaStore(tracker);
    const issued: Array<Issued> = [];
    const live = () => issued.filter(({ id }) => store.get(id) !== undefined);
    const put = (variable: string, update: number, size: number) => {
      const before = live();
      const current = tracker.variables.get(variable)?.revision.update;
      const id = store.put({
        variableId: variable,
        revision: revisionOf(update),
        mimetype: "application/octet-stream",
        bytes: backing.subarray(0, size),
      });
      if (id === undefined) {
        expect(size, "refuses-only-what-exceeds-the-budget").toBeGreaterThan(BUDGET);
        return;
      }
      expect(store.get(id)?.bytes.byteLength, "new-handle-reads-back").toBe(size);
      issued.push({ id, variable, update, size });
      const after = new Set(live().map((held) => held.id));
      // A handle of another revision of the same variable goes, unless the
      // tracker names that revision as the variable's current one.
      const replaced = (held: Issued) =>
        held.variable === variable && held.update !== update && held.update !== current;
      for (const held of before.filter(replaced)) {
        expect(after.has(held.id), "replaced-revision-released").toBe(false);
      }
      const kept = before.filter((held) => !replaced(held));
      const evicted = kept.filter((held) => !after.has(held.id));
      expect(
        kept.slice(0, evicted.length).map((held) => held.id),
        "evicts-oldest-first",
      ).toEqual(evicted.map((held) => held.id));
      if (evicted.length > 0) {
        // Keeping the last evicted handle would have broken a budget.
        const rest = kept.slice(evicted.length - 1);
        const bytes = rest.reduce((sum, held) => sum + held.size, 0);
        expect(
          bytes + size > BUDGET || rest.length >= COUNT,
          "evicts-only-what-the-budget-needs",
        ).toBe(true);
      }
    };
    for (const command of commands) {
      switch (command._tag) {
        case "Put":
          put(command.variable, command.update, command.size);
          break;
        case "Current":
          if (command.update === null) {
            tracker.variables.delete(command.variable);
          } else {
            tracker.variables.set(command.variable, {
              id: command.variable,
              name: command.variable,
              revision: revisionOf(command.update),
            });
          }
          break;
        case "Fill":
          for (let index = 0; index < COUNT; index++) {
            const id = store.put({
              variableId: "z",
              revision: revisionOf(1),
              mimetype: "",
              bytes: backing.subarray(0, 1),
            });
            if (id !== undefined) {
              issued.push({ id, variable: "z", update: 1, size: 1 });
            }
          }
          break;
      }
      const held = live();
      expect(
        held.reduce((sum, { size }) => sum + size, 0),
        "held-bytes-within-budget",
      ).toBeLessThanOrEqual(BUDGET);
      expect(held.length, "held-handles-within-count").toBeLessThanOrEqual(COUNT);
    }
  },
);
