import type { BrowserContext } from "@playwright/test";

/**
 * One view per built-in provider, made from its default starter, on each
 * host a view runs on.
 *
 * The `starters` worker fixture copies `fixtures-starters/notebook.py` and
 * runs `marimo-studio view create` with the default starter of every
 * provider that `marimo-studio starters` reports available in this
 * environment. The host fixtures build on that copy:
 *
 * - `sessionViews` runs `marimo-studio open` with the pinned marimo and
 *   redeems a view link in a browser context its tests share.
 * - `snapshotViews` exports each view with `marimo-studio view export`.
 * - `browserViews` sets `host = "browser"` on a second copy and exports each
 *   view.
 *
 * A static file server per worker serves both export folders.
 *
 * @module
 */
import { test as base } from "@playwright/test";
import { spawn } from "node:child_process";
import { cp, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import { appDirectory } from "../scripts/paths.ts";
import { serve, studio } from "./exported.ts";
import { exited, marimo, repository, served } from "./studio.ts";

export const PROVIDERS = [
  "vanilla",
  "react",
  "svelte",
  "notebook-kit",
  "quarto",
  "typst",
  "latex",
] as const;
export type Provider = (typeof PROVIDERS)[number];

const fixture = join(appDirectory, "fixtures-starters", "notebook.py");
const TABLE = "# [tool.marimo-studio]";
const STOP_TIMEOUT = 30_000;

interface Starter {
  readonly id: string;
  readonly availability: { readonly available: boolean; readonly reason: string | null };
}

export interface Starters {
  /** The notebook the views were created on, and the state directory of its commands. */
  readonly notebook: string;
  readonly state: string;
  /** Why the provider's default starter is unavailable here, or `undefined` when it is. */
  readonly unavailable: (provider: Provider) => string | undefined;
}

export interface Session {
  readonly context: BrowserContext;
  readonly url: (provider: Provider) => string;
}

export interface Exports {
  readonly url: (provider: Provider) => string;
}

const run = async (args: ReadonlyArray<string>, state: string) => {
  const result = await studio(args, state);
  if (result.code !== 0) {
    throw new Error(`marimo-studio ${args.join(" ")} exited with ${result.code}: ${result.stderr}`);
  }
  return result.stdout;
};

/** Export every available provider's view of `notebook` below `site`, then serve `site`. */
const exportAll = async (
  starters: Starters,
  notebook: string,
  site: string,
  args: ReadonlyArray<string>,
) => {
  for (const provider of PROVIDERS) {
    if (starters.unavailable(provider) !== undefined) {
      continue;
    }
    await run(
      [
        "view",
        "export",
        provider,
        "--target",
        notebook,
        "--output",
        join(site, provider),
        "--json",
        ...args,
      ],
      starters.state,
    );
  }
  return serve(site);
};

export const test = base.extend<
  object,
  { starters: Starters; sessionViews: Session; snapshotViews: Exports; browserViews: Exports }
>({
  starters: [
    // eslint-disable-next-line no-empty-pattern
    async ({}, use) => {
      const root = await mkdtemp(join(tmpdir(), "marimo-studio-providers-"));
      const state = join(root, "state");
      const notebook = join(root, "workspace", "notebook.py");
      await cp(fixture, notebook);
      // SAFETY: `marimo-studio view starters --json` prints this object.
      // oxlint-disable-next-line typescript/no-unsafe-type-assertion
      const listed = JSON.parse(await run(["starters", "--json"], state)) as {
        readonly starters: ReadonlyArray<Starter>;
      };
      const reasons = new Map(
        PROVIDERS.map((provider) => {
          const id = `marimo-studio/${provider}:default`;
          const starter = listed.starters.find((listing) => listing.id === id);
          if (starter === undefined) {
            throw new Error(`marimo-studio starters lists no ${id}`);
          }
          const { available, reason } = starter.availability;
          return [provider, available ? undefined : (reason ?? `${id} is unavailable`)] as const;
        }),
      );
      // Each creation rewrites the notebook's metadata, so they run one at a time.
      for (const provider of PROVIDERS) {
        if (reasons.get(provider) !== undefined) {
          continue;
        }
        await run(
          [
            "view",
            "create",
            provider,
            "--target",
            notebook,
            "--starter",
            `marimo-studio/${provider}:default`,
            "--json",
          ],
          state,
        );
      }
      try {
        await use({ notebook, state, unavailable: (provider) => reasons.get(provider) });
      } finally {
        await rm(root, { recursive: true, force: true });
      }
    },
    { scope: "worker", timeout: 120_000 },
  ],
  sessionViews: [
    async ({ starters, browser }, use) => {
      const { VIRTUAL_ENV: _environment, ...environment } = process.env;
      const child = spawn(
        "uv",
        [
          "run",
          "--frozen",
          "marimo-studio",
          "open",
          starters.notebook,
          "--marimo",
          marimo,
          "--json",
        ],
        {
          cwd: repository,
          detached: true,
          env: { ...environment, XDG_STATE_HOME: starters.state },
          stdio: ["ignore", "pipe", "inherit"],
        },
      );
      try {
        const links = await served(child);
        const origins = new Map(links.views.map(({ view, origin }) => [view, origin]));
        if (origins.size === 0) {
          throw new Error("marimo-studio open serves no views");
        }
        const context = await browser.newContext();
        const launch = await context.newPage();
        // Each view has an origin and a session of its own.
        for (const { view, url } of links.views) {
          await launch.goto(url);
          await launch.waitForURL(`**/${view}/`);
        }
        await launch.close();
        await use({ context, url: (provider) => `${origins.get(provider)}/${provider}/` });
        await context.close();
      } finally {
        child.kill("SIGINT");
        await exited(child, STOP_TIMEOUT).catch(() => {
          if (child.pid !== undefined) {
            process.kill(-child.pid, "SIGKILL");
          }
        });
      }
    },
    { scope: "worker", timeout: 180_000 },
  ],
  snapshotViews: [
    async ({ starters }, use) => {
      const site = await mkdtemp(join(tmpdir(), "marimo-studio-providers-snapshot-"));
      const { server, origin } = await exportAll(starters, starters.notebook, site, [
        "--marimo",
        marimo,
        "--record-timeout",
        "120",
      ]);
      try {
        await use({ url: (provider) => `${origin}/${provider}/` });
      } finally {
        await new Promise<void>((done) => {
          server.close(() => done());
        });
        await rm(site, { recursive: true, force: true });
      }
    },
    { scope: "worker", timeout: 300_000 },
  ],
  browserViews: [
    async ({ starters }, use) => {
      const root = await mkdtemp(join(tmpdir(), "marimo-studio-providers-browser-"));
      const workspace = join(root, "workspace");
      await cp(dirname(starters.notebook), workspace, { recursive: true });
      const notebook = join(workspace, "notebook.py");
      const source = await readFile(notebook, "utf8");
      if (!source.includes(TABLE)) {
        throw new Error(`${notebook} has no ${TABLE}`);
      }
      await writeFile(
        notebook,
        source.replace(TABLE, [TABLE, '# host = "browser"', '# hosts = ["browser"]'].join("\n")),
      );
      const { server, origin } = await exportAll(starters, notebook, join(root, "site"), []);
      try {
        await use({ url: (provider) => `${origin}/${provider}/` });
      } finally {
        await new Promise<void>((done) => {
          server.close(() => done());
        });
        await rm(root, { recursive: true, force: true });
      }
    },
    { scope: "worker", timeout: 300_000 },
  ],
});

export { expect } from "@playwright/test";
