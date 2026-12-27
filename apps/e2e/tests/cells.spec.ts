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

test(
  "a rerun started outside the page updates it without a reload",
  { tag: "@marimo" },
  async ({ studio }) => {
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
  },
);

test("a slow rerun keeps the old output until the cell shows or clears one", async ({ studio }) => {
  const page = await studio.open("runner");
  const paced = page.locator(host("paced"));
  await expect(paced).toHaveAttribute("data-state", "ready");
  await expect(paced.locator("#paced")).toHaveText(/^Pass \d+$/);
  // Each phase and output the element has when the browser paints, in order.
  // marimo's renderer draws in a shadow root.
  await paced.evaluate((element) => {
    const drawn = (root: ParentNode): string =>
      root.querySelector("#paced")?.textContent ??
      [...root.querySelectorAll("*")]
        .map(({ shadowRoot }) => (shadowRoot === null ? "" : drawn(shadowRoot)))
        .join("");
    const seen: Array<string> = [];
    const look = () => {
      const now = `${element.getAttribute("data-state")} ${drawn(element)}`.trim();
      if (seen.at(-1) !== now) {
        seen.push(now);
        element.setAttribute("data-seen", JSON.stringify(seen));
      }
      requestAnimationFrame(look);
    };
    look();
  });
  /** What the element showed so far, and the passes in it. */
  const seen = async () => {
    const all: ReadonlyArray<string> = JSON.parse((await paced.getAttribute("data-seen")) ?? "[]");
    return { all, passes: [...new Set(all.flatMap((state) => state.match(/Pass \d+/) ?? []))] };
  };
  const [first] = (await seen()).passes;

  await studio.run("paced");
  await expect(paced).not.toContainText(first ?? "");
  await expect(paced).toHaveAttribute("data-state", "ready");
  const replaced = await seen();
  const [, second] = replaced.passes;
  expect(replaced.all[1]).toBe(`updating ${first}`);
  expect(replaced.all.at(-1)).toBe(`ready ${second}`);
  expect(replaced.all.filter((state) => !state.includes("Pass"))).toEqual([]);

  const restore = await studio.edit(
    "paced",
    (code) => `${code}\ntime.sleep(0.5)\nmo.output.clear()\ntime.sleep(0.5)`,
  );
  await studio.run("paced");
  await expect(paced).toHaveText("");
  await expect(paced).toHaveAttribute("data-state", "ready");
  const cleared = await seen();
  const [, , third] = cleared.passes;
  expect(cleared.all.slice(cleared.all.indexOf(`updating ${third}`))).toEqual([
    `updating ${third}`,
    "updating",
    "ready",
  ]);
  await restore();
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
