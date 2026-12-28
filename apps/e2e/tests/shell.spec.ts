import type { Page } from "@playwright/test";

import { readFile, unlink, writeFile } from "node:fs/promises";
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
  // Pages in the same worker share the saved layout.
  await shell.getByLabel("Workspace options").click();
  await shell.getByRole("button", { name: "Reset layout" }).click();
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

const layout = (shell: Page, name: string) =>
  shell.getByRole("banner", { name: "Studio" }).getByRole("button", { name, exact: true }).click();

/** Open `path` of the shown view in the Code pane. */
const source = async (shell: Page, path: string) => {
  await layout(shell, "Code");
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

test(
  "the Studio link opens the shell with the notebook's views",
  { tag: "@marimo" },
  async ({ studio }) => {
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
  },
);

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

test("saving an edit in Code reloads the preview with the change", async ({ studio }) => {
  await editing(studio, async (file) => {
    const shell = await openShell(studio);
    await choose(shell, "shell");
    await expect(preview(shell, "shell").locator("#title")).toHaveText("Shell fixture");
    await source(shell, "index.html");
    await replaceText(shell, page("Edited in Code"));
    await expect(shell.getByRole("status", { name: "Source document status" })).toHaveText("Saved");
    expect(await readFile(file, "utf8")).toBe(page("Edited in Code"));
    await expect(preview(shell, "shell").locator("#title")).toHaveText("Edited in Code");
    await shell.close();
  });
});

test("a lost save response does not strand later edits in a background tab", async ({ studio }) => {
  await editing(studio, async (file) => {
    const shell = await openShell(studio);
    await choose(shell, "shell");
    const title = preview(shell, "shell").locator("#title");
    await expect(title).toHaveText("Shell fixture");
    const editor = await source(shell, "index.html");

    // Let the server publish the first edit while its PUT response is in transit.
    const reply = Promise.withResolvers<void>();
    await shell.route(
      "**/api/views/shell/documents/index.html",
      async (route) => {
        await route.fetch();
        await reply.promise;
        await route.abort("failed");
      },
      { times: 1 },
    );
    try {
      await replaceText(shell, page("First edit"));
      await expect(title).toHaveText("First edit");
      await replaceText(shell, page("Latest edit"));
      await expect(editor).toContainText("Latest edit");
      await shell.getByRole("tab", { name: "view.toml" }).click();
      await expect(editor).toContainText("vanilla");
    } finally {
      reply.resolve();
    }

    await expect(title).toHaveText("Latest edit");
    expect(await readFile(file, "utf8")).toBe(page("Latest edit"));
    await shell.getByRole("tab", { name: "index.html" }).click();
    await expect(editor).toContainText("Latest edit");
    await expect(shell.getByRole("status", { name: "Source document status" })).toHaveText("Saved");
    await shell.close();
  });
});

test("a slow preview leaves the working page visible and yields to the next build", async ({
  studio,
}) => {
  await editing(studio, async (file) => {
    const shell = await openShell(studio);
    await choose(shell, "shell");
    const title = preview(shell, "shell").locator("#title");
    await expect(title).toHaveText("Shell fixture");

    const release = Promise.withResolvers<void>();
    const sourceFile = join(studio.viewDirectory("shell"), "slow.js");
    await writeFile(sourceFile, "export {};");
    const script = new URL("slow.js", studio.url("shell")).href;
    const loading = shell.waitForRequest(script);
    await shell.route(
      script,
      async (route) => {
        await release.promise;
        await route.continue();
      },
      { times: 1 },
    );
    try {
      const slow = page("Slow page").replace(
        "</head>",
        '<script type="module" src="./slow.js"></script></head>',
      );
      await writeFile(file, slow);
      await loading;
      const pending = shell.frameLocator('iframe[data-preview-view="shell"][data-loading]');
      await expect(pending.locator("html[data-marimo-studio-preview]")).toBeAttached();
      await expect(title).toHaveText("Shell fixture");
      await writeFile(file, page("Current page"));
      await expect(title).toHaveText("Current page", { timeout: 10_000 });
    } finally {
      release.resolve();
      await unlink(sourceFile);
    }
    await expect(shell.locator('iframe[data-preview-view="shell"]')).toHaveCount(1);
    await expect(title).toHaveText("Current page");
    await shell.close();
  });
});

test("a shorter intermediate preview preserves the reading position for the next edit", async ({
  studio,
}) => {
  await editing(studio, async (file) => {
    const article = (title: string, paragraphs: number) =>
      page(title).replace("</h1>", "</h1>" + "<p>Paragraph</p>".repeat(paragraphs));
    await writeFile(file, article("Article", 200));
    const shell = await openShell(studio);
    await choose(shell, "shell");
    const title = preview(shell, "shell").locator("#title");
    const position = () => title.evaluate(() => window.scrollY);
    await expect(title).toHaveText("Article");
    await title.hover();
    await shell.mouse.wheel(0, 2400);
    await expect.poll(position).toBe(2400);

    await writeFile(file, article("Excerpt", 40));
    await expect(title).toHaveText("Excerpt");
    await expect.poll(position).toBeGreaterThan(0);
    expect(await position()).toBeLessThan(2400);
    await writeFile(file, article("Revised article", 200));
    await expect(title).toHaveText("Revised article");
    await expect.poll(position).toBe(2400);
    await shell.close();
  });
});

test("the open editor follows an edit on disk even if the first read is lost", async ({
  studio,
}) => {
  await editing(studio, async (file) => {
    const shell = await openShell(studio);
    await choose(shell, "shell");
    const editor = await source(shell, "index.html");
    await expect(editor).toContainText("Shell fixture");
    const url = "**/api/views/shell/documents/index.html";
    await shell.route(url, (route) => route.abort("failed"), { times: 1 });
    const read = shell.waitForRequest(url);
    await writeFile(file, page("Edited on disk"));
    expect((await read).method()).toBe("GET");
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
    await replaceText(shell, page("Edited in Code"));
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
    expect(await readFile(file, "utf8")).toBe(page("Edited in Code"));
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
    await layout(shell, "Code");
    await expect(shell.getByLabel("View build details, Build failed")).toBeVisible();
    await shell.close();
  });
});

test("an error in a script that runs while the page parses opens at its line", async ({
  studio,
}) => {
  await editing(studio, async (file) => {
    const text = page("Broken script").replace(
      "</main>",
      "</main>\n    <script>\n      missingFunction();\n    </script>",
    );
    await writeFile(file, text);
    const shell = await openShell(studio);
    await choose(shell, "shell");
    const problems = shell.getByRole("group", { name: "Problems on this page" });
    await expect(problems).toContainText("ReferenceError: missingFunction is not defined");
    const line = text.split("\n").findIndex((row) => row.includes("missingFunction")) + 1;
    await problems.getByRole("button", { name: `Open index.html:${line}:7 in Code` }).click();
    await expect(shell.locator(".cm-activeLine")).toHaveText(/missingFunction/);
    await shell.close();
  });
});

test("a missing cell stands out in the page's color scheme and stays one line over Preview", async ({
  studio,
}) => {
  await editing(studio, async (file) => {
    await writeFile(
      file,
      page("Missing").replace(
        "</main>",
        '<marimo-cell id="missing" name="nowhere"></marimo-cell></main>',
      ),
    );
    const shell = await openShell(studio);
    await choose(shell, "shell");
    const missing = preview(shell, "shell").locator("#missing");
    const background = (colorScheme: "light" | "dark") =>
      missing.evaluate((element, colorScheme) => {
        document.documentElement.style.colorScheme = colorScheme;
        return getComputedStyle(element, "::before").backgroundColor;
      }, colorScheme);
    await expect.poll(() => background("light")).toBe("rgb(255, 248, 237)");
    await expect.poll(() => background("dark")).toBe("rgb(58, 42, 18)");
    const problems = shell.getByRole("group", { name: "Problems on this page" });
    await expect(problems).not.toHaveAttribute("open");
    await shell.close();
  });
});

test("Preview shows a page in the shell's color scheme", async ({ studio }) => {
  const shell = await openShell(studio);
  await choose(shell, "shell");
  // Frames take the scheme of the element around them unless the browser emulates one.
  await shell.emulateMedia({ colorScheme: null });
  const dark = () =>
    preview(shell, "shell")
      .locator("html")
      .evaluate(() => matchMedia("(prefers-color-scheme: dark)").matches);
  for (const theme of ["dark", "light"]) {
    await shell.locator(".studio").evaluate((element, value) => {
      element.dataset.theme = value;
    }, theme);
    await expect.poll(dark).toBe(theme === "dark");
  }
  await shell.close();
});

test("the tabs of a narrow Code pane keep the open file whole beside its status", async ({
  studio,
}) => {
  const shell = await openShell(studio);
  await choose(shell, "shell");
  await shell.setViewportSize({ width: 380, height: 800 });
  await source(shell, "index.html");
  const tabs = shell.getByRole("tablist", { name: "View source files" });
  const status = shell.getByRole("status", { name: "Source document status" });
  await expect(status).toHaveText("Saved");
  const boxes = async () => {
    const [row, tab, saved] = await Promise.all([
      tabs.boundingBox(),
      tabs.getByRole("tab", { selected: true }).boundingBox(),
      status.boundingBox(),
    ]);
    if (row === null || tab === null || saved === null) {
      throw new Error("The Code header has no size");
    }
    return { row, tab, saved };
  };
  await expect
    .poll(async () => {
      const { row, tab } = await boxes();
      return tab.x >= row.x && tab.x + tab.width <= row.x + row.width;
    })
    .toBe(true);
  expect((await boxes()).saved.width).toBeLessThanOrEqual(1);
  await shell.close();
});

test("creates a view, renames it, makes it the default, and removes it", async ({ studio }) => {
  const shell = await openShell(studio);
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

test("the narrow starter picker keeps the draft while switching previews and files", async ({
  studio,
}) => {
  const shell = await openShell(studio);
  await shell.setViewportSize({ width: 390, height: 844 });
  await shell.getByRole("button", { name: "New view" }).click();
  const dialog = shell.getByRole("dialog", { name: "New view" });
  const name = dialog.getByRole("textbox", { name: "Name" });
  await name.fill("lecture");
  const picker = dialog.getByRole("combobox", { name: "Starter" });
  await picker.selectOption("marimo-studio/react:reveal");
  await expect(dialog.getByRole("img", { name: /Reveal.js slides/ })).toBeVisible();
  await dialog.getByText(/^Starter files/).click();
  await expect(dialog.getByText("src/App.tsx")).toBeInViewport();
  await picker.selectOption({ label: "HTML document" });
  await expect(dialog.getByRole("img", { name: /HTML document/ })).toBeInViewport();
  await expect(name).toHaveValue("lecture");
  await expect(dialog.getByRole("button", { name: "Create view" })).toBeEnabled();
  await shell.close();
});

test("an edit that could not be saved is saved on Retry, or once the server answers", async ({
  studio,
}) => {
  await editing(studio, async (file) => {
    const shell = await openShell(studio);
    await choose(shell, "shell");
    await source(shell, "index.html");
    const status = shell.getByRole("status", { name: "Source document status" });
    const retry = shell.getByRole("button", { name: "Retry", exact: true });
    const documents = "**/documents/**";

    await shell.route(documents, (route) =>
      route.fulfill({
        status: 403,
        contentType: "application/problem+json",
        json: {
          type: "urn:marimo:problem:forbidden",
          title: "Forbidden",
          status: 403,
          detail: "The disk is read-only",
        },
      }),
    );
    await replaceText(shell, page("Refused"));
    await expect(status).toHaveText("Not saved");
    await expect(shell.getByRole("alert")).toHaveText("The disk is read-only");
    await shell.unroute(documents);
    await retry.click();
    await expect(status).toHaveText("Saved");
    await expect(retry).toHaveCount(0);
    expect(await readFile(file, "utf8")).toBe(page("Refused"));

    await shell.route(documents, (route) => route.abort());
    await replaceText(shell, page("Lost"));
    await expect(status).toHaveText("Not saved");
    await expect(shell.getByRole("alert")).toHaveCount(0);
    await shell.unroute(documents);
    await expect(status).toHaveText("Saved");
    expect(await readFile(file, "utf8")).toBe(page("Lost"));
    await shell.close();
  });
});

test("a file that could not be read opens on Retry, or once the server answers", async ({
  studio,
}) => {
  const shell = await openShell(studio);
  await choose(shell, "shell");
  await source(shell, "index.html");
  const status = shell.getByRole("status", { name: "Source document status" });
  const documents = "**/documents/**";
  await shell.route(documents, (route) => route.abort());
  await shell.getByRole("tab", { name: "view.toml" }).click();
  await expect(status).toHaveText("Not opened");
  await expect(shell.getByRole("button", { name: "Retry", exact: true })).toBeVisible();
  await expect(shell.getByText("Studio could not reach its server.")).toHaveCount(0);
  await shell.unroute(documents);
  await expect(status).toHaveText("Saved");
  await expect(shell.locator(".cm-content")).toContainText("provider");
  await shell.close();
});

test("a wide window toggles Code beside Preview", async ({ studio }) => {
  const shell = await openShell(studio);
  await shell.setViewportSize({ width: 1280, height: 800 });
  await layout(shell, "Code");
  await expect(shell.getByRole("region", { name: "Notebook" })).toBeVisible();
  await layout(shell, "Notebook");
  await expect(shell.getByRole("region", { name: "Code" })).toBeVisible();
  await expect(shell.getByRole("region", { name: "Preview" })).toBeVisible();
  await expect(shell.getByRole("separator", { name: "Resize columns" })).toBeVisible();
  await expect(shell.getByRole("region", { name: "Notebook" })).toBeHidden();
  await shell.close();
});

test("a narrow window can show any pane and keeps the wide layout", async ({ studio }) => {
  const shell = await openShell(studio);
  await shell.setViewportSize({ width: 390, height: 844 });
  for (const name of ["Code", "Notebook", "Preview", "Code"]) {
    await layout(shell, name);
    await expect(shell.getByRole("region", { name, exact: true })).toBeVisible();
    await expect(shell.getByRole("region", { name: /^(Notebook|Code|Preview)$/ })).toHaveCount(1);
  }
  await shell.setViewportSize({ width: 1280, height: 800 });
  await expect(shell.getByRole("region", { name: "Notebook" })).toBeVisible();
  await expect(shell.getByRole("region", { name: "Preview" })).toBeVisible();
  await shell.close();
});

test("a narrow window shows the pane chosen while Results covers the others", async ({
  studio,
}) => {
  const shell = await openShell(studio);
  await shell.setViewportSize({ width: 420, height: 800 });
  const button = (name: string) =>
    shell.getByRole("banner", { name: "Studio" }).getByRole("button", { name, exact: true });
  const results = shell.getByRole("complementary", { name: "Results" });
  await layout(shell, "Code");
  await layout(shell, "Preview");
  await button("Results").click();
  await expect(results).toBeVisible();
  await expect(button("Preview")).toHaveAttribute("aria-pressed", "false");

  await layout(shell, "Preview");
  await expect(shell.getByRole("region", { name: "Preview" })).toBeVisible();
  await expect(shell.getByRole("region", { name: /^(Notebook|Code|Preview)$/ })).toHaveCount(1);
  await expect(results).toHaveCount(0);
  await shell.close();
});

test("the custom arrangement survives a visit to another split and a reload", async ({
  studio,
}) => {
  const shell = await openShell(studio);
  await layout(shell, "Code");
  await layout(shell, "Notebook");
  await shell.getByLabel("Workspace options").click();
  await layout(shell, "Arrange panes");
  await layout(shell, "Swap sides");
  await layout(shell, "Stack vertically");
  await layout(shell, "Done arranging");
  await layout(shell, "Notebook");
  await expect(shell.getByRole("region", { name: /^(Notebook|Code|Preview)$/ })).toHaveCount(3);
  await shell.reload();
  await layout(shell, "Notebook");
  await expect(shell.getByRole("separator", { name: "Resize rows" })).toBeVisible();
  const output = await shell.getByRole("region", { name: "Preview" }).boundingBox();
  const editor = await shell.getByRole("region", { name: "Code" }).boundingBox();
  expect(output && editor && output.y + output.height <= editor.y).toBe(true);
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

test("a used Studio link tells another browser how to open Studio", async ({ studio, browser }) => {
  const other = await browser.newContext();
  const page = await other.newPage();
  await page.goto(studio.link);
  const status = page.locator("#status");
  await expect(status).toContainText("This link was already used.");
  await expect(status).toContainText(`go to ${studio.shellOrigin}/ in that browser`);
  await expect(status).toContainText("run it again to print a new link");
  await other.close();
  const shell = await studio.shell();
  await expect(shell.locator('html[data-marimo-studio-state="ready"]')).toBeAttached();
  await shell.close();
});

test("the screens before the workspace fill the shell, and Reload Studio answers a click", async ({
  studio,
}) => {
  const shell = await studio.context.newPage();
  const requests = `${studio.shellOrigin}/api/**`;
  let answer = () => {};
  const held = new Promise<void>((resolve) => {
    answer = resolve;
  });
  await shell.route(requests, async (route) => {
    await held;
    // The shell keeps trying after any answer other than a problem.
    await route.fulfill({
      status: 403,
      contentType: "application/problem+json",
      body: JSON.stringify({
        type: "urn:marimo:problem:forbidden",
        title: "Forbidden",
        status: 403,
      }),
    });
  });
  await shell.goto(`${studio.shellOrigin}/`);
  const height = shell.viewportSize()?.height;
  const opening = shell.getByRole("status").filter({ hasText: "Opening Studio" });
  await expect(opening).toBeVisible();
  expect(await opening.boundingBox()).toMatchObject({ y: 0, height });

  answer();
  const failed = shell.getByRole("alert").filter({ hasText: "Studio could not open" });
  await expect(failed).toBeVisible();
  expect(await failed.boundingBox()).toMatchObject({ y: 0, height });

  await shell.unroute(requests);
  await failed.getByRole("button", { name: "Reload Studio" }).click();
  await expect(shell.locator('html[data-marimo-studio-state="ready"]')).toBeAttached();
  await shell.close();
});

/**
 * A page whose content above its text grows once the page has loaded, as
 * native outputs do when they render after the page is ready.
 */
const late = (title: string) =>
  page(title).replace(
    '<main id="app-shell">',
    `<main id="app-shell">
      <div id="late"></div>
      <script>
        setTimeout(() => { document.getElementById("late").style.height = "600px"; }, 400);
      </script>
      ${"<p>Paragraph</p>".repeat(200)}`,
  );

/**
 * A short page whose content above its text empties and grows again before
 * the browser reports the scroll, as a chart does when it replaces its
 * placeholder.
 */
const redrawn = (title: string) =>
  page(title).replace(
    '<main id="app-shell">',
    `<main id="app-shell">
      <div id="late"></div>
      <script>
        const late = document.getElementById("late");
        const measure = (height) => {
          late.style.height = height + "px";
          return document.documentElement.scrollHeight;
        };
        setTimeout(() => measure(300), 400);
        setTimeout(() => { measure(0); measure(600); }, 800);
      </script>
      ${"<p>Paragraph</p>".repeat(40)}`,
  );

/** Where `position` comes to rest. */
const settled = async (position: () => Promise<number>) => {
  let last = Number.NaN;
  await expect
    .poll(async () => {
      const now = await position();
      const resting = now === last;
      last = now;
      return resting;
    })
    .toBe(true);
  return last;
};

/**
 * Scroll down, then part of the way back up, with the wheel in 300 pixel
 * notches, and return where the page rests.
 */
const scrollDownThenUp = async (target: Page, position: () => Promise<number>) => {
  for (let notch = 0; notch < 6; notch += 1) {
    await target.mouse.wheel(0, 300);
  }
  const bottom = await settled(position);
  for (let notch = 0; notch < 3; notch += 1) {
    await target.mouse.wheel(0, -300);
  }
  const rest = await settled(position);
  expect(rest).toBeGreaterThan(0);
  expect(rest).toBeLessThan(bottom);
  return rest;
};

/** Scroll to the end of the page with the wheel, and return where the page rests. */
const scrollToEnd = async (target: Page, position: () => Promise<number>) => {
  for (let notch = 0; notch < 10; notch += 1) {
    await target.mouse.wheel(0, 300);
  }
  return settled(position);
};

test("a view page reloads at the place a person scrolled up to", async ({ studio }) => {
  await editing(studio, async (file) => {
    await writeFile(file, late("Article"));
    const view = await studio.open("shell");
    const title = view.locator("#title");
    await expect(title).toHaveText("Article");
    await expect.poll(() => view.locator("#late").evaluate((late) => late.clientHeight)).toBe(600);
    const position = () => view.evaluate(() => Math.round(window.scrollY));
    await title.hover();
    const rest = await scrollDownThenUp(view, position);

    await writeFile(file, late("Revised article"));
    await expect(title).toHaveText("Revised article");
    await expect.poll(() => view.locator("#late").evaluate((late) => late.clientHeight)).toBe(600);
    expect(await settled(position)).toBe(rest);
    await view.close();
  });
});

test("a preview rebuilds at the place a person scrolled up to", async ({ studio }) => {
  await editing(studio, async (file) => {
    await writeFile(file, late("Article"));
    const shell = await openShell(studio);
    await choose(shell, "shell");
    const frame = preview(shell, "shell");
    const title = frame.locator("#title");
    await expect(title).toHaveText("Article");
    await expect.poll(() => frame.locator("#late").evaluate((late) => late.clientHeight)).toBe(600);
    const position = () => title.evaluate(() => Math.round(window.scrollY));
    await title.hover();
    const rest = await scrollDownThenUp(shell, position);

    await writeFile(file, late("Revised article"));
    await expect(title).toHaveText("Revised article");
    await expect.poll(() => frame.locator("#late").evaluate((late) => late.clientHeight)).toBe(600);
    expect(await settled(position)).toBe(rest);
    await shell.close();
  });
});

test("a preview rebuilds at its end while content above empties and grows", async ({ studio }) => {
  await editing(studio, async (file) => {
    await writeFile(file, redrawn("Article"));
    const shell = await openShell(studio);
    await choose(shell, "shell");
    const frame = preview(shell, "shell");
    const title = frame.locator("#title");
    await expect(title).toHaveText("Article");
    await expect.poll(() => frame.locator("#late").evaluate((late) => late.clientHeight)).toBe(600);
    const position = () => title.evaluate(() => Math.round(window.scrollY));
    await title.hover();
    const end = await scrollToEnd(shell, position);

    await writeFile(file, redrawn("Revised article"));
    await expect(title).toHaveText("Revised article");
    await expect.poll(() => frame.locator("#late").evaluate((late) => late.clientHeight)).toBe(600);
    expect(await settled(position)).toBe(end);
    await shell.close();
  });
});
