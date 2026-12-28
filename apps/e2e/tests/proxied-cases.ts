import type { FrameLocator, Page } from "@playwright/test";

import { readFile } from "node:fs/promises";

import { expect, test } from "./proxied.ts";

/**
 * The author's path through Studio in marimo's editor behind the proxy:
 * the dock, a new view, an edit that Preview shows, a control moved in
 * Preview that reruns the notebook's cells, and a save from marimo's editor,
 * which keeps the settings Studio wrote into the notebook.
 */

// The panel opens wide enough for the shell to show Code and Preview side by side.
const DOCK = JSON.stringify({ open: true, width: 1100 });
const SHELL = 'marimo-studio-dock iframe[title="Marimo Studio"]';

const editorPage = async (page: Page, url: string) => {
  await page.setViewportSize({ width: 1800, height: 1000 });
  await page.addInitScript((settings) => {
    try {
      localStorage.setItem("marimo-studio:dock", settings);
    } catch {
      // A frame whose origin refuses storage opens the dock closed.
    }
  }, DOCK);
  await page.goto(url);
};

/**
 * Follow the editor's stream from before the page opens, and return the wait
 * for its kernel to start.
 *
 * marimo 0.26.1 shows the notebook and enables its run button before the
 * kernel starts. A click in between runs nothing: the editor says "The
 * notebook has no runtime" and forgets it, with or without Studio.
 */
const kernelStart = (page: Page) => {
  let started = false;
  page.on("websocket", (socket) => {
    socket.on("framereceived", ({ payload }) => {
      started ||= payload.includes('"kernel-ready"');
    });
  });
  return () =>
    expect.poll(() => started, { message: "marimo's kernel starts", timeout: 60_000 }).toBe(true);
};

const viewPreview = (shell: FrameLocator, view: string) =>
  shell.frameLocator(`iframe[data-preview-view="${view}"]:not([data-loading])`);

const replaceSource = async (shell: FrameLocator, page: Page, text: string) => {
  const editor = shell.locator(".cm-content");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.insertText(text);
  await expect(shell.getByRole("status", { name: "Source document status" })).toHaveText("Saved");
};

const authorAView = async (
  page: Page,
  editor: FrameLocator | Page,
  kernelStarted: () => Promise<void>,
) => {
  const shell = editor.frameLocator(SHELL);
  await expect(shell.getByRole("button", { name: "New view" })).toBeVisible({ timeout: 60_000 });
  // The author runs the notebook in marimo, and Studio shows its results.
  await kernelStarted();
  const runAll = editor.getByTestId("run-button").last();
  await expect(runAll).not.toHaveClass(/inactive-button/);
  await runAll.click();
  await shell.getByRole("button", { name: "New view" }).click();
  const dialog = shell.getByRole("dialog", { name: "New view" });
  await expect(dialog.getByRole("button", { name: "Create view" })).toBeEnabled({
    timeout: 60_000,
  });
  await dialog.getByRole("textbox", { name: "Name" }).fill("report");
  await dialog.getByRole("button", { name: "Create view" }).click();

  const preview = viewPreview(shell, "report");
  await expect(preview.locator('marimo-cell[name="area_out"]')).toContainText("Area 9", {
    timeout: 60_000,
  });

  await shell.getByRole("tab", { name: "index.html" }).click();
  await replaceSource(
    shell,
    page,
    '<!doctype html><html><head><meta charset="utf-8"></head><body>' +
      '<div id="app-shell"><h1>Proxied report</h1>' +
      '<marimo-cell name="size_control"></marimo-cell>' +
      '<marimo-cell name="area_out"></marimo-cell></div></body></html>',
  );
  const edited = viewPreview(shell, "report");
  await expect(edited.getByRole("heading", { name: "Proxied report" })).toBeVisible({
    timeout: 60_000,
  });

  const slider = edited.locator('marimo-cell[name="size_control"]').getByRole("slider");
  await expect(slider).toHaveAttribute("aria-valuenow", "3");
  await slider.focus();
  await page.keyboard.press("ArrowRight");
  await expect(edited.locator('marimo-cell[name="area_out"]')).toContainText("Area 16");

  // marimo's editor learns the control's value when it loads again.
  const own = editor.locator("marimo-slider").getByRole("slider");
  await expect(own).toHaveAttribute("aria-valuenow", "3");
  await shell.getByRole("button", { name: "Reload editor" }).click();
  // marimo sends a loading editor its outputs before the values it holds, and a
  // slider it draws in between keeps the rendered value until the next load.
  await expect(async () => {
    try {
      await expect(own).toHaveAttribute("aria-valuenow", "4", { timeout: 10_000 });
    } catch (cause) {
      await own.evaluate(() => location.reload());
      throw cause;
    }
  }).toPass({ timeout: 60_000 });
  return shell;
};

