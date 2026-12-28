import type { Page } from "@playwright/test";

import { expect, studio, test } from "./exported.ts";
import { expectFigureSizes } from "./figures.ts";
import { expectShownCells } from "./shown-cells.ts";

const host = (name: string) => `marimo-cell[name="${name}"]`;
const pageReady = 'html[data-marimo-studio-state="ready"]';
// marimo's Plotly plugin loads MathJax from its CDN for chart labels, on a
// served page too. Every other request stays on the static server.
const RENDERER_REMOTE = /^https:\/\/cdn\.jsdelivr\.net\/npm\/mathjax-full@/;

/** Open `url` and record every request and content security policy refusal. */
const open = async (page: Page, url: string) => {
  const requests: Array<string> = [];
  const refused: Array<string> = [];
  page.on("request", (request) => requests.push(request.url()));
  // Chromium reports each refusal of the page's policy on the console.
  page.on("console", (message) => {
    if (message.text().includes("Content Security Policy")) {
      refused.push(message.text());
    }
  });
  await page.goto(url);
  await expect(page.locator(pageReady)).toBeAttached();
  return {
    elsewhere: (origin: string) =>
      requests.filter(
        (request) =>
          /^https?:/.test(request) &&
          new URL(request).origin !== origin &&
          !RENDERER_REMOTE.test(request),
      ),
    refused,
  };
};

test("an exported page shows its cells' outputs from the recording", async ({ page, exported }) => {
  const opened = await open(page, exported.url("native"));

  for (const name of ["summary", "medals", "medal_chart", "identity", "level", "plain"]) {
    await expect(page.locator(host(name))).toHaveAttribute("data-state", "ready");
  }
  await expect(page.locator(`${host("summary")} #summary`)).toHaveText(/^Run \d+$/);
  await expect(page.locator(host("plain"))).toHaveText("plain text");
  // The export copies the file the recording holds to its path in the folder.
  const attachment = page.locator(`${host("attachment")} img`);
  await expect(attachment).toHaveAttribute("src", /^\.\/@file\/\d+-[^/]+\.png$/);
  await expect(attachment).toHaveJSProperty("complete", true);
  expect(await attachment.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(1);
  expect(opened.elsewhere(exported.origin)).toEqual([]);
  expect(opened.refused).toEqual([]);
});

test("an exported page shows the cells it hosts and lists alone", async ({ page, exported }) => {
  await open(page, exported.url("viewer"));

  await expectShownCells(page);
});

test("an exported page shows its values, an Arrow table, and native output", async ({
  page,
  exported,
}) => {
  const opened = await open(page, exported.url("values"));

  await expect(page.locator("#total")).toHaveText("42");
  await expect(page.locator("#rows")).toHaveText("100000");
  for (const id of ["#total", "#metrics", "#large", "#chart", "#figure"]) {
    await expect(page.locator(id)).toHaveAttribute("data-state", "ready");
    await expect(page.locator(id)).toHaveAttribute("data-freshness", "current");
  }
  await expect(page.locator("#figure img")).toHaveJSProperty("complete", true);
  expect(await page.evaluate(() => document.querySelector("#metrics")?.marimoValue)).toMatchObject({
    total: 42,
    label: "Ada",
  });
  expect(opened.elsewhere(exported.origin)).toEqual([]);
  expect(opened.refused).toEqual([]);
});

test("an exported page shows a PNG at the size marimo shows the figure", async ({
  page,
  exported,
}) => {
  await open(page, exported.url("values"));

  await expectFigureSizes(page);
});

test("an exported page shows controls at their exported values, read only", async ({
  page,
  exported,
}) => {
  const opened = await open(page, exported.url("controls"));
  const slider = page.locator(host("threshold")).getByRole("slider");

  await expect(page.locator(`${host("threshold_out")} #threshold-out`)).toHaveText("Threshold 10");
  await expect(slider).toHaveAttribute("aria-valuenow", "10");
  await expect(page.locator(`${host("threshold")} marimo-ui-element`)).toHaveAttribute(
    "aria-disabled",
    "true",
  );
  await expect(page.locator(host("counter")).getByRole("button")).toHaveText("count is 0");
  await expect(page.locator(host("roster")).getByRole("row")).toHaveCount(4);
  expect(opened.elsewhere(exported.origin)).toEqual([]);
  expect(opened.refused).toEqual([]);
});

test("an exported page changes nothing when a control is moved", async ({ page, exported }) => {
  await open(page, exported.url("controls"));
  const posts: Array<string> = [];
  page.on("request", (request) => {
    if (request.method() !== "GET") {
      posts.push(request.url());
    }
  });
  const slider = page.locator(host("threshold")).getByRole("slider");
  await expect(page.locator(`${host("threshold")} marimo-ui-element`)).toHaveAttribute(
    "aria-disabled",
    "true",
  );

  await slider.focus();
  await page.keyboard.press("ArrowRight");

  await expect(page.locator(`${host("threshold_out")} #threshold-out`)).toHaveText("Threshold 10");
  expect(posts).toEqual([]);
});

test("an exported Typst view shows the PDF it rendered at export", async ({ page, exported }) => {
  const opened = await open(page, exported.url("paper"));
  const host = page.locator('marimo-output[render="main.typ"]');

  await expect(host).toHaveAttribute("data-state", "ready");
  await expect(host.locator(".page .textLayer").first()).toContainText("Total medals: 42");
  const download = host.locator("[part=download]");
  await expect(download).toHaveAttribute(
    "href",
    new RegExp(`^${RegExp.escape(exported.url("paper"))}_studio/renders/[a-f0-9]{64}/main\\.pdf$`),
  );
  await expect(download).toHaveAttribute("download", "main.pdf");
  expect(opened.elsewhere(exported.origin)).toEqual([]);
  expect(opened.refused).toEqual([]);
});

test("an exported page opened from disk says it needs a web server", async ({ page, exported }) => {
  await page.goto(exported.file("native"));

  await expect(page.getByRole("alert")).toContainText("This page needs a web server.");
});

test("a view whose host picks its value at runtime is not exported", async ({ exported }) => {
  const result = await studio(
    [
      "view",
      "export",
      "dynamic",
      "--target",
      exported.notebook,
      "--output",
      `${exported.state}/dynamic`,
      "--json",
    ],
    exported.state,
  );

  expect(result.code).toBe(3);
  expect(result.stderr).toContain('"code":"export-error"');
  expect(result.stderr).toContain(String.raw`data-marimo-allow=\"*\"`);
});
