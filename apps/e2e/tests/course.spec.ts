import type { Page } from "@playwright/test";

import { expect, test } from "./course.ts";
import { untilReady } from "./studio.ts";

const expectedHeads = (page: Page, source: "theory" | "lab") =>
  page.locator(`[mo-value="${source}:expected_heads"]`);
const slider = (page: Page) =>
  page.frameLocator('marimo-cell[name="lab:coin_bias"] iframe').getByRole("slider");
const chart = (page: Page, coin: string, chanceOfFive: string) =>
  page
    .getByRole("article", { name: coin })
    .frameLocator('marimo-cell[name$=":probability_chart"] iframe')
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
  await expect(page.locator('[mo-value="theory:probability_of_five"]')).toHaveText("24.61");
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

test("opening the course routes each value and chart to its source and shares the lab across pages", async ({
  page,
  openCourse,
}) => {
  const requests = requestsFrom(page);
  await page.goto(openCourse);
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
    const notebook = await connect();
    try {
      return await Promise.all(
        ["theory:expected_heads", "lab:expected_heads"].map((name) => notebook.value(name)),
      );
    } finally {
      notebook.close();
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
  const other = page.frameLocator('marimo-cell[name^="theory:"] iframe').getByRole("slider");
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
  menuCourse,
}) => {
  await page.goto(menuCourse);
  const output = page.frameLocator('marimo-cell[name^="menus:"] iframe');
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
  observedCourse,
}) => {
  await page.goto(observedCourse.url);
  const forecast = page.frameLocator('marimo-cell[name="forecast:coin_bias"] iframe');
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
    const notebook = await connect();
    try {
      return notebook.cell("lab:coin_bias")?.id;
    } finally {
      notebook.close();
    }
  });
  expect(labCellId).toBe(cell?.id);

  await slider(page).press("ArrowRight");
  await expect(expectedHeads(page, "lab")).toHaveText("7.5");
  await expect(initial).toBeVisible();

  observedCourse.replaceForecast(4);
  const updated = forecast.getByRole("heading", { name: "Forecast: 4 heads" });
  await expect(updated).toBeVisible();
  expect(observedCourse.resumedFrom).toContain("forecast-1");
  await expect(initial).toHaveCount(0);
  await expect(slider(page)).toHaveAttribute("aria-valuenow", "75");
  await slider(page).press("ArrowRight");
  await expect(expectedHeads(page, "lab")).toHaveText("8");
  await expect(updated).toBeVisible();
  expect(observedCourse.unexpectedRequests).toEqual([]);
});

test("a page reports its notebook host going away and picks it up again when it returns", async ({
  page,
  observedCourse,
}) => {
  test.setTimeout(240_000);
  const root = page.locator("html");
  const forecast = page
    .frameLocator('marimo-cell[name="forecast:coin_bias"] iframe')
    .getByRole("heading", { name: "Forecast: 6 heads" });
  const notice = page.locator("[data-marimo-studio-notice]");
  const connection = () =>
    page.evaluate(() =>
      marimoStudio
        .diagnostics()
        .filter(({ scope, source }) => scope === "runtime" && source === "forecast")
        .map(({ code, severity }) => ({ code, severity })),
    );
  await page.goto(observedCourse.url);
  await expect(forecast).toBeVisible();

  await observedCourse.stopHost();

  await expect(root).toHaveAttribute("data-marimo-studio-state", "reconnecting", {
    timeout: 15_000,
  });
  await expect(notice).toContainText("lost its connection to the notebook");
  await expect(forecast).toBeVisible();
  await expect
    .poll(connection, { timeout: 45_000 })
    .toEqual([{ code: "host-unavailable", severity: "error" }]);
  // The other notebooks keep the page usable.
  await expect(root).toHaveAttribute("data-marimo-studio-state", "ready");

  await observedCourse.startHost();

  await expect
    .poll(connection, { timeout: 30_000 })
    .not.toContainEqual(expect.objectContaining({ code: "host-unavailable" }));
  await expect(forecast).toBeVisible();
});

