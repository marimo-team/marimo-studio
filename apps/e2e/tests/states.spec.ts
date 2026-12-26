import type { Page } from "@playwright/test";

import { Schema } from "effect";

import { expect, test } from "./exported.ts";
import { expectSetControls, set } from "./set-controls.ts";

// The parts of marimo-export's recording v1 these tests read.
const Manifest = Schema.Struct({
  states: Schema.Array(
    Schema.Struct({
      names: Schema.Array(Schema.String),
      inputs: Schema.Struct({ color: Schema.Array(Schema.String), size: Schema.Number }),
      state: Schema.Struct({ sha256: Schema.String }),
    }),
  ),
});
const RenderIndex = Schema.Struct({
  renders: Schema.Array(
    Schema.Struct({
      entries: Schema.Array(
        Schema.Struct({ states: Schema.Array(Schema.String), record: Schema.Number }),
      ),
    }),
  ),
  records: Schema.Array(Schema.Struct({ bundle: Schema.Struct({ id: Schema.String }) })),
});

const host = (name: string) => `marimo-cell[name="${name}"]`;
const pageReady = 'html[data-marimo-studio-state="ready"]';

interface Watched {
  /** Each page state `<html data-marimo-studio-state>` took, in order. */
  readonly states: Array<string>;
  /** The output and value text of each painted frame, when either changed. */
  readonly frames: Array<[string, string]>;
}

declare global {
  interface Window {
    watched?: Watched;
  }
}

/**
 * Open the exported `states` view and record, from the page itself, every
 * page state and the output and value text before each frame it paints.
 * The browser runs animation frame callbacks only for frames it paints, so
 * a frame a view transition holds back records nothing.
 */
const open = async (page: Page, url: string) => {
  await page.goto(url);
  await expect(page.locator(pageReady)).toBeAttached();
  await expect(page.locator("#picked")).toHaveText("red 1");
  await page.evaluate(() => {
    const root = document.documentElement;
    const watched: Watched = {
      states: [root.getAttribute("data-marimo-studio-state") ?? ""],
      frames: [],
    };
    window.watched = watched;
    const output = () => {
      const cell = document.querySelector('marimo-cell[name="choice_out"]');
      for (const element of cell?.querySelectorAll("*") ?? []) {
        const found = element.shadowRoot?.querySelector("#choice-out")?.textContent;
        if (found !== undefined && found !== null) {
          return found.replace("Picked", "").trim();
        }
      }
      return cell?.querySelector("#choice-out")?.textContent?.replace("Picked", "").trim() ?? "";
    };
    new MutationObserver(() => {
      const state = root.getAttribute("data-marimo-studio-state") ?? "";
      if (watched.states.at(-1) !== state) {
        watched.states.push(state);
      }
    }).observe(root, { attributes: true, attributeFilter: ["data-marimo-studio-state"] });
    const frame = () => {
      const pair: [string, string] = [
        output(),
        document.querySelector("#picked")?.textContent?.trim() ?? "",
      ];
      const last = watched.frames.at(-1);
      if (last === undefined || last[0] !== pair[0] || last[1] !== pair[1]) {
        watched.frames.push(pair);
      }
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  });
};

/** What `open` watched, once the page has painted what it shows now. */
const watched = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<Watched>((resolve) => {
        requestAnimationFrame(() =>
          requestAnimationFrame(() => resolve(window.watched ?? { states: [], frames: [] })),
        );
      }),
  );

const slider = (page: Page) => page.locator(host("choices")).getByRole("slider");
const dropdown = (page: Page) => page.locator(host("choices")).getByRole("combobox");

const shows = async (page: Page, picked: string) => {
  await expect(page.locator("#picked")).toHaveText(picked);
  await expect(page.locator(host("choice_out"))).toContainText(`Picked ${picked}`);
  await expect(page.locator(pageReady)).toBeAttached();
};

test("each recorded combination of controls shows its own output and value", async ({
  page,
  exported,
}) => {
  await open(page, exported.url("states"));

  for (const color of ["red", "blue"]) {
    if (color === "blue") {
      await dropdown(page).selectOption("blue");
    }
    await shows(page, `${color} 1`);
    for (const size of [2, 3]) {
      await slider(page).focus();
      await page.keyboard.press("ArrowRight");
      await shows(page, `${color} ${size}`);
    }
    await slider(page).focus();
    await page.keyboard.press("Home");
    await shows(page, `${color} 1`);
  }
});

test("a switch leaves ready once and paints no mix of two states", async ({ page, exported }) => {
  await open(page, exported.url("states"));

  await dropdown(page).selectOption("blue");
  await shows(page, "blue 1");
  await slider(page).focus();
  await page.keyboard.press("ArrowRight");
  await shows(page, "blue 2");

  const { states, frames } = await watched(page);
  expect(states).toEqual(["ready", "loading", "ready", "loading", "ready"]);
  expect(frames.map(([output]) => output)).toEqual(["red 1", "blue 1", "blue 2"]);
  for (const [output, value] of frames) {
    expect(output).toBe(value);
  }
});

