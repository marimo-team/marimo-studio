/** A notebook that names a second one beside it, on one page of its views. */
import type { Page } from "@playwright/test";

import { test as base, expect } from "@playwright/test";
import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import type { Workspace } from "./course.ts";

import { launch } from "./course.ts";
import { serve, studio } from "./exported.ts";
import { fixtures, marimo } from "./studio.ts";

const test = base.extend<{ workspace: Workspace }>({
  workspace: async ({ browserName: _browser }, use) => {
    const root = await mkdtemp(join(tmpdir(), "marimo-studio-e2e-two-"));
    try {
      const folder = join(root, "project");
      const scratch = join(root, "scratch");
      await cp(join(fixtures, "two-notebooks"), folder, { recursive: true });
      await mkdir(scratch);
      await use({
        root,
        project: join(folder, "analysis.py"),
        state: join(root, "state"),
        scratch,
      });
    } finally {
      await rm(root, { recursive: true, force: true });
    }
  },
});

const value = (page: Page, name: string) => page.locator(`[mo-value="${name}"]`);

/** Move the slider of each notebook, which bears one name in both. */
const showsBoth = async (page: Page) => {
  await expect(value(page, "doubled")).toHaveText("8", { timeout: 120_000 });
  await expect(value(page, "rates:doubled")).toHaveText("2", { timeout: 120_000 });

  await page.locator('marimo-cell[name="amount"]').getByRole("slider").press("ArrowRight");
  await expect(value(page, "doubled")).toHaveText("10");
  await expect(value(page, "rates:doubled")).toHaveText("2");

  await page
    .frameLocator('marimo-cell[name="rates:amount"] iframe')
    .getByRole("slider")
    .press("ArrowRight");
  await expect(value(page, "rates:doubled")).toHaveText("4");
  await expect(value(page, "doubled")).toHaveText("10");
};

test("a page reads its own notebook by plain names and a second one by its prefix", async ({
  page,
  workspace,
}) => {
  test.slow();
  await launch(workspace, "open", async (url) => {
    await page.goto(url);
    await showsBoth(page);
  });
});

const COUNTER = `
@app.cell
def counter(mo):
    import anywidget
    import traitlets

    class Counter(anywidget.AnyWidget):
        _esm = """
        export default {
          render({ model, el }) {
            const button = document.createElement("button");
            button.textContent = "count is " + model.get("count");
            el.append(button);
          },
        };
        """
        count = traitlets.Int(3).tag(sync=True)

    counter = mo.ui.anywidget(Counter())
    counter
    return (counter,)


if __name__`;

test("an export shows the widget of a second notebook", async ({ page, workspace }) => {
  test.slow();
  const folder = dirname(workspace.project);
  const rates = join(folder, "rates.py");
  await writeFile(rates, (await readFile(rates, "utf8")).replace("\nif __name__", COUNTER));
  const document = join(folder, "studio/analysis/dashboard/index.html");
  await writeFile(
    document,
    (await readFile(document, "utf8")).replace(
      "</main>",
      '<marimo-cell name="rates:counter"></marimo-cell></main>',
    ),
  );
  const output = join(workspace.root, "web");
  const result = await studio(
    [
      "view",
      "export",
      "dashboard",
      "--target",
      workspace.project,
      "--output",
      output,
      "--marimo",
      marimo,
      "--json",
    ],
    workspace.state,
  );
  expect(result.code, result.stderr).toBe(0);

  const { server, origin } = await serve(output);
  try {
    await page.goto(`${origin}/`);
    await expect(
      page.frameLocator('marimo-cell[name="rates:counter"] iframe').getByRole("button"),
    ).toHaveText("count is 3");
    await expect(value(page, "rates:doubled")).toHaveText("2");
  } finally {
    await new Promise<void>((done) => {
      server.close(() => done());
      server.closeAllConnections();
    });
  }
});

test("an exported render follows the states of both notebooks", async ({ page, workspace }) => {
  test.slow();
  const folder = dirname(workspace.project);
  await cp(join(fixtures, "summary"), join(folder, "studio/analysis/summary"), { recursive: true });
  const notebook = await readFile(workspace.project, "utf8");
  await writeFile(
    workspace.project,
    notebook.replace('["marimo-studio"]', '["marimo-studio", "marimo-studio-e2e-provider"]'),
  );
  const output = join(workspace.root, "web");
  const result = await studio(
    [
      "view",
      "export",
      "summary",
      "--target",
      workspace.project,
      "--output",
      output,
      "--marimo",
      marimo,
      "--json",
    ],
    workspace.state,
  );
  expect(result.code, result.stderr).toBe(0);

  const { server, origin } = await serve(output);
  try {
    await page.goto(`${origin}/`);
    const summary = page
      .locator('marimo-output[render="summary.html"]')
      .frameLocator("iframe")
      .locator("p");
    await expect(summary).toHaveText("8 and 2");
    await showsBoth(page);
    await expect(summary).toHaveText("10 and 4");
    await page.locator('marimo-cell[name="amount"]').getByRole("slider").press("ArrowLeft");
    await expect(summary).toHaveText("8 and 4");
  } finally {
    await new Promise<void>((done) => {
      server.close(() => done());
      server.closeAllConnections();
    });
  }
});

test("an export runs both notebooks in the page", async ({ page, workspace }) => {
  test.slow();
  const notebook = await readFile(workspace.project, "utf8");
  await writeFile(
    workspace.project,
    notebook.replace("# default =", '# host = "browser"\n# default ='),
  );
  const output = join(workspace.root, "web");
  const result = await studio(
    ["view", "export", "dashboard", "--target", workspace.project, "--output", output, "--json"],
    workspace.state,
  );
  expect(result.code, result.stderr).toBe(0);

  const { server, origin } = await serve(output);
  try {
    await page.goto(`${origin}/`);
    await showsBoth(page);
  } finally {
    await new Promise<void>((done) => {
      server.close(() => done());
      server.closeAllConnections();
    });
  }
});
