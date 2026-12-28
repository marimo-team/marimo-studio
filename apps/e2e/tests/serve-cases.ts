/**
 * The cases of reader serving behind a reverse proxy. `serve-strip.spec.ts`
 * and `serve-keep.spec.ts` run them in each proxy mode.
 *
 * @module
 */
import type { Page } from "@playwright/test";

import { expect, PASSWORD, test } from "./served.ts";

const host = (name: string) => `marimo-cell[name="${name}"]`;
const slider = (page: Page) => page.locator(host("threshold")).getByRole("slider");
const threshold = (page: Page) => page.locator(`${host("threshold_out")} #threshold-out`);

/** Move the slider `steps` steps to the right from its first value, 10. */
const move = async (page: Page, steps: number) => {
  await expect(threshold(page)).toHaveText("Threshold 10");
  await slider(page).focus();
  for (let step = 0; step < steps; step++) {
    await page.keyboard.press("ArrowRight");
  }
  await expect(slider(page)).toHaveAttribute("aria-valuenow", String(10 + steps));
};

/** The cases every proxy mode passes, for a spec that selects the mode. */
export const servingCases = () => {
  test("the login page signs a reader in with the password", async ({ readers }) => {
    const context = await readers.reader();
    const page = await context.newPage();
    await page.goto(readers.url("controls"));
    await expect(page.locator("html")).toHaveAttribute("data-marimo-studio-state", "login");
    await page.getByLabel("Password").fill("not the password");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("status")).toHaveText("That password is not right.");

    await page.getByLabel("Password").fill(PASSWORD);
    await page.getByRole("button", { name: "Sign in" }).click();

    await expect(page.locator(host("threshold"))).toHaveAttribute("data-state", "ready");
    expect(new URL(page.url()).pathname).toBe(new URL(readers.url("controls")).pathname);
    await context.close();
  });

  test("two readers hold their own control values", async ({ readers }) => {
    const ada = await readers.signedIn("controls");
    const grace = await readers.signedIn("controls");

    await move(ada, 3);
    await expect(threshold(ada)).toHaveText("Threshold 13");
    await move(grace, 5);
    await expect(threshold(grace)).toHaveText("Threshold 15");

    await expect(threshold(ada)).toHaveText("Threshold 13");
    await expect(slider(ada)).toHaveAttribute("aria-valuenow", "13");
    await ada.context().close();
    await grace.context().close();
  });

  test("a reader's page without controls shows the value their other page set", async ({
    readers,
  }) => {
    const controls = await readers.signedIn("controls");
    const readonly = await controls.context().newPage();
    await readonly.goto(readers.url("readonly"));
    await expect(threshold(readonly)).toHaveText("Threshold 10");

    await move(controls, 4);

    await expect(threshold(readonly)).toHaveText("Threshold 14");
    await expect(slider(readonly)).toHaveAttribute("aria-valuenow", "14");
    await expect(slider(readonly)).toBeDisabled();
    await controls.context().close();
  });

  test("the root opens the default view below the prefix", async ({ readers }) => {
    const page = await readers.signedIn("controls");
    await page.goto(readers.root);

    await expect(page).toHaveURL(readers.url("runner"));
    await page.context().close();
  });

  test("a view that declares states runs its controls on the reader's notebook", async ({
    readers,
  }) => {
    const page = await readers.signedIn("states");
    const size = page.locator(host("choices")).getByRole("slider");
    await expect(page.locator("#picked")).toHaveText("red 1");

    await size.focus();
    for (let step = 0; step < 3; step++) {
      await page.keyboard.press("ArrowRight");
    }

    await expect(page.locator(host("choice_out"))).toContainText("Picked red 4");
    await expect(page.locator("#picked")).toHaveText("red 4");
    await page.context().close();
  });

  test("a Typst view shows the PDF it rendered from the reader's notebook", async ({ readers }) => {
    const page = await readers.signedIn("paper");
    const render = page.locator('marimo-output[render="main.typ"]');
    await expect(render).toHaveAttribute("data-state", "ready", { timeout: 60_000 });

    await expect(render.locator(".page .textLayer").first()).toContainText("Total medals: 42");
    await page.context().close();
  });
};
