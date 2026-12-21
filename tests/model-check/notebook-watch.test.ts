import { describe, expect, test } from "vite-plus/test";

import { model } from "./model.ts";

const { verify } = await model("NotebookWatch");

const actions = (trace: ReadonlyArray<{ action?: string | undefined }>) =>
  trace.map((step) => step.action);

describe("a header write beside marimo's editor", () => {
  test("keeps every cell edit when marimo runs without --watch", async () => {
    expect(await verify({ Guard: false })).toMatchObject({ status: "success" });
    expect(await verify()).toMatchObject({ status: "success" });
  });

  test("without the unsaved-edit check, --watch reloads over an unsaved edit", async () => {
    const result = await verify({ Mode: "watch", Guard: false });

    expect(result.violation?.name).toBe("CellEditNotLost");
    const steps = actions(result.violation?.trace ?? []);
    expect(steps.indexOf("HumanEdit")).toBeLessThan(steps.indexOf("CliHeader"));
  });

  test("with the check, --watch loses only an edit typed between the write and the reload", async () => {
    const result = await verify({ Mode: "watch", Guard: true });

    expect(result.violation?.name).toBe("CellEditNotLost");
    const steps = actions(result.violation?.trace ?? []);
    const write = steps.indexOf("CliHeader");
    expect(steps.slice(write).indexOf("HumanEdit")).toBeGreaterThan(0);
    expect(steps.slice(0, write)).not.toContain("HumanEdit");
  });
});
