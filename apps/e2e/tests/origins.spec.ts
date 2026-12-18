import { expect, test } from "./studio.ts";

test("a view's page reaches no other view's API", async ({ studio }) => {
  const page = await studio.open("plain");
  await expect(page.locator('html[data-marimo-studio-state="ready"]')).toBeAttached();

  const reached = await page.evaluate(async (runner) => {
    const status = (request: Promise<Response>) =>
      request.then(
        (response) => response.status,
        () => "refused",
      );
    return {
      // The runner view's API on the runner view's own origin.
      across: await status(
        fetch(`${runner}/runner/api/marimo/v1/events`, { credentials: "include" }),
      ),
      // The runner view's path on this page's own origin.
      beside: await status(fetch("/runner/api/marimo/v1/events")),
    };
  }, studio.origin("runner"));

  expect(studio.origin("plain")).not.toBe(studio.origin("runner"));
  expect(reached).toEqual({ across: "refused", beside: 404 });
  await page.close();
});
