import type { Page } from "@playwright/test";

import type { Provider, Starters } from "./providers.ts";

import { expect, PROVIDERS, test } from "./providers.ts";

// The tests share one worker, so each host's fixture starts once.
test.describe.configure({ mode: "default" });

const RENDERS = new Set<Provider>(["typst", "latex"]);
const pageReady = 'html[data-marimo-studio-state="ready"]';
const render = 'marimo-output[render^="main."]';
const cell = (name: string) => `marimo-cell[name="${name}"]`;
// A page whose notebook runs in it loads Pyodide and the notebook's packages first.
const STARTED = { timeout: 60_000 };

const skipUnavailable = (starters: Starters, provider: Provider) => {
  const reason = starters.unavailable(provider);
  if (process.env.CI && reason !== undefined) {
    throw new Error(`CI runs every provider, but ${provider} is unavailable: ${reason}`);
  }
  test.skip(reason !== undefined, reason);
};

/** The starter's results: the slider and the cell it drives, or the PDF a render compiled. */
const showsResults = async (page: Page, provider: Provider) => {
  await expect(page.locator(pageReady)).toBeAttached(STARTED);
  if (RENDERS.has(provider)) {
    const host = page.locator(render);
    await expect(host).toHaveAttribute("data-state", "ready");
    await expect(host.locator(".page .textLayer").first()).toContainText(
      "Connect a notebook value",
    );
    return;
  }
  await expect(page.locator(cell("level"))).toHaveAttribute("data-state", "ready");
  await expect(page.locator(cell("level")).getByRole("slider")).toBeVisible();
  await expect(page.locator(cell("squared"))).toHaveAttribute("data-state", "ready");
  await expect(page.locator(cell("squared"))).toContainText("Squared: 9");
};

test.describe("server host", { tag: "@providers" }, () => {
  for (const provider of PROVIDERS) {
    test(`a ${provider} view from its starter shows its results`, async ({
      starters,
      sessionViews,
    }) => {
      skipUnavailable(starters, provider);
      const page = await sessionViews.context.newPage();
      await page.goto(sessionViews.url(provider));

      await showsResults(page, provider);
      await page.close();
    });
  }
});

test.describe("phone screen", { tag: "@providers" }, () => {
  for (const provider of PROVIDERS) {
    for (const colorScheme of ["light", "dark"] as const) {
      test(`a ${provider} view from its starter fits a 390 px screen in ${colorScheme} mode`, async ({
        starters,
        sessionViews,
      }) => {
        skipUnavailable(starters, provider);
        const page = await sessionViews.context.newPage();
        await page.setViewportSize({ width: 390, height: 844 });
        await page.emulateMedia({ colorScheme });
        await page.goto(sessionViews.url(provider));

        await showsResults(page, provider);
        // The fixture's wide chart and table are what push a page sideways.
        for (const name of ["trend", "readings"]) {
          const host = page.locator(cell(name));
          if ((await host.count()) > 0) {
            await expect(host.first()).toHaveAttribute("data-state", "ready");
          }
        }
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
        );
        expect(overflow).toBeLessThanOrEqual(0);
        await page.close();
      });
    }
  }
});

test.describe("snapshot host", { tag: "@providers" }, () => {
  for (const provider of PROVIDERS) {
    test(`an exported ${provider} view from its starter shows its results`, async ({
      page,
      starters,
      snapshotViews,
    }) => {
      skipUnavailable(starters, provider);
      await page.goto(snapshotViews.url(provider));

      await showsResults(page, provider);
    });
  }
});

test.describe("browser host", { tag: "@providers" }, () => {
  for (const provider of PROVIDERS) {
    if (RENDERS.has(provider)) {
      test(`an exported ${provider} view reports render-results-unavailable`, async ({
        page,
        starters,
        browserViews,
      }) => {
        skipUnavailable(starters, provider);
        await page.goto(browserViews.url(provider));

        await expect(page.locator(pageReady)).toBeAttached(STARTED);
        await expect(page.locator(render)).toHaveAttribute("data-state", "error");
        await expect(page.locator(render)).toHaveAttribute(
          "data-marimo-diagnostic-code",
          "render-results-unavailable",
        );
      });
      continue;
    }
    test(`an exported ${provider} view from its starter shows its results`, async ({
      page,
      starters,
      browserViews,
    }) => {
      skipUnavailable(starters, provider);
      await page.goto(browserViews.url(provider));

      await showsResults(page, provider);
    });
  }
});
