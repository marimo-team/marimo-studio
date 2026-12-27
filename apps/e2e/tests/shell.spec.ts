import type { Page } from "@playwright/test";

import { readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";

import type { Studio } from "./studio.ts";

import { expect, test } from "./studio.ts";

/** The text of the `shell` fixture view's page. */
const page = (title: string) => `<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>Shell</title>
  </head>
  <body>
    <main id="app-shell">
      <h1 id="title">${title}</h1>
      <marimo-cell name="plain"></marimo-cell>
    </main>
  </body>
</html>
`;

/** A page the vanilla provider refuses to build: it has no `#app-shell`. */
const broken = `<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>Shell</title>
  </head>
  <body>
    <h1 id="title">Broken</h1>
    <marimo-cell name="plain"></marimo-cell>
  </body>
</html>
`;

/**
 * Run `body` with the `shell` view's page as the test leaves it, then write
 * the fixture's page back, so the worker's later tests start from it.
 */
const editing = async (studio: Studio, body: (file: string) => Promise<void>) => {
  const file = join(studio.viewDirectory("shell"), "index.html");
  const original = await readFile(file, "utf8");
  try {
    await body(file);
  } finally {
    await writeFile(file, original);
  }
};

/** Open the shell and wait for the workspace snapshot. */
const openShell = async (studio: Studio) => {
  const shell = await studio.shell();
  await expect(shell.locator('html[data-marimo-studio-state="ready"]')).toBeAttached();
  return shell;
};

const choose = async (shell: Page, view: string) => {
  await shell.getByLabel(/^Switch view: /).click();
  await shell
    .getByRole("group", { name: "Views" })
    .getByRole("button", { name: view, exact: true })
    .click();
  await expect(shell.getByLabel(`Switch view: ${view}`)).toBeVisible();
};

/** The preview frame on screen for `view`. */
const preview = (shell: Page, view: string) =>
  shell.frameLocator(`iframe[data-preview-view="${view}"]:not([data-loading])`);

const layout = async (shell: Page, mode: "Focus Source" | "Focus View") => {
  await shell.getByLabel("Workspace options").click();
  await shell.getByRole("button", { name: mode }).click();
};

/** Open `path` of the shown view in the Source pane. */
const source = async (shell: Page, path: string) => {
  await layout(shell, "Focus Source");
  await shell.getByRole("tab", { name: path }).click();
  await expect(shell.getByRole("status", { name: "Source document status" })).toHaveText(
    /Saved|Updated from disk/,
  );
  return shell.locator(".cm-content");
};

/** Replace the open document's text as the author would, by selecting it all and typing. */
const replaceText = async (shell: Page, text: string) => {
  await shell.locator(".cm-content").click();
  await shell.keyboard.press("ControlOrMeta+a");
  await shell.keyboard.insertText(text);
};

test("the Studio link opens the shell with the notebook's views", async ({ studio }) => {
  const shell = await openShell(studio);
  await expect(shell.getByLabel("Switch view: runner")).toBeVisible();
  await shell.getByLabel("Switch view: runner").click();
  const views = shell.getByRole("group", { name: "Views" });
  await expect(views.getByRole("button", { name: "runner, default" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  for (const name of ["controls", "plain", "shell", "values"]) {
    await expect(views.getByRole("button", { name, exact: true })).toBeVisible();
  }
  await expect(preview(shell, "runner").locator('marimo-cell[name="summary"]')).toBeAttached();
  await shell.close();
});

test("switching views shows the chosen view in the preview", async ({ studio }) => {
  const shell = await openShell(studio);
  await choose(shell, "shell");
  await expect(preview(shell, "shell").locator("#title")).toHaveText("Shell fixture");
  await choose(shell, "plain");
  await expect(preview(shell, "plain").locator('marimo-cell[name="plain"]')).toContainText(
    "plain text",
  );
  await expect(shell.locator('iframe[data-preview-view="shell"]')).toHaveCount(0);
  await shell.close();
});

test("a link in the preview to another view switches the shell to that view", async ({
  studio,
}) => {
  await editing(studio, async (file) => {
    await writeFile(
      file,
      page("Linked").replace("</main>", '<a id="plain-link" href="../plain/">Plain</a></main>'),
    );
    const shell = await openShell(studio);
    await choose(shell, "shell");
    await expect(preview(shell, "shell").locator("#title")).toHaveText("Linked");
    await preview(shell, "shell").locator("#plain-link").click();
    await expect(shell.getByLabel("Switch view: plain")).toBeVisible();
    await expect(preview(shell, "plain").locator('marimo-cell[name="plain"]')).toContainText(
      "plain text",
    );
    await expect.poll(() => new URL(shell.url()).searchParams.get("view")).toBe("plain");
    await shell.close();
  });
});

test("saving an edit in Source reloads the preview with the change", async ({ studio }) => {
  await editing(studio, async (file) => {
    const shell = await openShell(studio);
    await choose(shell, "shell");
    await expect(preview(shell, "shell").locator("#title")).toHaveText("Shell fixture");
    await source(shell, "index.html");
    await replaceText(shell, page("Edited in Source"));
    await expect(shell.getByRole("status", { name: "Source document status" })).toHaveText("Saved");
    expect(await readFile(file, "utf8")).toBe(page("Edited in Source"));
    await expect(preview(shell, "shell").locator("#title")).toHaveText("Edited in Source");
    await shell.close();
  });
});

test("the open editor follows an edit on disk", async ({ studio }) => {
  await editing(studio, async (file) => {
    const shell = await openShell(studio);
    await choose(shell, "shell");
    const editor = await source(shell, "index.html");
    await expect(editor).toContainText("Shell fixture");
    await writeFile(file, page("Edited on disk"));
    await expect(editor).toContainText("Edited on disk");
    await expect(shell.getByRole("status", { name: "Source document status" })).toHaveText(
      "Updated from disk",
    );
    await expect(preview(shell, "shell").locator("#title")).toHaveText("Edited on disk");
    await shell.close();
  });
});

test("a save that meets a change on disk is a conflict the author resolves", async ({ studio }) => {
  await editing(studio, async (file) => {
    const shell = await openShell(studio);
    await choose(shell, "shell");
    await source(shell, "index.html");
    // Hold the write until the file has changed on disk under it.
    let release = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    let writes = 0;
    await shell.route("**/api/views/shell/documents/index.html", async (route) => {
      if (route.request().method() === "PUT" && writes++ === 0) {
        await held;
      }
      await route.continue();
    });
    await replaceText(shell, page("Edited in Source"));
    await expect(shell.getByRole("status", { name: "Source document status" })).toHaveText(
      "Saving…",
    );
    await writeFile(file, page("Edited on disk"));
    release();
    const conflict = shell
      .getByRole("alert")
      .filter({ hasText: "changed on disk while you were editing" });
    await expect(conflict).toBeVisible();
    await conflict.getByRole("button", { name: "Compare" }).click();
    await expect(shell.locator("#studio-source-comparison")).toContainText("Edited on disk");
    await conflict.getByRole("button", { name: "Overwrite saved version with my edits" }).click();
    await expect(shell.getByRole("status", { name: "Source document status" })).toHaveText("Saved");
    expect(await readFile(file, "utf8")).toBe(page("Edited in Source"));
    await shell.close();
  });
});

test("a failed build shows its diagnostics while the last preview stays", async ({ studio }) => {
  await editing(studio, async (file) => {
    const shell = await openShell(studio);
    await choose(shell, "shell");
    await expect(preview(shell, "shell").locator("#title")).toHaveText("Shell fixture");
    await writeFile(file, broken);
    const failure = shell.getByRole("alert").filter({ hasText: "The latest build failed" });
    await expect(failure).toBeVisible();
    await expect(failure).toContainText(`expected one element with id="app-shell"`);
    await expect(preview(shell, "shell").locator("#title")).toHaveText("Shell fixture");
    await layout(shell, "Focus Source");
    await expect(shell.getByLabel("View build details, Build failed")).toBeVisible();
    await shell.close();
  });
});

test("creates a view, renames it, makes it the default, and removes it", async ({ studio }) => {
  const shell = await openShell(studio);
  await shell.getByLabel(/^Switch view: /).click();
  await shell.getByRole("button", { name: "New view" }).click();
  const dialog = shell.getByRole("dialog", { name: "New view" });
  await expect(dialog.getByRole("button", { name: "Create view" })).toBeEnabled();
  await dialog.getByRole("textbox", { name: "Name" }).fill("draft");
  await dialog.getByRole("button", { name: "Create view" }).click();
  await expect(shell.getByLabel("Switch view: draft")).toBeVisible();
  await expect(shell.locator('iframe[data-preview-view="draft"]')).toBeAttached({
    timeout: 60_000,
  });

  await shell.getByLabel("Switch view: draft").click();
  await shell.getByRole("button", { name: "Rename draft view" }).click();
  await shell.getByRole("textbox", { name: "New name" }).fill("draft-two");
  await shell.getByRole("button", { name: "Rename", exact: true }).click();
  await expect(shell.getByLabel("Switch view: draft-two")).toBeVisible();

  await shell.getByLabel("Switch view: draft-two").click();
  await shell.getByRole("button", { name: "Make draft-two the default view" }).click();
  const views = shell.getByRole("group", { name: "Views" });
  await expect(views.getByRole("button", { name: "draft-two, default" })).toBeVisible();
  await shell.getByRole("button", { name: "Make runner the default view" }).click();
  await expect(views.getByRole("button", { name: "runner, default" })).toBeVisible();

  await shell.getByRole("button", { name: "Remove draft-two view" }).click();
  await shell.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(shell.getByLabel("Switch view: runner")).toBeVisible();
  await shell.getByLabel("Switch view: runner").click();
  await expect(views.getByRole("button", { name: /^draft-two/ })).toHaveCount(0);
  await shell.close();
});

test("a wide window shows Source beside Preview", async ({ studio }) => {
  const shell = await openShell(studio);
  await shell.setViewportSize({ width: 1280, height: 800 });
  await layout(shell, "Focus Source");
  await expect(shell.getByRole("region", { name: "Source" })).toBeVisible();
  await expect(shell.getByRole("region", { name: "Preview" })).toBeVisible();
  await expect(shell.getByRole("separator", { name: "Resize columns" })).toBeVisible();
  await expect(shell.getByLabel("Visible surface")).toHaveCount(0);
  await shell.close();
});

test("a narrow window shows one surface at a time", async ({ studio }) => {
  const shell = await openShell(studio);
  await shell.setViewportSize({ width: 390, height: 844 });
  await layout(shell, "Focus Source");
  const surface = shell.getByLabel("Visible surface");
  await expect(surface).toBeVisible();
  await surface.selectOption("source");
  await expect(shell.getByRole("region", { name: "Source" })).toBeVisible();
  await expect(shell.getByRole("region", { name: "Preview" })).toBeHidden();
  await surface.selectOption("preview");
  await expect(shell.getByRole("region", { name: "Preview" })).toBeVisible();
  await expect(shell.getByRole("region", { name: "Source" })).toBeHidden();
  await layout(shell, "Focus View");
  await shell.close();
});

test("a view page opened on its own reloads when its view publishes", async ({ studio }) => {
  await editing(studio, async (file) => {
    const view = await studio.open("shell");
    await expect(view.locator("#title")).toHaveText("Shell fixture");
    const loaded = await view.evaluate(() => document.documentElement.dataset.marimoStudioRevision);
    await writeFile(file, page("Published again"));
    await expect(view.locator("#title")).toHaveText("Published again");
    expect(
      await view.evaluate(() => document.documentElement.dataset.marimoStudioRevision),
    ).not.toBe(loaded);
    await view.close();
  });
});
