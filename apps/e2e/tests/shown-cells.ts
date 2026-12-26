import type { Page } from "@playwright/test";

import { expect } from "@playwright/test";

/**
 * Expect the `viewer` page to show the cells it hosts or lists in its
 * `view.toml`, and to say of every other cell that it does not show it.
 * The view has no `code`, so it shows no traceback. Every host the page can
 * run on meets the same expectation.
 */
export const expectShownCells = async (page: Page) => {
  const read = () =>
    page.evaluate(async () => {
      const { connect } = await import("marimo-studio");
      const notebook = await connect();
      const cells = ["summary", "medals", "broken", "identity", "refused"].map((name) => {
        const cell = notebook.cell(name);
        return {
          name,
          shown: cell?.shown,
          status: cell?.status,
          output: (cell?.output ?? null) !== null,
          error: cell?.error,
        };
      });
      notebook.close();
      return cells;
    });
  await expect.poll(read).toEqual([
    { name: "summary", shown: true, status: "succeeded", output: true, error: null },
    { name: "medals", shown: true, status: "succeeded", output: true, error: null },
    {
      name: "broken",
      shown: true,
      status: "failed",
      output: false,
      error: { name: "ZeroDivisionError", message: "division by zero" },
    },
    { name: "identity", shown: false, status: "succeeded", output: false, error: null },
    {
      name: "refused",
      shown: false,
      status: "failed",
      output: false,
      error: { name: "ValueError", message: "" },
    },
  ]);

  await page.evaluate(() => {
    for (const name of ["broken", "identity", "refused"]) {
      const host = document.createElement("marimo-cell");
      host.setAttribute("name", name);
      document.querySelector("#app-shell")?.append(host);
    }
  });
  const host = (name: string) => page.locator(`marimo-cell[name="${name}"]`);
  await expect(host("broken")).toHaveText("ZeroDivisionError: division by zero");
  await expect(host("identity")).toHaveText("This view does not show the cell identity.");
  await expect(host("refused")).toHaveText("This view does not show the cell refused.");
};
