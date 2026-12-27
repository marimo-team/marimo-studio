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

test("moving a slider reruns the cell that reads it", { tag: "@marimo" }, async ({ studio }) => {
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

test("a widget works on an open page after another client reruns its cell", async ({ studio }) => {
  const page = await studio.open("controls");
  const runner = await studio.open("runner");
  const widget = page.locator(`${host("counter")} marimo-anywidget`);
  const button = page.locator(host("counter")).getByRole("button");
  await expect(button).toHaveText(/count is \d+/);
  await button.click();
  const model = await widget.getAttribute("data-model-id");

  await runner.evaluate(async () => {
    const { connect } = await import("marimo-studio");
    const notebook = await connect();
    await notebook.run(["counter"]);
  });
  await expect(widget).not.toHaveAttribute("data-model-id", model ?? "");

  await expect(button).toHaveText("count is 0");
  await button.click();
  await expect(clicks(page)).toHaveText("Clicks 1");
  await page.close();
  await runner.close();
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

/**
 * What `page`'s session reads of the notebook: the notebook stream up to
 * `ready` and the widget state, through the view's own API.
 */
const disclosed = (page: Page, view: string) =>
  page.evaluate(async (api) => {
    const readUntilReady = async (path: string) => {
      const response = await fetch(path);
      const reader = response.body!.getReader();
      const decoder = new TextDecoder();
      let text = "";
      while (!text.includes("event: ready")) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }
        text += decoder.decode(value, { stream: true });
      }
      await reader.cancel();
      return text;
    };
    const catalog = await readUntilReady(`${api}/events?kinds=notebook`);
    const notebook = /"notebook":\{"id":"([^"]+)"/.exec(catalog)![1];
    const stream = await readUntilReady(`${api}/notebooks/${notebook}/events`);
    const widgets = await fetch(`${api}/notebooks/${notebook}/runtime/studio/widgets`);
    return { stream, widgets: await widgets.json() };
  }, `/${view}/api/marimo/v1`);

test("a view without controls shows a control at the value another page set", async ({
  studio,
}) => {
  const page = await studio.open("controls");
  const reader = await studio.open("readonly");
  await settled(reader);
  const value = await step(page);

  await expect(threshold(reader)).toHaveText(`Threshold ${value}`);
  await expect(slider(reader)).toHaveAttribute("aria-valuenow", String(value));
  await reader.reload();
  await expect(slider(reader)).toHaveAttribute("aria-valuenow", String(value));

  // The page reads the state of controls its cells render, the slider among
  // them, and nothing of the cells it does not show: the Level slider, the
  // counter widget, and the identity cell's text. The runtime reports the
  // values of controls that were set.
  const shown = await reader
    .locator("marimo-ui-element")
    .evaluateAll((elements) => elements.map((element) => element.getAttribute("object-id")));
  const { stream, widgets } = await disclosed(reader, "readonly");
  const read = Object.keys(widgets.values);
  expect(read.length).toBeGreaterThan(0);
  expect(read.filter((id) => !shown.includes(id))).toEqual([]);
  expect(widgets.models).toEqual([]);
  for (const marker of ["Level", "count is", "Euler"]) {
    expect(stream).not.toContain(marker);
  }
  await page.close();
  await reader.close();
});

test("a view without controls disables every kind of control for every input", async ({
  studio,
}) => {
  const page = await studio.open("readonly");
  const kinds = page.locator(host("kinds"));
  await expect(kinds).toHaveAttribute("data-state", "ready");
  const parts = [
    kinds.getByRole("slider", { name: "Kind slider" }),
    kinds.getByRole("slider", { name: "Minimum" }),
    kinds.getByRole("slider", { name: "Maximum" }),
    kinds.getByRole("textbox", { name: /Kind number/ }),
    kinds.getByRole("combobox", { name: "Kind dropdown" }),
    kinds.getByRole("button", { name: "Kind tags" }),
    kinds.getByRole("radio", { name: "fast" }),
    kinds.getByRole("checkbox", { name: "Kind check" }),
    kinds.getByRole("switch", { name: "Kind toggle" }),
    kinds.getByRole("textbox", { name: "Kind note" }),
    kinds.getByRole("spinbutton", { name: /year/ }),
    kinds.getByRole("button", { name: "Kind press" }),
  ];
  for (const part of parts) {
    await expect(part).toBeDisabled();
  }
  await expect(kinds.getByRole("slider", { name: "Kind slider" })).toHaveAttribute(
    "aria-valuenow",
    "20",
  );
  await expect(kinds.getByRole("combobox", { name: "Kind dropdown" })).toHaveValue("All");

  const thumb = slider(page);
  await thumb.focus();
  await page.keyboard.press("ArrowRight");
  const box = await thumb.boundingBox();
  if (box !== null) {
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + 80, box.y + box.height / 2);
    await page.mouse.up();
  }
  await kinds.getByRole("checkbox", { name: "Kind check" }).click({ force: true });

  await expect(thumb).toHaveAttribute("aria-valuenow", String(await settled(page)));
  await expect(kinds.getByRole("checkbox", { name: "Kind check" })).not.toBeChecked();
  await page.close();
});
