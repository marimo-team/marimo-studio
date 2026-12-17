import { it } from "@effect/vitest";
import { Arbitrary, Schema } from "effect";
import { expect } from "vite-plus/test";

import * as State from "../src/State.ts";
import { event, events, fold } from "./fixtures.ts";

const snapshot = events("notebook-snapshot.sse");
const updates = {
  rerun: events("rerun.sse"),
  runCells: events("run-cells.sse"),
  runFailed: events("run-failed.sse"),
  inputs: events("inputs.sse"),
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
