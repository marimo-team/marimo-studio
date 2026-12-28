import { assert, expect, test } from "vite-plus/test";

import * as State from "../../packages/studio/src/State.ts";
import { atoms } from "../../packages/studio/tests/atoms.ts";
import { view, workspace } from "../../packages/studio/tests/fixtures.ts";
import { model } from "./model.ts";

const { verify, reach } = await model("ShownView");

test.each([
  { Empty: false, Address: false },
  { Empty: false, Address: true },
  { Empty: true, Address: false },
  { Empty: true, Address: true },
])(
  "the shell shows the view a person looks at while an agent changes the workspace (no views at first: $Empty, ?view= at first: $Address)",
  async (constants) => {
    const result = await verify(constants);
    expect(result).toMatchObject({ status: "success", queuedStates: 0 });
  },
);

test("a shell that follows the default moves the person when an agent changes it", async () => {
  const result = await verify({ Mutation: "followDefault" });
  expect(result).toMatchObject({
    status: "invariant-violation",
    violation: { name: "ShownFollowsPerson" },
  });
  expect(result.violation?.trace.map(({ action }) => action).at(-1)).toMatch(/^CliDefault/);
});

test("a shell that records the view it opened after showing it moves the person when the default changes first", async () => {
  const result = await verify({ Mutation: "recordAfterRender" });
  expect(result).toMatchObject({
    status: "invariant-violation",
    violation: { name: "ShownFollowsPerson" },
  });
  const actions = result.violation?.trace.map(({ action }) => action) ?? [];
  expect(actions).toContain("Snapshot");
  expect(actions).not.toContain("Record");
  expect(actions.at(-1)).toMatch(/^CliDefault/);
});

/** A view name in a checker state. */
const name = (value: unknown): string => {
  assert(typeof value === "string");
  return value;
};

const members = (set: unknown): ReadonlyArray<string> =>
  typeof set === "object" && set !== null && "elements" in set && Array.isArray(set.elements)
    ? set.elements.map(String)
    : [];

/**
 * Drive the shell's real atoms through a path the checker found. The address
 * names the model's `chosen` view from the start, and the workspace stream's
 * records follow the model's catalog and default view once it is ready. After
 * each step the shell shows the view the model's `Shown` names.
 */
function replay(path: Awaited<ReturnType<typeof reach>>) {
  const shell = atoms();
  try {
    for (const [index, { action, state }] of path.entries()) {
      const catalog = members(state.catalog);
      const chosen = state.chosen === "none" ? null : name(state.chosen);
      const defaultView = state.default === "none" ? null : name(state.default);
      if (index === 0 && chosen !== null) {
        shell.choose(chosen);
      }
      if (state.ready === true) {
        const records = [
          {
            event: "workspace" as const,
            data: { workspace: workspace({ default_view: defaultView }) },
          },
          ...catalog.map((name) => ({
            event: "view" as const,
            data: { view: view({ name, etag: name, default: name === defaultView }) },
          })),
        ].reduce(State.reduce, State.initial());
        shell.records(records);
      }
      if (action?.startsWith("Pick") === true) {
        shell.choose(name(state.chosen));
      }
      const named = (name: unknown) =>
        typeof name === "string" && catalog.includes(name) ? name : null;
      expect(shell.shown()).toBe(
        state.ready === true ? (named(state.chosen) ?? named(state.opened) ?? defaultView) : null,
      );
    }
  } finally {
    shell.dispose();
  }
}

test.each([
  [
    "an agent's default change right after the snapshot",
    String.raw`seen # "none" /\ chosen = "none" /\ default # seen`,
    {},
    /^CliDefault/,
  ],
  [
    "an agent's new default after the person picked a view",
    String.raw`chosen # "none" /\ seen = chosen /\ default # First /\ default # chosen /\ opened # chosen`,
    { Address: false },
    /^Pick/,
  ],
  [
    "an agent's new default while the address names a view",
    String.raw`chosen # "none" /\ seen = chosen /\ default # First /\ default # chosen`,
    {},
    /^CliDefault/,
  ],
  [
    "an agent's new default after removing the view the person looked at",
    String.raw`chosen = "none" /\ First \notin catalog /\ seen # "none" /\ default # seen`,
    {},
    /^CliRemove/,
  ],
  [
    "an agent's removal of the view the person picked",
    String.raw`ready /\ chosen # "none" /\ chosen \notin catalog /\ default # opened`,
    {},
    /^CliRemove/,
  ],
  [
    "an agent's first views in a notebook without views",
    String.raw`seen # "none" /\ chosen = "none" /\ default # seen`,
    { Empty: true },
    /^CliCreate/,
  ],
  [
    "an agent's creation of the view the address names",
    String.raw`chosen # "none" /\ seen = chosen /\ opened # chosen`,
    { Empty: true },
    /^CliCreate/,
  ],
])("the shell follows the model through %s", async (_, scenario, constants, step) => {
  const trace = await reach(scenario, constants);
  expect(trace.map(({ action }) => action)).toEqual(
    expect.arrayContaining([expect.stringMatching(step)]),
  );
  replay(trace);
});
