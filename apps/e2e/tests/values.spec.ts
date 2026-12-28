import { expectFigureSizes } from "./figures.ts";
import { expect, test } from "./studio.ts";

const pageReady = 'html[data-marimo-studio-state="ready"]';
// The hosts of results the `report` cell computes, and every host of the page.
const REPORT_HOSTS = ["#total", "#metrics", "#large", "#chart", "#figure"];
const HOSTS = [...REPORT_HOSTS, "#sketch", "#bars"];

test("a scalar through a pointer and an object as JSON reach their hosts", async ({ studio }) => {
  const page = await studio.open("values");
  await expect(page.locator(pageReady)).toBeAttached();

  await expect(page.locator("#total")).toHaveText("42");
  await expect(page.locator("#total")).toHaveAttribute("data-state", "ready");
  const metrics = await page.evaluate(() => {
    const host = document.querySelector("#metrics");
    return {
      value: host?.marimoValue,
      enumerable: host !== null && Object.keys(host).includes("marimoValue"),
    };
  });
  expect(metrics).toMatchObject({
    value: { total: 42, label: "Ada", rows: [1, 2, 3] },
    enumerable: false,
  });
  await page.close();
});

test("a dataframe reaches page code as an Arrow table", async ({ studio }) => {
  const page = await studio.context.newPage();
  const requests: Array<string> = [];
  page.on("request", (request) => requests.push(request.url()));
  await page.goto(studio.url("values"));

  await expect(page.locator("#rows")).toHaveText("100000");
  expect(requests.filter((url) => url.includes("/arrow-table-"))).toHaveLength(1);
  const source = await page.evaluate(() => {
    const host = document.querySelector("#large");
    const table = host?.marimoValue;
    const data =
      table instanceof Object
        ? Object.getOwnPropertyDescriptor(table, Symbol.for("marimo-studio.data-source"))?.value
        : undefined;
    return { codec: data?.codec, bytes: data?.bytes?.byteLength, text: host?.textContent };
  });
  expect(source.codec).toBe("arrow-ipc-v1");
  expect(source.bytes).toBeGreaterThan(1_000_000);
  expect(source.text).toBe("100000 rows × 2 columns");
  await page.close();
});

test("an output renders natively and as the first accepted image type", async ({ studio }) => {
  const page = await studio.open("values");

  await expect(page.locator("#chart")).toHaveAttribute("data-state", "ready");
  await expect(page.locator("#chart .js-plotly-plot .main-svg").first()).toBeVisible();
  await expect(page.locator("#figure")).toHaveAttribute("data-state", "ready");
  await expect(page.locator("#figure img")).toHaveAttribute("src", /^data:image\/svg\+xml/);
  await page.close();
});

test("a PNG shows at the size marimo shows the figure, an SVG at its own size", async ({
  studio,
}) => {
  const page = await studio.open("values");
  await expect(page.locator(pageReady)).toBeAttached();

  await expectFigureSizes(page);
  await page.close();
});

test("presentation readiness waits for value and output hosts", async ({ studio }) => {
  const page = await studio.open("values");
  await page.waitForSelector(pageReady, { state: "attached" });

  const states = await page.evaluate(
    (hosts) => ({
      states: hosts.map((selector) => document.querySelector(selector)?.getAttribute("data-state")),
      total: document.querySelector("#total")?.textContent,
    }),
    HOSTS,
  );
  expect(states).toEqual({ states: HOSTS.map(() => "ready"), total: "42" });
  await page.close();
});

test("a rerun outside the page updates every host, updating before ready", async ({ studio }) => {
  const page = await studio.open("values");
  await expect(page.locator(pageReady)).toBeAttached();
  await expect(page.locator("#figure img")).toBeAttached();
  const metrics = () => page.evaluate(() => document.querySelector("#metrics")?.marimoValue);
  const before = await metrics();
  // Each host records the states it passes through and the updates it fires.
  await page.evaluate((hosts) => {
    for (const selector of hosts) {
      const host = document.querySelector(selector);
      if (host === null) {
        continue;
      }
      const note = (name: string, word: string) =>
        host.setAttribute(name, `${host.getAttribute(name) ?? ""} ${word}`.trim());
      new MutationObserver(() => {
        const state = host.getAttribute("data-state") ?? "";
        if (host.getAttribute("data-observed-states")?.split(" ").at(-1) !== state) {
          note("data-observed-states", state);
        }
      }).observe(host, { attributes: true, attributeFilter: ["data-state"] });
      for (const type of ["marimo-value-updated", "marimo-output-updated"]) {
        host.addEventListener(type, () => note("data-observed-events", type));
      }
    }
  }, REPORT_HOSTS);

  await studio.run("report");

  for (const selector of ["#metrics", "#large", "#chart", "#figure"]) {
    await expect(page.locator(selector)).toHaveAttribute("data-observed-events", /updated/);
  }
  await expect(page.locator(pageReady)).toBeAttached();
  for (const selector of REPORT_HOSTS) {
    const states = (await page.locator(selector).getAttribute("data-observed-states")) ?? "";
    expect(states, selector).toMatch(/\bupdating\b.*\bready$/);
  }
  expect(await metrics()).not.toEqual(before);
  await expect(page.locator("#rows")).toHaveText("100000");
  await page.close();
});