test("readers share the recorded theory and keep separate live lab values", async ({
  browser,
  page,
  servedCourse,
}) => {
  const requests = requestsFrom(page);
  await page.goto(servedCourse);
  await showsComparison(page, 7);
  await slider(page).press("ArrowRight");
  await showsComparison(page, 7.5);

  const otherReader = await browser.newContext();
  try {
    const other = await otherReader.newPage();
    await other.goto(servedCourse);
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

test("the export shows both recordings and follows page links below a nested prefix", async ({
  page,
  exportedCourse,
}) => {
  const requests = requestsFrom(page);
  const base = new URL(exportedCourse);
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

test.describe("a page that renders one document from both notebooks", () => {
  test.use({ paper: true });

  const showsPaper = async (page: Page, heads: number) => {
    await page.getByRole("link", { name: "Paper", exact: true }).click();
    const paper = page.locator('marimo-output[render="main.typ"]');
    await expect(paper).toHaveAttribute("data-state", "ready", { timeout: 60_000 });
    await expect(paper.locator(".page .textLayer").first()).toContainText(
      new RegExp(`averages 5\\s*heads and the adjustable coin ${RegExp.escape(String(heads))}`),
    );
  };

  const showsPaperOf = async (page: Page, course: string) => {
    await page.goto(course);
    await showsComparison(page, 7);
    await slider(page).press("ArrowRight");
    await showsComparison(page, 7.5);
    await showsPaper(page, 7.5);
  };

  test("renders it live while the course is open", async ({ page, openCourse }) => {
    await showsPaperOf(page, openCourse);
  });

  test("reads the recorded notebook beside the reader's own", async ({ page, servedCourse }) => {
    const requests = requestsFrom(page);
    await showsPaperOf(page, servedCourse);
    expect(
      requests.filter(({ pathname }) => pathname.includes("/sources/theory/api/marimo/v1/")),
    ).toEqual([]);
  });

  test("shows the render of the recorded states in the export", async ({
    page,
    exportedCourse,
  }) => {
    await page.goto(exportedCourse);
    await showsPaper(page, 7);
  });
});

test("the editor inspects both notebooks and adds a running one without granting it to a view", async ({
  page,
  editedCourse,
}) => {
  await page.setViewportSize({ width: 1480, height: 900 });
  await page.goto(editedCourse.url);
  await page.getByRole("button", { name: "Results" }).click();
  const sheet = page.getByRole("complementary", { name: "Results" });
  const preview = page.frameLocator('iframe[title="compare view"]:not([data-loading])');
  await expect(preview.locator('[mo-value="lab:expected_heads"]')).toHaveText("7", {
    timeout: 45_000,
  });
  await expect(page.getByRole("tab", { name: "index.html" })).toBeVisible();
  await expect(sheet.getByRole("button", { name: "Open lab in marimo" })).toBeVisible();
  await expect(sheet.getByRole("button", { name: "Open theory in marimo" })).toBeVisible();
  await sheet.getByRole("searchbox").fill("expected_heads");
  const detail = sheet.getByRole("region", { name: "Result preview" });
  await sheet.getByRole("button", { name: /theory variable expected_heads, Ready/ }).hover();
  await expect(detail).toContainText("5.0");
  await sheet.getByRole("button", { name: /lab variable expected_heads, Ready/ }).focus();
  await expect(detail).toContainText("7.0");
  await preview
    .frameLocator('marimo-cell[name="lab:coin_bias"] iframe')
    .getByRole("slider")
    .press("ArrowRight");
  await expect(detail).toContainText("7.5", { timeout: 15_000 });
  await sheet.getByRole("button", { name: "Add notebook" }).click();
  await sheet.getByRole("button", { name: /Forecast/ }).click();
  await expect(sheet.getByRole("textbox", { name: "Name" })).toHaveValue("forecast");
  await sheet.getByRole("button", { name: "Add notebook" }).click();
  await sheet.getByRole("button", { name: /forecast cell coin_bias, Ready/ }).click();
  await expect(detail).toContainText("Forecast: 6 heads");
  await expect(sheet.getByRole("button", { name: "Copy", exact: true })).toBeVisible();
  await page.getByRole("tab", { name: /view.toml/ }).click();
  const editor = page.locator(".cm-content");
  await expect(editor).toContainText("sources.theory");
  await expect(editor).not.toContainText("sources.forecast");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.insertText("\n[sources.forecast]\ncapabilities = []\n");
  await expect(sheet.getByRole("button", { name: "Copy", exact: true })).toHaveCount(0, {
    timeout: 15_000,
  });
  await page.getByRole("tab", { name: "index.html" }).click();
  await expect(editor).toContainText("How many heads?");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.insertText(
    '<!doctype html><html><head><title>Results</title></head><body><main id="app-shell"><marimo-cell name="forecast:coin_bias"></marimo-cell></main></body></html>',
  );
  await expect(
    preview
      .frameLocator('marimo-cell[name="forecast:coin_bias"] iframe')
      .getByRole("heading", { name: "Forecast: 6 heads" }),
  ).toBeVisible({ timeout: 20_000 });
  expect(editedCourse.unexpectedRequests).toEqual([]);
});

test("a result copies on click or Enter", async ({ page, editedCourse }) => {
  await page.setViewportSize({ width: 1480, height: 900 });
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"], {
    origin: new URL(editedCourse.url).origin,
  });
  await page.goto(editedCourse.url);
  await page.getByRole("button", { name: "Results" }).click();
  const sheet = page.getByRole("complementary", { name: "Results" });
  const variable = sheet.getByRole("button", { name: /lab variable expected_heads/ });
  const cell = sheet.getByRole("button", { name: /lab cell probability_chart/ });
  await variable.click();
  await expect(variable).toContainText("Copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    '<span mo-value="lab:expected_heads"></span>',
  );
  await cell.press("Enter");
  await expect(cell).toContainText("Copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    '<marimo-cell name="lab:probability_chart"></marimo-cell>',
  );
});

test("editing a view can display the same named cell twice and update it again", async ({
  page,
  editedCourse,
}) => {
  await page.setViewportSize({ width: 1480, height: 720 });
  await page.goto(editedCourse.url);
  const preview = page.frameLocator('iframe[title="compare view"]:not([data-loading])');
  const charts = preview.locator('marimo-cell[name="lab:probability_chart"]');
  const image = (index: number) => charts.nth(index).frameLocator("iframe").getByRole("img");
  await expect(image(0)).toBeVisible({ timeout: 45_000 });
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.insertText('\n<marimo-cell name="lab:probability_chart"></marimo-cell>');
  await expect(page.getByRole("alert").first()).toContainText("#app-shell");
  await page.keyboard.press("ControlOrMeta+z");
  await expect(page.getByRole("alert")).toHaveCount(0);
  const cell = editor.getByText('<marimo-cell name="lab:probability_chart"></marimo-cell>', {
    exact: true,
  });
  await cell.click();
  await page.keyboard.press("End");
  await page.keyboard.insertText('\n<marimo-cell name="lab:probability_chart"></marimo-cell>');
  await expect(charts).toHaveCount(2);
  await expect(image(0)).toBeVisible();
  await expect(image(1)).toBeVisible();
  const [first, second] = await charts.evaluateAll((cells) =>
    cells.map((cell) => cell.getBoundingClientRect().top),
  );
  expect(second).toBeGreaterThan(first);
  const control = preview
    .frameLocator('marimo-cell[name="lab:coin_bias"] iframe')
    .getByRole("slider");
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
