import { expectShownCells } from "./shown-cells.ts";
import { expect, test } from "./studio.ts";

const pageReady = 'html[data-marimo-studio-state="ready"]';

test("connect() resolves and run() reruns a cell in a view that may run cells", async ({
  studio,
}) => {
  const page = await studio.open("runner");
  await expect(page.locator(pageReady)).toBeAttached();

  const result = await page.evaluate(async () => {
    const { connect } = await import("marimo-studio");
    const notebook = await connect();
    const summary = document.querySelector('marimo-cell[name="summary"]');
    const updated = new Promise((resolve) => {
      summary?.addEventListener("marimo-cell-updated", () => resolve(true), { once: true });
    });
    await notebook.run(["summary"]);
    const rerun = await updated;
    // run() resolves once the host accepts the run, and the cell can still be
    // idle, queued, or running when its host first updates.
    const finished = new Set(["succeeded", "failed", "cancelled", "skipped"]);
    let unsubscribe = () => {};
    const status = await new Promise((resolve) => {
      const settle = () => {
        const current = notebook.cell("summary")?.status;
        if (current !== undefined && finished.has(current)) {
          resolve(current);
        }
      };
      unsubscribe = notebook.subscribe(settle);
      settle();
    });
    unsubscribe();
    notebook.close();
    return { operations: notebook.operations, rerun, status };
  });

  expect(result.operations).toContain("runtime.run");
  expect(result.rerun).toBe(true);
  expect(result.status).toBe("succeeded");
  await page.close();
});

test("follow() reports a value as its cell reruns", async ({ studio }) => {
  const page = await studio.open("values");
  await expect(page.locator(pageReady)).toBeAttached();
  await page.evaluate(async () => {
    const { connect } = await import("marimo-studio");
    const notebook = await connect();
    const statuses: Array<string> = [];
    const values = new Set<string>();
    notebook.follow("metrics", ({ status, value }) => {
      statuses.push(status);
      if (value !== undefined) {
        values.add(JSON.stringify(value));
      }
      document.body.dataset.followed = statuses.join(" ");
      document.body.dataset.values = String(values.size);
    });
  });
  await expect(page.locator("body")).toHaveAttribute("data-followed", /ready$/);

  await studio.run("report");

  await expect(page.locator("body")).toHaveAttribute("data-followed", /ready.*updating.*ready$/);
  await expect(page.locator("body")).toHaveAttribute("data-values", "2");
  await page.close();
});

test("run() rejects with forbidden in a view that may not run cells", async ({ studio }) => {
  const page = await studio.open("viewer");
  await expect(page.locator(pageReady)).toBeAttached();

  const failure = await page.evaluate(async () => {
    const { connect, StudioError } = await import("marimo-studio");
    const notebook = await connect();
    try {
      await notebook.run(["summary"]);
      return null;
    } catch (cause) {
      return cause instanceof StudioError ? { code: cause.code } : { message: String(cause) };
    } finally {
      notebook.close();
    }
  });

  expect(failure).toEqual({ code: "forbidden" });
  await page.close();
});

test("a page shows the cells it hosts and lists alone", async ({ studio }) => {
  const page = await studio.open("viewer");
  await expect(page.locator(pageReady)).toBeAttached();

  await expectShownCells(page);
  await page.close();
});
