import { it } from "@effect/vitest";
import { Arbitrary, Schema } from "effect";
import { expect } from "vite-plus/test";

import * as Freshness from "../src/Freshness.ts";
import * as State from "../src/State.ts";
import { event, events, fold } from "./fixtures.ts";

const snapshot = events("notebook-snapshot.sse");
const updates = {
  rerun: events("rerun.sse"),
  runCells: events("run-cells.sse"),
  runFailed: events("run-failed.sse"),
  inputs: events("inputs.sse"),
  superseded: events("superseded.sse"),
};
const ready = event("ready", {}, "c-resume");

const document = State.view(fold(snapshot)).document!;
const { cells: _cells, ...revision } = document;
const [setup] = document.cells;

const Change = Schema.Literals([
  "rerun",
  "runCells",
  "runFailed",
  "inputs",
  "superseded",
  "reorder",
  "edit",
  "insert",
]);

/**
 * The live changes after the snapshot: recorded runs, and document updates
 * as the host sends them live, the changed cells and then the revision that
 * orders them, each one version past the last.
 */
const liveOf = (changes: ReadonlyArray<typeof Change.Type>) => {
  let order: ReadonlyArray<string> = document.order;
  let version = document.version;
  const update = (
    cells: ReadonlyArray<Omit<typeof setup, "id"> & { readonly id: string }>,
    next: ReadonlyArray<string>,
  ) => {
    version += 1;
    order = next;
    return [
      ...cells.map((cell) => event("cell", { cell: { ...cell, version } })),
      event("document", {
        document: { ...revision, order: [...order], version, etag: `doc-${version}` },
      }),
    ];
  };
  return changes.flatMap((change) => {
    switch (change) {
      case "reorder":
        return update([], [...order.slice(1), ...order.slice(0, 1)]);
      case "edit":
        return update([{ ...setup, code: `# ${version + 1}` }], order);
      case "insert":
        return update(
          [{ ...setup, id: `new-${version + 1}`, name: "_" }],
          [...order, `new-${version + 1}`],
        );
      default:
        return updates[change];
    }
  });
};

const live = Arbitrary.map(
  Arbitrary.schema(Schema.Array(Change).check(Schema.isMaxLength(4))),
  liveOf,
);

it.prop(
  "a stream resumed at any cursor reaches the state one connection reaches",
  [live, Schema.Int.check(Schema.isBetween({ minimum: 0, maximum: 40 }))],
  ([changes, index]) => {
    const cursor = Math.min(index, changes.length);
    const once = fold([...snapshot, ...changes]);
    // The server answers a resumed connection with the changes after its
    // cursor, then `ready`.
    const resumed = fold(
      [...changes.slice(cursor), ready],
      State.resume(fold([...snapshot, ...changes.slice(0, cursor)])),
    );
    expect(State.view(resumed), "resume-reaches-one-pass-state").toEqual(State.view(once));
  },
);

it.prop("reset and a fresh snapshot replace everything the stream held", [live], ([changes]) => {
  const reset = event("reset", {});
  expect(
    State.view(fold([...snapshot, ...changes, reset, ...snapshot])),
    "reset-forgets-history",
  ).toEqual(State.view(fold(snapshot)));
});

/** The records of `state` as a snapshot's events, in no particular order. */
const recordsOf = (state: State.State) => [
  ...Object.values(state.executions).map((execution) => event("execution", { execution })),
  ...Object.values(state.outputs).map((output) => event("output", { output })),
  ...Object.values(state.consoles).map((console) => event("console", { console })),
  ...Object.values(state.variables).map((variable) => event("variable", { variable })),
];

const structure = snapshot.filter(
  ({ event: name }) => !["execution", "output", "console", "variable", "ready"].includes(name),
);
const cleared = event("output", { output: { id: "e3:output", execution_id: "e3", media: null } });
const superseding = updates.superseded.flatMap((item) =>
  item.event === "output" ? [cleared, item, cleared, item] : [item],
);

it.prop(
  "a snapshot during a rerun shows what the live stream shows, in any order",
  [
    Schema.Int.check(Schema.isBetween({ minimum: 0, maximum: superseding.length })),
    Schema.Array(Schema.Int).check(Schema.isMinLength(64), Schema.isMaxLength(64)),
  ],
  ([steps, weights]) => {
    const followed = State.view(fold([...snapshot, ...superseding.slice(0, steps)]));
    const records = recordsOf(followed)
      .map((record, index) => ({ record, weight: weights[index % weights.length] }))
      .sort((a, b) => a.weight - b.weight)
      .map(({ record }) => record);
    const opened = State.view(fold([...structure, ...records, ready]));

    for (const { id } of document.cells) {
      const shown = [followed, opened].map((state) => {
        const latest = State.latestExecution(state, id);
        return {
          latest: latest?.id,
          result: State.result(state, id)?.id,
          displayed: State.displayed(state, id),
          freshness: latest && Freshness.forState(state)(latest),
        };
      });
      expect(shown[1], "arrival-order-changes-nothing").toEqual(shown[0]);
      expect(shown[0].result, "superseded-is-never-the-result").not.toBe("e2");
    }
  },
);
