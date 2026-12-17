import type { Page } from "@playwright/test";

import { expect, test } from "./studio.ts";

// Tests in one worker share a runtime, so each starts from the values the
// runtime holds and changes them relative to that.

const host = (name: string) => `marimo-cell[name="${name}"]`;
const slider = (page: Page) => page.locator(host("threshold")).getByRole("slider");
const threshold = (page: Page) => page.locator(`${host("threshold_out")} #threshold-out`);
const clicks = (page: Page) => page.locator(`${host("counter_out")} #counter-out`);

const number = async (text: Promise<string | null>) => Number((await text)?.match(/\d+/)?.[0]);

/** The slider's value once the page shows the value its dependent cell last read. */
const settled = async (page: Page) => {
  await expect
    .poll(async () => {
      const shown = await slider(page).getAttribute("aria-valuenow");
      const read = await number(threshold(page).textContent());
      return shown !== null && Number(shown) === read ? read : null;
    })
    .not.toBeNull();
  return number(threshold(page).textContent());
};

/** Move the slider one step to the right, and return the value it shows. */
const step = async (page: Page) => {
  const value = (await settled(page)) + 1;
  await slider(page).focus();
  await page.keyboard.press("ArrowRight");
  await expect(slider(page)).toHaveAttribute("aria-valuenow", String(value));
  return value;
};

test("moving a slider reruns the cell that reads it", async ({ studio }) => {
  const page = await studio.open("controls");
  const value = await step(page);

  await expect(threshold(page)).toHaveText(`Threshold ${value}`);
  await page.close();
});

test("clicking an anywidget reruns the cell that reads it", async ({ studio }) => {
  const page = await studio.open("controls");
  const button = page.locator(host("counter")).getByRole("button");
  await expect(button).toHaveText(/count is \d+/);
  const count = await number(clicks(page).textContent());
  await expect(button).toHaveText(`count is ${count}`);
  await button.click();

  await expect(clicks(page)).toHaveText(`Clicks ${count + 1}`);
  await page.close();
});

test("typing in a table's search box narrows its rows", async ({ studio }) => {
  const page = await studio.open("controls");
  const table = page.locator(host("roster"));
  await expect(table.getByRole("row")).toHaveCount(4);
  await table.getByRole("textbox", { name: "Search table" }).fill("Grace");

  await expect(table.getByRole("row")).toHaveCount(2);
  await expect(table.getByRole("row").nth(1)).toContainText("Grace");
  await page.close();
});

test("a second page sees the rerun and then the slider's position", async ({ studio }) => {
  const first = await studio.open("controls");
  const second = await studio.open("controls");
  await settled(second);
  const value = await step(first);

  await expect(threshold(second)).toHaveText(`Threshold ${value}`);
  await expect(slider(second)).toHaveAttribute("aria-valuenow", String(value));
  await first.close();
  await second.close();
});

test("a reloaded page shows the slider at the value last set", async ({ studio }) => {
  const page = await studio.open("controls");
  const value = await step(page);
  await expect(threshold(page)).toHaveText(`Threshold ${value}`);
  await page.reload();

  await expect(slider(page)).toHaveAttribute("aria-valuenow", String(value));
  await page.close();
});

test("a view without controls renders them read-only and asks for no widget state", async ({
  studio,
}) => {
  const page = await studio.context.newPage();
  const requests: Array<string> = [];
  page.on("request", (request) => requests.push(new URL(request.url()).pathname));
  await page.goto(studio.url("native"));
  await expect(page.locator(host("level"))).toHaveAttribute("data-state", "ready");

  await expect(page.locator(`${host("level")} marimo-ui-element`)).toHaveAttribute(
    "aria-disabled",
    "true",
  );
  expect(requests.filter((path) => path.includes("/studio/widgets"))).toStrictEqual([]);
  await page.close();
});
