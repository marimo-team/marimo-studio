import type { Page } from "@playwright/test";

import { expect, test } from "./studio.ts";

declare global {
  interface Window {
    // marimo's registry of control instances, a page global it keeps on `window`.
    readonly _marimo_private_UIElementRegistry?: {
      readonly entries: Map<string, { readonly elements: Set<Element> }>;
    };
  }
}

const host = (name: string) => `marimo-cell[name="${name}"]`;
const NATIVE = ["summary", "medals", "medal_chart", "identity", "level", "plain", "attachment"];
const RENDERER = "/_studio/assets/renderer/";

/** Wait until every host of the `native` view shows its result. */
const ready = async (page: Page) => {
  for (const name of NATIVE) {
    await expect(page.locator(host(name))).toHaveAttribute("data-state", "ready");
  }
};

/** The control instances marimo's registry holds, summed over its entries. */
const registered = (page: Page) =>
  page.evaluate(() => {
    const registry = window._marimo_private_UIElementRegistry;
    const entries = [...(registry?.entries.values() ?? [])];
    return {
      entries: entries.length,
      elements: entries.reduce((sum, entry) => sum + entry.elements.size, 0),
    };
  });

test("native output renders with marimo's renderer", { tag: "@marimo" }, async ({ studio }) => {
  const page = await studio.open("native");
  await ready(page);

  await expect(page.locator("[data-marimo-inert]")).toHaveCount(0);
  await expect(page.locator(host("medals")).getByRole("row")).toHaveCount(4);
  await expect(page.locator(host("medals")).getByText("Grace")).toBeVisible();
  await expect(
    page.locator(`${host("medal_chart")} .js-plotly-plot .main-svg`).first(),
  ).toBeVisible();
  await expect(page.locator(`${host("identity")} .katex`).first()).toBeVisible();
  await expect(page.locator(host("plain"))).toHaveText("plain text");
  await page.close();
});

test("marimo's Markdown and math have marimo's styles", async ({ studio }) => {
  const page = await studio.open("native");
  await ready(page);
  const identity = page.locator(host("identity"));
  await expect(identity.getByRole("heading", { name: "Euler's identity" })).toHaveCSS(
    "margin-block-end",
    "16px",
  );
  await expect(identity.locator(".katex-html").first()).toBeVisible();
  await expect
    .poll(() =>
      page.evaluate(() =>
        [...document.fonts].some(
          ({ family, status }) => family.includes("KaTeX_Main") && status === "loaded",
        ),
      ),
    )
    .toBe(true);
  await page.close();
});

test("marimo's theme follows the page's color scheme", async ({ studio }) => {
  const page = await studio.open("native");
  await page.emulateMedia({ colorScheme: "dark" });
  await ready(page);
  const output = page.locator(`${host("medals")} .marimo`).first();
  const scheme = (value: string) =>
    page.evaluate((value) => {
      document.documentElement.style.colorScheme = value;
    }, value);

  await scheme("light");
  await expect(output).toHaveClass(/\blight\b/);
  await scheme("light dark");
  await expect(output).toHaveClass(/\bdark\b/);
  await page.emulateMedia({ colorScheme: "light" });
  await expect(output).toHaveClass(/\blight\b/);
  await scheme("dark");
  await expect(output).toHaveClass(/\bdark\b/);
  await page.close();
});

for (const { theme, marimo } of [
  // `--color-blue-500`, which marimo's light slider takes in place of `--primary`.
  { theme: "light", marimo: [43, 127, 255] },
  // `--primary` of marimo's dark theme.
  { theme: "dark", marimo: [40, 135, 159] },
] as const) {
  test(`a ${theme} page's slider has marimo's colors until the page sets an accent`, async ({
    studio,
  }) => {
    const page = await studio.open("native");
    await page.emulateMedia({ colorScheme: theme });
    await ready(page);
    await page.evaluate((theme) => {
      document.documentElement.style.colorScheme = theme;
    }, theme);
    const slider = page.locator(host("level"));
    /** The colors of the thumb's border and of the fill, in 8-bit channels. */
    const colors = () =>
      Promise.all(
        [
          [slider.getByRole("slider"), "border-top-color"] as const,
          [slider.getByTestId("range"), "background-color"] as const,
        ].map(([part, property]) =>
          part.evaluate((element, property) => {
            const context = new OffscreenCanvas(1, 1).getContext("2d");
            if (context === null) {
              throw new Error("The browser has no canvas");
            }
            context.fillStyle = getComputedStyle(element).getPropertyValue(property);
            context.fillRect(0, 0, 1, 1);
            return Array.from(context.getImageData(0, 0, 1, 1).data).slice(0, 3);
          }, property),
        ),
      );
    await expect.poll(colors).toEqual([marimo, marimo]);
    await page.evaluate(() => {
      document.documentElement.style.setProperty("--marimo-cell-accent", "rgb(200, 100, 50)");
    });
    await expect.poll(colors).toEqual([
      [200, 100, 50],
      [200, 100, 50],
    ]);
    await page.close();
  });
}

