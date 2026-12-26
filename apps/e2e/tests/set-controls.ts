import type { Page } from "@playwright/test";

import { expect } from "@playwright/test";

/** Set `controls` as page code does, and return the code it was refused with, or null. */
export const set = (page: Page, controls: Record<string, number | string>) =>
  page.evaluate(async (controls) => {
    const { connect, StudioError } = await import("marimo-studio");
    const notebook = await connect();
    try {
      await notebook.set(controls);
      return null;
    } catch (cause) {
      return cause instanceof StudioError ? cause.code : String(cause);
    } finally {
      notebook.close();
    }
  }, controls);

/**
 * Expect the `states` page to set the slider `size` and the dropdown `color`
 * by their variables. Every host the page can run on meets the same
 * expectation: the results follow, and the controls the page shows move.
 */
export const expectSetControls = async (page: Page) => {
  const picked = page.locator("#picked");
  const choices = page.locator('marimo-cell[name="choices"]');
  await expect(picked).toHaveText("red 1");

  expect(await set(page, { size: 3, color: "blue" })).toBeNull();
  await expect(picked).toHaveText("blue 3");
  await expect(choices.getByRole("slider")).toHaveAttribute("aria-valuenow", "3");
  await expect(choices.getByRole("combobox")).toHaveValue(/blue/);

  // The reader takes over from the value the page set.
  await choices.getByRole("slider").focus();
  await page.keyboard.press("ArrowLeft");
  await expect(picked).toHaveText("blue 2");
  expect(await set(page, { color: "red" })).toBeNull();
  await expect(picked).toHaveText("red 2");

  expect(await set(page, { missing: 1 })).toBe("value-missing");
  expect(await set(page, { "lab:size": 1 })).toBe("unknown-source");
};
