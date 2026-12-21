import type { Page, Request } from "@playwright/test";

import { expect, test } from "./studio.ts";

/** The record a render host holds, as `host.marimoRender` exposes it. */
interface RenderRecord {
  readonly bundle: string;
  readonly main: string;
  readonly files: ReadonlyArray<{ readonly path: string; readonly url: string }>;
}

const HOST = 'marimo-output[render="main.typ"]';
// A Typst build and the first render run while the gateway starts the view.
const RENDERED = { timeout: 60_000 };

const opened = async (page: Page) => {
  const host = page.locator(HOST);
  await expect(host).toHaveAttribute("data-state", "ready", RENDERED);
  return host;
};

/** The detail of the host's next `marimo-output-updated` event. */
const nextUpdate = (page: Page) =>
  page.evaluate(
    (selector) =>
      new Promise<RenderRecord>((resolve) => {
        document.querySelector(selector)?.addEventListener(
          "marimo-output-updated",
          (event) => {
            if (event instanceof CustomEvent) {
              resolve(event.detail);
            }
          },
          { once: true },
        );
      }),
    HOST,
  );

const shown = (page: Page) =>
  page.evaluate(
    (selector) =>
      // SAFETY: the selector names a render host, which has `marimoRender`.
      // oxlint-disable-next-line typescript/no-unsafe-type-assertion
      (document.querySelector(selector) as { marimoRender?: RenderRecord }).marimoRender,
    HOST,
  );

test("a Typst view shows its PDF with the notebook's value as selectable text", async ({
  studio,
}) => {
  const page = await studio.open("paper");
  const host = await opened(page);

  await expect(host.locator(".page .textLayer").first()).toContainText("Total medals: 42");
  await expect(host.locator(".page canvas").first()).toBeVisible();
  await page.close();
});

test("a run from outside the page renders again and updates the host", async ({ studio }) => {
  const page = await studio.open("paper");
  await opened(page);
  const before = await shown(page);
  const updated = nextUpdate(page);

  await studio.run("report");
  const after = await updated;

  expect(after.bundle).not.toBe(before?.bundle);
  expect(await shown(page)).toEqual(after);
  await expect(page.locator(HOST)).toHaveAttribute("data-state", "ready");
  await page.close();
});

test("the Download link fetches the rendered PDF", async ({ studio }) => {
  const page = await studio.open("paper");
  const host = await opened(page);
  const download = host.locator("[part=download]");

  const response = await page.request.get((await download.getAttribute("href")) ?? "");

  await expect(download).toHaveAttribute("download", "main.pdf");
  expect(response.status()).toBe(200);
  expect(response.headers()["content-type"]).toBe("application/pdf");
  expect((await response.body()).subarray(0, 5).toString()).toBe("%PDF-");
  await page.close();
});

test("regions mark the PDF page's parts with their labels and pages", async ({ studio }) => {
  const page = await studio.open("paper");
  const host = await opened(page);
  const regions = host.locator("[data-marimo-studio-regions] [data-marimo-studio-region]");

  await expect(regions.first()).toBeAttached();
  const labels = await regions.evaluateAll((boxes) =>
    boxes.map((box) => (box instanceof HTMLElement ? box.dataset.marimoLensLabel : undefined)),
  );
  const media = JSON.parse((await regions.first().getAttribute("data-marimo-lens-media")) ?? "");

  expect(labels).toContain("Total medals");
  expect(media).toMatchObject({ path: "main.pdf", page: 1 });
  await page.close();
});

test("a page with a render and controls holds at most two event streams", async ({ studio }) => {
  const page = await studio.context.newPage();
  const open = new Set<Request>();
  let viewStreams = 0;
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (!path.endsWith("/events")) {
      return;
    }
    open.add(request);
    if (path.endsWith("/_studio/events")) {
      viewStreams += 1;
    }
  });
  page.on("requestfinished", (request) => open.delete(request));
  page.on("requestfailed", (request) => open.delete(request));
  await page.goto(studio.url("paper"));
  await opened(page);

  // Page code adds a cell host beside the render, which follows the notebook
  // stream. The build never saw the host, so the cell settles with no result.
  await page.evaluate(() =>
    document.body.insertAdjacentHTML("beforeend", '<marimo-cell name="threshold"></marimo-cell>'),
  );
  await expect(page.locator('marimo-cell[name="threshold"]')).toHaveAttribute(
    "data-state",
    "ready",
  );

  await expect.poll(() => open.size).toBeLessThanOrEqual(2);
  expect(viewStreams).toBe(1);
  await page.close();
});
