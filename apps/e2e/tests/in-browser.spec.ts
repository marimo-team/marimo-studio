import type { Page } from "@playwright/test";

import { expectFigureSizes } from "./figures.ts";
import { expect, REMOTE, test } from "./in-browser.ts";
import { expectSetControls, set } from "./set-controls.ts";
import { expectShownCells } from "./shown-cells.ts";

// Each page loads Pyodide and installs the notebook's packages before its
// cells run.
test.beforeEach(() => test.slow());

const host = (name: string) => `marimo-cell[name="${name}"]`;
const pageReady = 'html[data-marimo-studio-state="ready"]';

/** Open `url`, wait for readiness, and record every request the page and its worker make. */
const open = async (page: Page, url: string) => {
  const requests: Array<string> = [];
  page.on("request", (request) => requests.push(request.url()));
  await page.goto(url);
  await expect(page.locator(pageReady)).toBeAttached({ timeout: 120_000 });
  return {
    elsewhere: (origin: string) =>
      requests.filter((request) => {
        if (!/^https?:/.test(request)) {
          return false;
        }
        const reached = new URL(request).origin;
        return reached !== origin && !REMOTE.has(reached);
      }),
    requests,
  };
};

test("a page whose notebook runs in it shows its cells' outputs", async ({ page, inBrowser }) => {
  const opened = await open(page, inBrowser.url("native"));

  for (const name of ["summary", "medals", "medal_chart", "identity", "level", "plain"]) {
    await expect(page.locator(host(name))).toHaveAttribute("data-state", "ready");
  }
  await expect(page.locator(`${host("summary")} #summary`)).toHaveText(/^Run \d+$/);
  await expect(page.locator(host("plain"))).toHaveText("plain text");
  expect(opened.elsewhere(inBrowser.origin)).toEqual([]);
});

test("a page whose notebook runs in it shows the cells it hosts and lists alone", async ({
  page,
  inBrowser,
}) => {
  await open(page, inBrowser.url("viewer"));

  await expectShownCells(page);
});

test("a page whose notebook runs in it reads a value and an Arrow table", async ({
  page,
  inBrowser,
}) => {
  const opened = await open(page, inBrowser.url("values"));

  await expect(page.locator("#total")).toHaveText("42");
  await expect(page.locator("#rows")).toHaveText("100000");
  for (const id of ["#total", "#metrics", "#large", "#chart", "#figure"]) {
    await expect(page.locator(id)).toHaveAttribute("data-state", "ready");
  }
  expect(await page.evaluate(() => document.querySelector("#metrics")?.marimoValue)).toMatchObject({
    total: 42,
    label: "Ada",
  });
  expect(opened.elsewhere(inBrowser.origin)).toEqual([]);
});

test("a page whose notebook runs in it shows a PNG at the size marimo shows the figure", async ({
  page,
  inBrowser,
}) => {
  await open(page, inBrowser.url("values"));

  await expectFigureSizes(page);
});

test("a slider reruns its dependent cell in the page's own kernel", async ({ page, inBrowser }) => {
  const opened = await open(page, inBrowser.url("controls"));
  const slider = page.locator(host("threshold")).getByRole("slider");
  await expect(page.locator(`${host("threshold_out")} #threshold-out`)).toHaveText("Threshold 10");

  await slider.focus();
  await page.keyboard.press("ArrowRight");

  await expect(slider).toHaveAttribute("aria-valuenow", "11");
  await expect(page.locator(`${host("threshold_out")} #threshold-out`)).toHaveText("Threshold 11");
  expect(opened.elsewhere(inBrowser.origin)).toEqual([]);
});

test("an anywidget reruns its dependent cell in the page's own kernel", async ({
  page,
  inBrowser,
}) => {
  await open(page, inBrowser.url("controls"));
  const button = page.locator(host("counter")).getByRole("button");
  await expect(button).toHaveText("count is 0");

  await button.click();

  await expect(page.locator(`${host("counter_out")} #counter-out`)).toHaveText("Clicks 1");
});

test("run() from page code reruns a cell when the view may run cells", async ({
  page,
  inBrowser,
}) => {
  const opened = await open(page, inBrowser.url("runner"));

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
  expect(opened.elsewhere(inBrowser.origin)).toEqual([]);
});

test("a render on a page whose notebook runs in it reports render-results-unavailable", async ({
  page,
  inBrowser,
}) => {
  await page.goto(inBrowser.url("paper"));
  const render = page.locator('marimo-output[render="main.typ"]');

  await expect(render).toHaveAttribute("data-state", "error");
  await expect(render).toHaveAttribute("data-marimo-diagnostic-code", "render-results-unavailable");
});

test("page code sets a control of the notebook that runs in its page", async ({
  page,
  inBrowser,
}) => {
  await open(page, inBrowser.url("states"));

  await expectSetControls(page);

  expect(await set(page, { size: 9 })).toBe("invalid-request");
  expect(await set(page, { color: "green" })).toBe("invalid-request");
  expect(await set(page, { picked: "red" })).toBe("projection-target-not-allowed");
});