test("hosts and page code say when the cell behind a value was edited", async ({ studio }) => {
  const page = await studio.open("values");
  await expect(page.locator(pageReady)).toBeAttached();
  const hosts = ["#total", "#chart"];
  for (const selector of hosts) {
    await expect(page.locator(selector)).toHaveAttribute("data-freshness", "current");
  }
  await page.evaluate(async () => {
    const { connect } = await import("marimo-studio");
    const notebook = await connect();
    notebook.follow("metrics.total", ({ status, value, freshness }) => {
      document.body.dataset.followed = JSON.stringify([status, value, freshness]);
    });
  });
  const followed = page.locator("body");
  await expect(followed).toHaveAttribute(
    "data-followed",
    JSON.stringify(["ready", 42, { kind: "current" }]),
  );

  const restore = await studio.edit("report", (code) => `${code}\n_edited = True`);
  try {
    for (const selector of hosts) {
      const host = page.locator(selector);
      await expect(host).toHaveAttribute("data-freshness", "outdated");
      await expect(host).toHaveAttribute("data-freshness-reason", "edited");
      await expect(host).toHaveAttribute("data-state", "ready");
    }
    await expect(followed).toHaveAttribute(
      "data-followed",
      JSON.stringify(["ready", 42, { kind: "outdated", reason: "edited" }]),
    );
  } finally {
    await restore();
  }
  await expect(page.locator("#total")).toHaveAttribute("data-freshness", "current");
  await page.close();
});

test("a retargeted mo-value host shows its new target", async ({ studio }) => {
  const page = await studio.open("dynamic");
  const details = page.locator("#details");
  await expect(details).toHaveText("42");

  await page.evaluate(() =>
    document.querySelector("#details")?.setAttribute("mo-value", "metrics.label"),
  );

  await expect(details).toHaveText("Ada");
  await expect(details).toHaveAttribute("data-state", "ready");
  await page.close();
});

test("a selector the view does not declare is not allowed", async ({ studio }) => {
  const page = await studio.open("values");
  await expect(page.locator(pageReady)).toBeAttached();

  const detail = await page.evaluate(
    () =>
      new Promise((resolve) => {
        const host = document.createElement("span");
        host.id = "undeclared";
        host.setAttribute("mo-value", "metrics.label");
        host.addEventListener("marimo-value-error", (event) => {
          if (event instanceof CustomEvent) {
            resolve(event.detail);
          }
        });
        document.body.append(host);
      }),
  );

  expect(detail).toMatchObject({
    selector: "metrics.label",
    code: "projection-target-not-allowed",
  });
  await expect(page.locator("#undeclared")).toHaveAttribute("data-state", "error");
  await page.close();
});

test("an element with hidden stays hidden whatever display the page gives it", async ({
  studio,
}) => {
  const page = await studio.open("values");
  await expect(page.locator(pageReady)).toBeAttached();

  const displays = await page.evaluate(() => {
    const style = document.createElement("style");
    style.textContent = "main .laid-out { display: flex }";
    document.head.append(style);
    const display = (name: string, attributes: Record<string, string>) => {
      const element = document.createElement(name);
      element.className = "laid-out";
      for (const [key, value] of Object.entries(attributes)) {
        element.setAttribute(key, value);
      }
      document.querySelector("main")?.append(element);
      return getComputedStyle(element).display;
    };
    return {
      cell: display("marimo-cell", { name: "report", hidden: "" }),
      output: display("marimo-output", { value: "figure", hidden: "" }),
      value: display("span", { "mo-value": "total", hidden: "" }),
      found: display("span", { "mo-value": "total", hidden: "until-found" }),
      shown: display("span", { "mo-value": "total" }),
    };
  });

  expect(displays).toEqual({
    cell: "none",
    output: "none",
    value: "none",
    found: "flex",
    shown: "flex",
  });
  await page.close();
});

test("a second host for the same output shows the duplicate error", async ({ studio }) => {
  const page = await studio.open("values");
  await expect(page.locator("#chart")).toHaveAttribute("data-state", "ready");

  await page.evaluate(() => {
    const second = document.createElement("marimo-output");
    second.id = "second";
    second.setAttribute("value", "chart");
    document.body.append(second);
  });

  await expect(page.locator("#second")).toHaveAttribute("data-state", "error");
  await expect(page.locator("#second")).toHaveAttribute(
    "data-marimo-diagnostic-code",
    "duplicate-output-element",
  );
  await expect(page.locator("#chart")).toHaveAttribute("data-state", "ready");
  await page.close();
});

test("notebook.value() reads JSON by default and a table on request", async ({ studio }) => {
  const page = await studio.open("values");
  await expect(page.locator(pageReady)).toBeAttached();

  const result = await page.evaluate(async () => {
    const { connect } = await import("marimo-studio");
    const notebook = await connect();
    const total = await notebook.value("metrics.total");
    const table = await notebook.value("large", { codec: "arrow-ipc-v1" });
    notebook.close();
    return {
      total: total.value,
      revision: total.revision,
      rows: table.value instanceof Object && "numRows" in table.value ? table.value.numRows : null,
    };
  });

  expect(result).toEqual({
    total: 42,
    revision: { executionId: expect.any(String), update: expect.any(Number) },
    rows: 100_000,
  });
  await page.close();
});

test("a page that reads only JSON values loads no Arrow chunk", async ({ studio }) => {
  const page = await studio.context.newPage();
  const requests: Array<string> = [];
  page.on("request", (request) => requests.push(request.url()));
  await page.goto(studio.url("dynamic"));
  await expect(page.locator("#details")).toHaveText("42");
  await expect(page.locator(pageReady)).toBeAttached();

  expect(requests.filter((url) => url.includes("/arrow-table-"))).toEqual([]);
  await page.close();
});
