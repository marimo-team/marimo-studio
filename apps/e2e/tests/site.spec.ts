import type { Page } from "@playwright/test";

import { expect, test } from "./site.ts";
import { untilReady } from "./studio.ts";

const expectedHeads = (page: Page, source: "theory" | "lab") =>
  page.locator(`[mo-value="expected_heads"][mo-source="${source}"]`);
const slider = (page: Page) =>
  page.frameLocator('marimo-cell[source="lab"][name="coin_bias"] iframe').getByRole("slider");
const chart = (page: Page, coin: string, chanceOfFive: string) =>
  page
    .getByRole("article", { name: coin })
    .frameLocator('marimo-cell[name="probability_chart"] iframe')
    .getByRole("img", {
      name: new RegExp(`Chance of each head count: .*5: ${RegExp.escape(chanceOfFive)}%`),
    });

const showsComparison = async (page: Page, heads: number) => {
  await expect(page.getByRole("heading", { name: "How many heads?" })).toBeVisible();
  await expect(expectedHeads(page, "theory")).toHaveText("5", { timeout: 45_000 });
  await expect(expectedHeads(page, "lab")).toHaveText(String(heads), { timeout: 45_000 });
  await expect(slider(page)).toHaveAttribute("aria-valuenow", String(heads * 10));
};

const showsLesson = async (page: Page, heads: number) => {
  await expect(page.getByRole("heading", { name: "Why the middle wins" })).toBeVisible();
  await expect(page.locator('[mo-value="probability_of_five"]')).toHaveText("24.61");
  await expect(expectedHeads(page, "lab")).toHaveText(String(heads));
  await expect(slider(page)).toHaveAttribute("aria-valuenow", String(heads * 10));
};

const requestsFrom = (page: Page) => {
  const requests: Array<URL> = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.protocol === "http:" || url.protocol === "https:") {
      requests.push(url);
    }
  });
  return requests;
};

