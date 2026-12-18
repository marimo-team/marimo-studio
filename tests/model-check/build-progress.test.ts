import { readFile } from "node:fs/promises";
import { check } from "tla";
import { expect, test } from "vite-plus/test";

import { model } from "./model.ts";

const { verify } = await model("BuildProgress");
const source = await readFile(new URL("./BuildProgress.tla", import.meta.url), "utf8");

/** Check one invariant or property alone, so the checker reports that one. */
const alone = (mutation: string, check_: string) =>
  check({
    source,
    config: `CONSTANTS\n    Mutation = "${mutation}"\nSPECIFICATION Spec\nCHECK_DEADLOCK FALSE\n${check_}\n`,
  });

test("builds publish, report no false failure, and keep serve running while edits continue", async () => {
  const result = await verify();
  expect(result).toMatchObject({ status: "success", queuedStates: 0 });
});

test("discarding a build whose sources changed reports a failure for valid sources", async () => {
  const result = await alone("discardChanged", "INVARIANT FailedMeansInvalid");
  expect(result).toMatchObject({
    status: "invariant-violation",
    violation: { name: "FailedMeansInvalid" },
  });
  expect(result.violation?.trace.map(({ action }) => action)).toEqual([
    undefined,
    "Start",
    "Edit",
    "Finish",
  ]);
});

test("discarding a build whose sources changed stops serve at startup", async () => {
  const result = await alone("discardChanged", "INVARIANT ServeSurvivesEdits");
  expect(result).toMatchObject({
    status: "invariant-violation",
    violation: { name: "ServeSurvivesEdits" },
  });
  expect(result.violation?.trace.map(({ action }) => action).slice(-2)).toEqual([
    "Edit",
    "ServeFinish",
  ]);
});

test("discarding a build whose sources changed never publishes while edits continue", async () => {
  const result = await alone("discardChanged", "PROPERTY PublishesWhileEditing");
  expect(result).toMatchObject({
    status: "liveness-violation",
    violation: { name: "PublishesWhileEditing" },
  });
  expect(result.violation?.trace.map(({ action }) => action)).toEqual(
    expect.arrayContaining(["Start", "Edit", "Finish"]),
  );
});

test("a build that reads the live project publishes a mix of two states", async () => {
  const result = await alone("liveInputs", "INVARIANT PublishedWhole");
  expect(result).toMatchObject({
    status: "invariant-violation",
    violation: { name: "PublishedWhole" },
  });
});