test("a read-only slider keeps its displayed value after keyboard and pointer input", async ({
  studio,
}) => {
  const page = await studio.open("native");
  const errors: Array<Error> = [];
  page.on("pageerror", (error) => errors.push(error));
  await ready(page);
  const control = page.locator(`${host("level")} marimo-ui-element`);
  const slider = page.locator(host("level")).getByRole("slider");

  await expect(control).toHaveAttribute("aria-disabled", "true");
  await expect(slider).toHaveAttribute("aria-valuenow", "3");
  await slider.focus();
  await expect(slider).not.toBeFocused();
  await page.keyboard.press("ArrowRight");

  await expect(slider).toHaveAttribute("aria-valuenow", "3");
  await slider.scrollIntoViewIfNeeded();
  const bounds = await slider.boundingBox();
  if (bounds === null) {
    throw new Error("The slider has no bounds");
  }
  await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
  await page.mouse.down();
  await page.mouse.move(bounds.x + 40, bounds.y + bounds.height / 2);
  await page.mouse.up();
  await expect(slider).toHaveAttribute("aria-valuenow", "3");
  expect(errors).toStrictEqual([]);
  await page.close();
});

test("a read-only slider reports its label, value, and disabled state to assistive technology", async ({
  studio,
}) => {
  const page = await studio.open("native");
  await ready(page);
  await expect(page.locator(host("level")).getByRole("slider")).toHaveAttribute(
    "aria-valuenow",
    "3",
  );
  // Chromium's accessibility tree is what a screen reader reads.
  const cdp = await page.context().newCDPSession(page);
  const { nodes } = await cdp.send("Accessibility.getFullAXTree");
  const has = (node: (typeof nodes)[number] | undefined, name: string, value: unknown) =>
    node?.properties?.some((property) => property.name === name && property.value.value === value);
  const slider = nodes.find(
    (node) => node.role?.value === "slider" && node.name?.value === "Level",
  );
  const ancestors = [];
  for (let id = slider?.parentId; id !== undefined;) {
    const parent = nodes.find((node) => node.nodeId === id);
    ancestors.push(parent);
    id = parent?.parentId;
  }

  expect(slider?.ignored).toBe(false);
  expect(slider?.value?.value).toBe(3);
  expect([slider, ...ancestors].some((node) => has(node, "disabled", true))).toBe(true);
  await cdp.detach();
  await page.close();
});

test("an output update leaves an unrelated control focused", async ({ studio }) => {
  const page = await studio.open("controls");
  const summary = page.locator(`${host("summary")} #summary`);
  await expect(summary).toHaveText(/^Run [0-9]+$/);
  const before = await summary.textContent();
  const slider = page.locator(host("threshold")).getByRole("slider");
  await expect(page.locator(`${host("threshold")} marimo-ui-element`)).toHaveCount(1);
  await expect(page.locator(`${host("threshold")} marimo-ui-element`)).not.toHaveAttribute(
    "aria-disabled",
    "true",
  );
  await slider.focus();
  await expect(slider).toBeFocused();

  await studio.run("summary");

  await expect(summary).not.toHaveText(before ?? "");
  await expect(slider).toBeFocused();
  await page.close();
});

test("removing a host releases its controls", async ({ studio }) => {
  const page = await studio.open("native");
  await ready(page);
  const initial = await registered(page);
  const slider = page.locator(host("level")).getByRole("slider");
  await expect(slider).toBeVisible();

  for (let cycle = 0; cycle < 3; cycle++) {
    await page.evaluate((selector) => document.querySelector(selector)?.remove(), host("level"));
    await expect
      .poll(() => registered(page))
      .toStrictEqual({ entries: initial.entries - 1, elements: initial.elements - 1 });
    await page.evaluate(() => {
      const element = document.createElement("marimo-cell");
      element.setAttribute("name", "level");
      document.querySelector("#app-shell")?.append(element);
    });
    await expect(slider).toBeVisible();
    await expect.poll(() => registered(page)).toStrictEqual(initial);
  }
  await page.close();
});

test("relative file URLs in output resolve under the view root", async ({ studio }) => {
  const page = await studio.open("native");
  await ready(page);

  const attachment = page.locator(`${host("attachment")} img`);
  await expect(attachment).toHaveAttribute("src", /^\.\/@file\/\d+-[^/]+\.png$/);
  expect(await attachment.evaluate((image: HTMLImageElement) => image.src)).toMatch(
    new RegExp(`^${studio.origin("native")}/native/@file/`),
  );
  await page.close();
});

test("a page that shows only plain text loads no renderer chunk", async ({ studio }) => {
  const page = await studio.context.newPage();
  const requests: Array<string> = [];
  page.on("request", (request) => requests.push(new URL(request.url()).pathname));
  await page.goto(studio.url("plain"));

  await expect(page.locator(host("plain"))).toHaveAttribute("data-state", "ready");
  await expect(page.locator(host("plain"))).toHaveText("plain text");
  await expect(page.locator('html[data-marimo-studio-state="ready"]')).toBeAttached();
  expect(requests.filter((path) => path.startsWith(RENDERER))).toStrictEqual([]);
  expect(requests).toContain("/_studio/assets/runtime.js");
  await page.close();
});
