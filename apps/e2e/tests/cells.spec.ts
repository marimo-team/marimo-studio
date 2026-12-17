import { expect, test } from "./studio.ts";

const host = (name: string) => `marimo-cell[name="${name}"]`;
const pageReady = 'html[data-marimo-studio-state="ready"]';

test("a cell's output appears and its host reaches ready", async ({ studio }) => {
  const page = await studio.open("runner");

  await expect(page.locator(pageReady)).toBeAttached();
  await expect(page.locator(host("summary"))).toHaveAttribute("data-state", "ready");
  await expect(page.locator(`${host("summary")} #summary`)).toHaveText(/^Run \d+$/);
  await page.close();
});

test("a rerun started outside the page updates it without a reload", async ({ studio }) => {
  const page = await studio.open("runner");
  const summary = page.locator(`${host("summary")} #summary`);
  await expect(summary).toHaveText(/^Run \d+$/);
  const before = await summary.textContent();
  await page.evaluate((selector) => {
    const element = document.querySelector(selector);
    element?.addEventListener(
      "marimo-cell-updated",
      () => element.setAttribute("data-updated", ""),
      {
        once: true,
      },
    );
  }, host("summary"));

  await studio.run("summary");

  await expect(page.locator(host("summary"))).toHaveAttribute("data-updated");
  await expect(summary).not.toHaveText(before ?? "");
  await page.close();
});

test("a cell that raises shows its error", async ({ studio }) => {
  const page = await studio.open("runner");
  const broken = page.locator(host("broken"));

  await expect(broken).toHaveAttribute("data-state", "error");
  await expect(broken.locator("[data-marimo-cell-error]")).toContainText(
    "ZeroDivisionError: division by zero",
  );
  await page.close();
});

test("a cell can appear twice on the same page", async ({ studio }) => {
  const page = await studio.open("runner");
  await expect(page.locator(host("summary"))).toHaveAttribute("data-state", "ready");

  await page.evaluate(() => {
    const second = document.createElement("marimo-cell");
    second.setAttribute("name", "summary");
    second.id = "second";
    document.body.append(second);
  });

  const second = page.locator("#second");
  await expect(second).toHaveAttribute("data-state", "ready");
  const outputs = page.locator(`${host("summary")} #summary`);
  const before = await outputs.first().innerText();
  await expect(outputs).toHaveText([before, before]);
  await studio.run("summary");
  await expect(outputs.first()).not.toHaveText(before);
  const after = await outputs.first().innerText();
  await expect(outputs).toHaveText([after, after]);
  await page.close();
});

test("a host removed and inserted again shows its output again", async ({ studio }) => {
  const page = await studio.open("runner");
  await expect(page.locator(`${host("summary")} #summary`)).toHaveText(/^Run \d+$/);

  await page.evaluate((selector) => {
    const element = document.querySelector(selector);
    if (element === null) {
      return;
    }
    element.remove();
    document.body.append(element);
  }, host("summary"));

  await expect(page.locator(host("summary"))).toHaveAttribute("data-state", "ready");
  await expect(page.locator(`${host("summary")} #summary`)).toHaveText(/^Run \d+$/);
  await page.close();
});

test("a host for a cell the notebook does not have is missing", async ({ studio }) => {
  const page = await studio.open("runner");

  await page.evaluate(() => {
    const host = document.createElement("marimo-cell");
    host.setAttribute("name", "nope");
    document.body.append(host);
  });

  await expect(page.locator(host("nope"))).toHaveAttribute("data-state", "missing");
  await page.close();
});
