import { expect, test, untilReady } from "./studio.ts";

const summary = 'marimo-cell[name="summary"]';
const stream = /\/api\/marimo\/v1\/notebooks\/[^/]+\/events$/;

test("the page resumes a dropped notebook stream from its cursor and receives the next rerun", async ({
  studio,
}) => {
  const page = await studio.context.newPage();
  const cookie = (await studio.context.cookies(studio.origin("runner")))
    .map(({ name, value }) => `${name}=${value}`)
    .join("; ");
  // The page's first stream delivers the snapshot and its `ready`, then the
  // connection ends. Every later stream reaches the gateway.
  const opened: Array<string | null> = [];
  await page.route(stream, async (route) => {
    const cursor = route.request().headers()["last-event-id"] ?? null;
    opened.push(cursor);
    if (opened.length > 1) {
      return route.continue();
    }
    const frames = await untilReady(route.request().url(), { cookie });
    return route.fulfill({
      status: 200,
      headers: { "content-type": "text/event-stream" },
      body: `${frames.map((frame) => frame.text).join("\n\n")}\n\n`,
    });
  });
  await page.goto(studio.url("runner"));
  await expect(page.locator(summary)).toHaveAttribute("data-state", "ready");
  await expect.poll(() => opened.length).toBe(2);
  const before = await page.locator(`${summary} #summary`).textContent();

  await studio.run("summary");

  await expect(page.locator(`${summary} #summary`)).not.toHaveText(before ?? "");
  expect(opened[0]).toBeNull();
  expect(opened[1]).toEqual(expect.any(String));
  await expect(page.locator('html[data-marimo-studio-state="ready"]')).toBeAttached();
  await page.close();
});