/** Move between a cell and Code with the dock's shortcuts, each keeping its selection. */
const switchEditors = async (page: Page, editor: FrameLocator | Page, shell: FrameLocator) => {
  const toggle = () => page.keyboard.press("Control+Quote");
  const switchFocus = () => page.keyboard.press("Control+Comma");
  const icon = editor
    .locator("marimo-studio-dock")
    .getByRole("button", { name: "Studio", exact: true });
  const cell = editor.locator(".cm-content").filter({ hasText: "Area" }).first();
  const code = shell.locator(".cm-content");
  const selection = (target: typeof cell) =>
    target.evaluate((element) => element.ownerDocument.getSelection()?.toString());
  await cell.click();
  await page.keyboard.press("ControlOrMeta+a");
  const python = await selection(cell);
  expect(python).toContain("Area");
  await toggle();
  await expect(icon).toHaveAttribute("aria-expanded", "false");
  await expect(cell).toBeFocused();
  await toggle();
  await expect(code).toBeVisible();
  await expect(cell).toBeFocused();
  await code.click();
  await page.keyboard.press("ControlOrMeta+a");
  const html = await selection(code);
  expect(html).toContain("Proxied report");
  await switchFocus();
  await expect(cell).toBeFocused();
  expect(await selection(cell)).toBe(python);
  await switchFocus();
  await expect(code).toBeFocused();
  expect(await selection(code)).toBe(html);
  await toggle();
  await expect(icon).toHaveAttribute("aria-expanded", "false");
  await expect(cell).toBeFocused();
  await switchFocus();
  await expect(code).toBeFocused();
  // A click into the page takes the keys there, and the page passes these on.
  const heading = viewPreview(shell, "report").getByRole("heading", { name: "Proxied report" });
  await heading.click();
  await switchFocus();
  await expect(cell).toBeFocused();
  await switchFocus();
  await expect(shell.locator('iframe[data-preview-view="report"]')).toBeFocused();
  await toggle();
  await expect(icon).toHaveAttribute("aria-expanded", "false");
  await expect(cell).toBeFocused();
  await toggle();
  await code.click();
};

const openStudioTab = async (page: Page, shell: FrameLocator) => {
  await shell.getByLabel("Workspace options").click();
  const opened = page.waitForEvent("popup");
  await shell.getByRole("link", { name: "Open Studio in new tab" }).click();
  const tab = await opened;
  await expect(tab.getByLabel("Switch view: report")).toBeVisible();
  expect(new URL(tab.url()).searchParams.get("view")).toBe("report");
  await tab.close();
};

/** Edit a cell in marimo's editor and save, as an author does beside Studio. */
const saveInEditor = async (page: Page, editor: FrameLocator | Page, notebook: string) => {
  await editor.frameLocator(SHELL).getByRole("button", { name: "Close Studio" }).click();
  await editor.locator(".cm-content").filter({ hasText: "Area" }).first().click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.insertText("  # edited in marimo");
  await page.keyboard.press("ControlOrMeta+s");
  await expect
    .poll(() => readFile(notebook, "utf8"), { timeout: 30_000 })
    .toContain("# edited in marimo");
  await editor
    .locator("marimo-studio-dock")
    .getByRole("button", { name: "Studio", exact: true })
    .click();
};

/**
 * Register the author's path for the proxy mode the spec file chose. With
 * `framed`, the browser opens a page on another origin that frames the
 * editor.
 */
export const proxiedCases = (framed: boolean) => {
  test(
    "an author builds a view in marimo's editor reached through a proxy",
    { tag: "@marimo" },
    async ({ page, proxied }) => {
      const kernelStarted = kernelStart(page);
      await editorPage(page, framed ? proxied.framing : proxied.editor);
      const editor = framed ? page.frameLocator('iframe[title="Notebook editor"]') : page;
      const shell = await authorAView(page, editor, kernelStarted);

      await switchEditors(page, editor, shell);
      await openStudioTab(page, shell);
      await saveInEditor(page, editor, proxied.notebook);
      const saved = await readFile(proxied.notebook, "utf8");
      expect(saved).toContain("[tool.marimo-studio]");
      expect(saved).toContain('default = "report"');
      await expect(shell.getByLabel("Switch view: report")).toBeVisible();
    },
  );

  test("the panel can be closed when its shell cannot load again", async ({ page, proxied }) => {
    await editorPage(page, framed ? proxied.framing : proxied.editor);
    const editor = framed ? page.frameLocator('iframe[title="Notebook editor"]') : page;
    const dock = editor.locator("marimo-studio-dock");
    const shell = editor.frameLocator(SHELL);
    const close = shell.getByRole("button", { name: "Close Studio" });
    await expect(close).toBeVisible({ timeout: 60_000 });
    const own = dock.getByRole("button", { name: "Close Studio" });
    await expect(own).toBeHidden();
    const icon = dock.getByRole("button", { name: "Studio", exact: true });
    const [shown, beside] = [await close.boundingBox(), await icon.boundingBox()];
    expect({ y: beside?.y, height: beside?.height }).toEqual({
      y: shown?.y,
      height: shown?.height,
    });

    await page.route("**/_studio/s/*/", (route) => route.abort());
    await shell.locator("body").evaluate(() => location.reload());

    await expect(own).toBeVisible();
    expect(await own.boundingBox()).toEqual(shown);
    await own.click();
    await expect(icon).toHaveAttribute("aria-expanded", "false");
  });
};
