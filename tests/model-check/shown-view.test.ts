import { assert, expect, test } from "vite-plus/test";

import * as State from "../../packages/studio/src/State.ts";
import { atoms } from "../../packages/studio/tests/atoms.ts";
import { view, workspace } from "../../packages/studio/tests/fixtures.ts";
import { model } from "./model.ts";

const { verify, reach } = await model("ShownView");

test("the shell shows the view a person picked while an agent changes the workspace", async () => {
  const result = await verify();
  expect(result).toMatchObject({ status: "success", queuedStates: 0 });
});

test("a shell that follows the default moves the person when an agent changes it", async () => {
  const result = await verify({ Mutation: "followDefault" });
  expect(result).toMatchObject({
    status: "invariant-violation",
    violation: { name: "ShownFollowsHuman" },
  });
  expect(result.violation?.trace.map(({ action }) => action).at(-1)).toMatch(/^CliDefault/);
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
 * Drive the shell's real atoms through a path the checker found. The
 * workspace stream's records follow the model's catalog and default view.
 * After each step the shell shows the view the model's `Shown` names.
 */
function replay(path: Awaited<ReturnType<typeof reach>>) {
  const shell = atoms();
  try {
    for (const { action, state } of path) {
      const catalog = members(state.catalog);
      const records = [
        {
          event: "workspace" as const,
          data: { workspace: workspace({ default_view: name(state.default) }) },
        },
        ...catalog.map((name) => ({
          event: "view" as const,
          data: { view: view({ name, etag: name, default: name === state.default }) },
        })),
      ].reduce(State.reduce, State.initial());
      shell.records(records);
      if (action === "Render") {
        shell.render();
      }
      if (action?.startsWith("Pick") === true) {
        shell.choose(name(state.chosen));
      }
      const named = (name: unknown) =>
        typeof name === "string" && catalog.includes(name) ? name : null;
      expect(shell.shown()).toBe(named(state.chosen) ?? named(state.opened) ?? state.default);
    }
  } finally {
    shell.dispose();
  }
}

test.each([
  ["an agent's default change", String.raw`picked # "none" /\ chosen = "none" /\ default # First`],
  [
    "an agent's new default after the person picked a view",
    String.raw`chosen # "none" /\ default # First /\ default # chosen /\ opened # chosen`,
  ],
  [
    "an agent's removal of the view the person looks at",
    String.raw`picked # "none" /\ picked \notin catalog /\ default # First`,
  ],
])("the shell follows the model through %s", async (_, scenario) => {
  const trace = await reach(scenario);
  expect(trace.map(({ action }) => action)).toEqual(
    expect.arrayContaining([expect.stringMatching(/^Cli/)]),
  );
  replay(trace);
});
