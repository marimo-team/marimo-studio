import type { Page } from "@playwright/test";

/**
 * The sizes the `values` view shows its figures at: `#bars`, a PNG output,
 * beside the `sketch` cell, where marimo shows the same figure, and
 * `#figure`, an SVG output.
 *
 * @module
 */
import { expect } from "@playwright/test";

/** The rendered and natural size of the image inside `host`, once it has loaded. */
const measure = async (page: Page, host: string) => {
  const image = page.locator(`${host} img`);
  await expect(image).toHaveJSProperty("complete", true);
  return image.evaluate((element: HTMLImageElement) => {
    const { width, height } = element.getBoundingClientRect();
    return { width, height, natural: [element.naturalWidth, element.naturalHeight] };
  });
};

/** Within a pixel, as rounding a display size to whole CSS pixels allows. */
const near = (actual: ReadonlyArray<number>, expected: ReadonlyArray<number>) =>
  actual.every((value, index) => Math.abs(value - (expected[index] ?? Number.NaN)) <= 1);

/**
 * Check that the PNG shows at the size marimo shows the figure, with twice its
 * pixels, and that the SVG shows at the size it states.
 */
export const expectFigureSizes = async (page: Page) => {
  const png = await measure(page, "#bars");
  const marimo = await measure(page, 'marimo-cell[name="sketch"]');
  const svg = await measure(page, "#figure");

  const shown = [png.width, png.height];
  const sizes = JSON.stringify({ png, marimo, svg });
  expect(near(shown, [marimo.width, marimo.height]), sizes).toBe(true);
  expect(near(png.natural, [2 * png.width, 2 * png.height]), sizes).toBe(true);
  expect(near([svg.width, svg.height], svg.natural), sizes).toBe(true);
};