test("controls accept the next click as soon as a recorded state is painted", async ({
  page,
  exported,
}) => {
  await open(page, exported.url("states"));
  // A page animation makes the browser's transition overlay outlive the update.
  await page.addStyleTag({
    content: `@keyframes reveal { from { opacity: 0; } }
      ::view-transition-new(root) { animation: reveal 5s !important; }`,
  });
  await dropdown(page).selectOption("blue");
  await shows(page, "blue 1");

  // An ordinary Playwright click waits for anything covering the slider to disappear.
  await slider(page).click({ force: true });
  await expect(slider(page)).toBeFocused();
});

test("a slow state response keeps the newer selection on screen", async ({ page, exported }) => {
  const base = exported.url("states");
  const manifest = Schema.decodeSync(Schema.fromJsonString(Manifest))(
    await (await page.request.get(`${base}recording.json`)).text(),
  );
  const slow = manifest.states.find(
    ({ inputs }) => inputs.color[0] === "blue" && inputs.size === 1,
  );
  const delayed = `${base}states/${slow?.state.sha256}.json`;
  const started = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  await page.route(delayed, async (route) => {
    started.resolve();
    await release.promise;
    await route.continue();
  });
  try {
    await open(page, base);
    await dropdown(page).selectOption("blue");
    await started.promise;
    await slider(page).focus();
    await page.keyboard.press("ArrowRight");
    await shows(page, "blue 2");

    const oldResponse = page.waitForResponse(delayed);
    release.resolve();
    await (await oldResponse).finished();
    await page.evaluate(
      () =>
        new Promise<void>((resolve) => {
          requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
        }),
    );
    await shows(page, "blue 2");
    expect((await watched(page)).frames).toEqual([
      ["red 1", "red 1"],
      ["blue 2", "blue 2"],
    ]);
  } finally {
    release.resolve();
  }
});

test("values no state records keep the last display and mark the page", async ({
  page,
  exported,
}) => {
  await open(page, exported.url("states"));
  await slider(page).focus();
  await page.keyboard.press("End");

  await expect(page.locator("html[data-marimo-studio-unrecorded]")).toBeAttached();
  await expect(page.getByRole("status").filter({ hasText: "was not recorded" })).toBeVisible();
  await expect(slider(page)).toHaveAttribute("aria-valuenow", "4");
  await expect(page.locator("#picked")).toHaveText("red 1");

  await page.keyboard.press("ArrowLeft");
  await shows(page, "red 3");
  await expect(page.locator("html[data-marimo-studio-unrecorded]")).not.toBeAttached();
  await expect(page.getByText("was not recorded")).toBeHidden();
});

test("a control the recording plan does not name stays read only", async ({ page, exported }) => {
  await open(page, exported.url("states"));
  const threshold = page.locator(host("threshold"));

  await expect(threshold.locator("marimo-ui-element")).toHaveAttribute("aria-disabled", "true");
  await expect(
    page.locator(host("choices")).locator("marimo-ui-element").first(),
  ).not.toHaveAttribute("aria-disabled", "true");
  await threshold.getByRole("slider").focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.locator("#picked")).toHaveText("red 1");
  expect((await watched(page)).states).toEqual(["ready"]);
});

test("a render view records one PDF per state and shows the selected one", async ({
  page,
  exported,
}) => {
  const base = exported.url("states-paper");
  const read = async <A>(schema: Schema.Codec<A, string>, path: string) =>
    Schema.decodeSync(schema)(await (await page.request.get(`${base}${path}`)).text());
  const manifest = await read(Schema.fromJsonString(Manifest), "recording.json");
  const index = await read(Schema.fromJsonString(RenderIndex), "_studio/renders/index.json");
  expect(manifest.states).toHaveLength(6);
  expect(index.renders[0]?.entries.map(({ states }) => states[0])).toEqual(
    manifest.states.map(({ names }) => names[0]),
  );
  expect(new Set(index.records.map(({ bundle }) => bundle.id)).size).toBe(6);

  await page.goto(base);
  const render = page.locator('marimo-output[render="main.typ"]');
  await expect(render).toHaveAttribute("data-state", "ready");
  await expect(render.locator(".page .textLayer").first()).toContainText("Picked red 1");

  const selected = manifest.states.find(
    ({ inputs }) => inputs.color[0] === "blue" && inputs.size === 2,
  );
  expect(selected?.names[0]).toBeDefined();
  await page.route(`${base}recording.json`, async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), default: selected?.names[0] },
    });
  });
  await page.reload();
  await expect(render).toHaveAttribute("data-state", "ready");
  await expect(render.locator(".page .textLayer").first()).toContainText("Picked blue 2");
});

test("page code sets recorded controls, and hears what moving one says", async ({
  page,
  exported,
}) => {
  await page.goto(exported.url("states"));
  await expect(page.locator(pageReady)).toBeAttached();

  await expectSetControls(page);

  // No state holds this value, so the page keeps the one it shows.
  const root = page.locator("html");
  await expect(root).not.toHaveAttribute("data-marimo-studio-unrecorded");
  expect(await set(page, { size: 9 })).toBeNull();
  await expect(root).toHaveAttribute("data-marimo-studio-unrecorded", "");
  await expect(page.locator("#picked")).toHaveText("red 2");
  // The plan names no states for this control, which shows disabled.
  expect(await set(page, { threshold: 5 })).toBe("unsupported-operation");
});