test("opening a site routes each value and chart to its source and shares the lab across pages", async ({
  page,
  openSite,
}) => {
  const requests = requestsFrom(page);
  await page.goto(openSite);
  await showsComparison(page, 7);
  await expect(chart(page, "The fair coin", "24.61")).toBeVisible();
  await expect(chart(page, "The adjustable coin", "10.29")).toBeVisible();

  await slider(page).press("ArrowRight");
  await showsComparison(page, 7.5);
  await expect(chart(page, "The fair coin", "24.61")).toBeVisible();
  await expect(chart(page, "The adjustable coin", "5.84")).toBeVisible();
  expect(requests.map(({ pathname }) => pathname)).toEqual(
    expect.arrayContaining([
      expect.stringMatching(/^\/compare\/sources\/theory\/api\/marimo\/v1\//),
      expect.stringMatching(/^\/compare\/sources\/lab\/api\/marimo\/v1\//),
    ]),
  );

  const values = await page.evaluate(async () => {
    const { connect } = await import("marimo-studio");
    const theory = await connect("theory");
    try {
      const lab = await connect("lab");
      try {
        return await Promise.all([theory.value("expected_heads"), lab.value("expected_heads")]);
      } finally {
        lab.close();
      }
    } finally {
      theory.close();
    }
  });
  expect(values.map(({ value }) => value)).toEqual([5, 7.5]);

  const compareOrigin = new URL(page.url()).origin;
  await page.getByRole("link", { name: "Lesson", exact: true }).click();
  await showsLesson(page, 7.5);
  expect(new URL(page.url()).origin).not.toBe(compareOrigin);

  await page.getByRole("link", { name: "Compare", exact: true }).click();
  await showsComparison(page, 7.5);
  expect(new URL(page.url()).origin).toBe(compareOrigin);
});

test("identically named native controls update their own notebooks independently", async ({
  page,
  twoLabs,
}) => {
  await page.goto(twoLabs);
  const other = page.frameLocator('marimo-cell[source="theory"] iframe').getByRole("slider");
  const compare = async (theory: number, lab: number) => {
    await expect(expectedHeads(page, "theory")).toHaveText(String(theory), { timeout: 45_000 });
    await expect(expectedHeads(page, "lab")).toHaveText(String(lab), { timeout: 45_000 });
    await expect(other).toHaveAttribute("aria-valuenow", String(theory * 10));
    await expect(slider(page)).toHaveAttribute("aria-valuenow", String(lab * 10));
  };
  await compare(7, 7);
  await other.press("ArrowLeft");
  await compare(6.5, 7);
  await slider(page).press("End");
  await compare(6.5, 8);
  await other.press("Home");
  await compare(2, 8);
});

test("an isolated output shows a control's open menu over the content after it", async ({
  page,
  menuSite,
}) => {
  await page.goto(menuSite);
  const output = page.frameLocator('marimo-cell[source="menus"] iframe');
  const field = output.getByText("Select...");
  const after = page.getByText("Below the flavors");
  await expect(field).toBeVisible({ timeout: 45_000 });
  const before = await after.boundingBox();
  await field.click();
  const last = output.getByRole("option", { name: "Flavor 5" });
  await expect(last).toBeVisible();
  // The frame draws everything inside its box and clips the rest, so the
  // option shows where the page hit-tests to the frame.
  const box = await last.boundingBox();
  if (box === null) {
    throw new Error("The option has no bounds");
  }
  const covered = () =>
    page.evaluate(
      ([x, y]) => document.elementFromPoint(x, y)?.localName,
      [box.x + box.width / 2, box.y + box.height / 2],
    );

  await expect.poll(covered).toBe("iframe");
  expect(await after.boundingBox()).toStrictEqual(before);
  await last.click();
  await expect(output.getByRole("option", { name: "Flavor 5", selected: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(output.getByRole("listbox")).toHaveCount(0);
  await expect.poll(covered).not.toBe("iframe");
  await expect(output.getByText("Flavor 5")).toBeVisible();
});

test("a discovered forecast restores its retained output alongside the live Coin Lab", async ({
  page,
  observedSite,
}) => {
  await page.goto(observedSite.url);
  const forecast = page.frameLocator('marimo-cell[source="forecast"][name="coin_bias"] iframe');
  const initial = forecast.getByRole("heading", { name: "Forecast: 6 heads" });
  await expect(initial).toBeVisible();
  await expect(expectedHeads(page, "lab")).toHaveText("7", { timeout: 45_000 });
  await expect(slider(page)).toHaveAttribute("aria-valuenow", "70");

  const api = new URL("sources/forecast/api/marimo/v1/", page.url());
  const cookie = (await page.context().cookies(api.origin))
    .map(({ name, value }) => `${name}=${value}`)
    .join("; ");
  const catalog = await untilReady(new URL("events", api).href, { cookie });
  expect(catalog.map(({ event }) => event)).toEqual(["host", "project", "notebook", "ready"]);
  expect(catalog.find(({ event }) => event === "project")?.data).toMatchObject({
    project: { id: "proj-forecast" },
  });
  const notebook = catalog.find(({ event }) => event === "notebook")?.data.notebook;
  expect(notebook).toMatchObject({ id: "nb-forecast", path: null, operations: [] });

  const snapshot = await untilReady(new URL("notebooks/nb-forecast/events", api).href, { cookie });
  expect(snapshot.find(({ event }) => event === "runtime")).toBeUndefined();
  const cell = snapshot.find(({ event }) => event === "cell")?.data.cell;
  expect(cell).toMatchObject({ name: "coin_bias", code: null });
  expect(snapshot.find(({ event }) => event === "output")?.data).toMatchObject({
    output: { media: { mimetype: "text/html", metadata: { producer: "mori", interval: [5, 7] } } },
  });
  const labCellId = await page.evaluate(async () => {
    const { connect } = await import("marimo-studio");
    const lab = await connect("lab");
    try {
      return lab.cell("coin_bias")?.id;
    } finally {
      lab.close();
    }
  });
  expect(labCellId).toBe(cell?.id);

  await slider(page).press("ArrowRight");
  await expect(expectedHeads(page, "lab")).toHaveText("7.5");
  await expect(initial).toBeVisible();

  observedSite.replaceForecast(4);
  const updated = forecast.getByRole("heading", { name: "Forecast: 4 heads" });
  await expect(updated).toBeVisible();
  expect(observedSite.resumedFrom).toContain("forecast-1");
  await expect(initial).toHaveCount(0);
  await expect(slider(page)).toHaveAttribute("aria-valuenow", "75");
  await slider(page).press("ArrowRight");
  await expect(expectedHeads(page, "lab")).toHaveText("8");
  await expect(updated).toBeVisible();
  expect(observedSite.unexpectedRequests).toEqual([]);
});

test("a page reports its notebook host going away and picks it up again when it returns", async ({
  page,
  observedSite,
}) => {
  test.setTimeout(240_000);
  const root = page.locator("html");
  const forecast = page
    .frameLocator('marimo-cell[source="forecast"][name="coin_bias"] iframe')
    .getByRole("heading", { name: "Forecast: 6 heads" });
  const notice = page.locator("[data-marimo-studio-notice]");
  const connection = () =>
    page.evaluate(() =>
      marimoStudio
        .diagnostics()
        .filter(({ scope, source }) => scope === "runtime" && source === "forecast")
        .map(({ code, severity }) => ({ code, severity })),
    );
  await page.goto(observedSite.url);
  await expect(forecast).toBeVisible();

  await observedSite.stopHost();

  await expect(root).toHaveAttribute("data-marimo-studio-state", "reconnecting", {
    timeout: 15_000,
  });
  await expect(notice).toContainText("lost its connection to the notebook");
  await expect(forecast).toBeVisible();
  await expect(root).toHaveAttribute("data-marimo-studio-state", "error", { timeout: 45_000 });
  expect(await connection()).toEqual([{ code: "host-unavailable", severity: "error" }]);

  await observedSite.startHost();

  await expect(root).not.toHaveAttribute("data-marimo-studio-state", "error", {
    timeout: 30_000,
  });
  await expect
    .poll(connection, { timeout: 30_000 })
    .not.toContainEqual(expect.objectContaining({ code: "host-unavailable" }));
  await expect(forecast).toBeVisible();
});

test("readers share the recorded theory and keep separate live lab values", async ({
  browser,
  page,
  servedSite,
}) => {
  const requests = requestsFrom(page);
  await page.goto(servedSite);
  await showsComparison(page, 7);
  await slider(page).press("ArrowRight");
  await showsComparison(page, 7.5);

  const otherReader = await browser.newContext();
  try {
    const other = await otherReader.newPage();
    await other.goto(servedSite);
    await showsComparison(other, 7);
    await slider(other).press("ArrowLeft");
    await showsComparison(other, 6.5);

    await page.getByRole("link", { name: "Lesson", exact: true }).click();
    await showsLesson(page, 7.5);
    await other.getByRole("link", { name: "Lesson", exact: true }).click();
    await showsLesson(other, 6.5);

    const paths = requests.map(({ pathname }) => pathname);
    expect(paths).toEqual(
      expect.arrayContaining([
        expect.stringMatching(/^\/compare\/sources\/lab\/api\/marimo\/v1\//),
        expect.stringMatching(/^\/lesson\/sources\/lab\/api\/marimo\/v1\//),
      ]),
    );
    expect(paths.filter((path) => path.includes("/sources/theory/api/marimo/v1/"))).toEqual([]);
  } finally {
    await otherReader.close();
  }
});

test("the exported site shows both recordings and follows page links below a nested prefix", async ({
  page,
  exportedSite,
}) => {
  const requests = requestsFrom(page);
  const base = new URL(exportedSite);
  const compare = new URL("compare/", base);
  const lesson = new URL("lesson/", base);
  await page.goto(base.href);
  await expect(page).toHaveURL(compare.href);
  await showsComparison(page, 7);
  await expect(chart(page, "The fair coin", "24.61")).toBeVisible();
  await expect(chart(page, "The adjustable coin", "10.29")).toBeVisible();

  await slider(page).press("ArrowRight");
  await showsComparison(page, 7.5);
  await expect(chart(page, "The adjustable coin", "5.84")).toBeVisible();
  await expect(chart(page, "The fair coin", "24.61")).toBeVisible();

  await page.getByRole("link", { name: "Lesson", exact: true }).click();
  await expect(page).toHaveURL(lesson.href);
  await showsLesson(page, 7);

  await page.getByRole("link", { name: "Compare", exact: true }).click();
  await expect(page).toHaveURL(compare.href);
  await showsComparison(page, 7);

  expect(
    requests
      .filter((url) => url.origin !== base.origin || !url.pathname.startsWith(base.pathname))
      .map(({ href }) => href),
  ).toEqual([]);
  expect(requests.filter(({ pathname }) => pathname.includes("/api/marimo/v1/"))).toEqual([]);
});
test("the editor inspects both notebooks and attaches a running source without granting the page access", async ({
  page,
  editorSite,
}) => {
  await page.setViewportSize({ width: 1480, height: 900 });
  await page.goto(editorSite.url);
  const sheet = page.getByRole("complementary", { name: "Notebook sources" });
  const preview = page.frameLocator('iframe[title="compare view"]:not([data-loading])');
  await expect(preview.locator('[mo-value="expected_heads"][mo-source="lab"]')).toHaveText("7", {
    timeout: 45_000,
  });
  await expect(page.getByRole("tab", { name: "index.html" })).toBeVisible();
  await expect(sheet.getByRole("link", { name: "Open lab in marimo" })).toBeVisible();
  await expect(sheet.getByRole("link", { name: "Open theory in marimo" })).toBeVisible();
  await sheet.getByRole("searchbox").fill("expected_heads");
  const detail = sheet.getByRole("region", { name: "Result preview" });
  await sheet.getByRole("button", { name: /theory variable expected_heads, Ready/ }).hover();
  await expect(detail).toContainText("5.0");
  await sheet.getByRole("button", { name: /lab variable expected_heads, Ready/ }).focus();
  await expect(detail).toContainText("7.0");
  await preview
    .frameLocator('marimo-cell[name="coin_bias"] iframe')
    .getByRole("slider")
    .press("ArrowRight");
  await expect(detail).toContainText("7.5", { timeout: 15_000 });
  await sheet.getByRole("button", { name: "Add source" }).click();
  await sheet.getByRole("button", { name: /Forecast/ }).click();
  await expect(sheet.getByRole("textbox", { name: "Source name" })).toHaveValue("forecast");
  await sheet.getByRole("button", { name: "Add source" }).click();
  await sheet.getByRole("button", { name: /forecast cell coin_bias, Ready/ }).click();
  await expect(detail).toContainText("Forecast: 6 heads");
  await expect(sheet.getByRole("button", { name: "Copy grant" })).toBeVisible();
  await page.getByRole("tab", { name: /view.toml/ }).click();
  const editor = page.locator(".cm-content");
  await expect(editor).toContainText("sources.theory");
  await expect(editor).not.toContainText("sources.forecast");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.insertText("\n[sources.forecast]\ncapabilities = []\n");
  await expect(sheet.getByRole("button", { name: "Copy grant" })).toHaveCount(0, {
    timeout: 15_000,
  });
  await page.getByRole("tab", { name: "index.html" }).click();
  await expect(editor).toContainText("How many heads?");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.insertText(
    '<!doctype html><html><head><title>Results</title></head><body><main id="app-shell"><marimo-cell source="forecast" name="coin_bias"></marimo-cell></main></body></html>',
  );
  await expect(
    preview
      .frameLocator('marimo-cell[source="forecast"] iframe')
      .getByRole("heading", { name: "Forecast: 6 heads" }),
  ).toBeVisible({ timeout: 20_000 });
  expect(editorSite.unexpectedRequests).toEqual([]);
});

test("the Sources sheet copies HTML directly on click or Enter", async ({ page, editorSite }) => {
  await page.setViewportSize({ width: 1480, height: 900 });
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"], {
    origin: new URL(editorSite.url).origin,
  });
  await page.goto(editorSite.url);
  const sheet = page.getByRole("complementary", { name: "Notebook sources" });
  const variable = sheet.getByRole("button", { name: /lab variable expected_heads/ });
  const cell = sheet.getByRole("button", { name: /lab cell probability_chart/ });
  await variable.click();
  await expect(variable).toContainText("Copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    '<span mo-source="lab" mo-value="expected_heads"></span>',
  );
  await cell.press("Enter");
  await expect(cell).toContainText("Copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    '<marimo-cell source="lab" name="probability_chart"></marimo-cell>',
  );
});

test("editing a page can display the same named cell twice and update it again", async ({
  page,
  editorSite,
}) => {
  await page.setViewportSize({ width: 1480, height: 720 });
  await page.goto(editorSite.url);
  const preview = page.frameLocator('iframe[title="compare view"]:not([data-loading])');
  const charts = preview.locator('marimo-cell[source="lab"][name="probability_chart"]');
  const image = (index: number) => charts.nth(index).frameLocator("iframe").getByRole("img");
  await expect(image(0)).toBeVisible({ timeout: 45_000 });
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.insertText(
    '\n<marimo-cell source="lab" name="probability_chart"></marimo-cell>',
  );
  await expect(page.getByRole("alert").first()).toContainText("#app-shell");
  await page.keyboard.press("ControlOrMeta+z");
  await expect(page.getByRole("alert")).toHaveCount(0);
  const cell = editor.getByText(
    '<marimo-cell source="lab" name="probability_chart"></marimo-cell>',
    { exact: true },
  );
  await cell.click();
  await page.keyboard.press("End");
  await page.keyboard.insertText(
    '\n<marimo-cell source="lab" name="probability_chart"></marimo-cell>',
  );
  await expect(charts).toHaveCount(2);
  await expect(image(0)).toBeVisible();
  await expect(image(1)).toBeVisible();
  const [first, second] = await charts.evaluateAll((cells) =>
    cells.map((cell) => cell.getBoundingClientRect().top),
  );
  expect(second).toBeGreaterThan(first);
  const control = preview.frameLocator('marimo-cell[name="coin_bias"] iframe').getByRole("slider");
  await control.press("ArrowRight");
  for (const index of [0, 1]) {
    await expect(image(index)).toHaveAccessibleName(/5: 5\.84%/);
  }
  const offset = () => preview.locator("html").evaluate((root) => root.scrollTop);
  await preview.locator("html").evaluate((root) => {
    root.scrollTop = 120;
  });
  const before = await offset();
  expect(before).toBeGreaterThan(0);
  await editor.focus();
  await page.keyboard.insertText("<h2>Comparison updated</h2>");
  await expect(preview.getByRole("heading", { name: "Comparison updated" })).toBeVisible();
  await expect(image(1)).toHaveAccessibleName(/5: 5\.84%/);
  await expect(control).toHaveAttribute("aria-valuenow", "75");
  await expect.poll(offset).toBe(before);
});
