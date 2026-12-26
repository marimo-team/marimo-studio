/**
 * Exports of the fixture views whose notebook runs in the browser, served
 * by a static file server per Playwright worker.
 *
 * The worker copies the fixtures, sets `host = "browser"` in the notebook's
 * `[tool.marimo-studio]` table with the packages its cells import as PEP 723
 * dependencies, exports the `native`, `values`, `controls`, `runner`, and
 * `paper` views with `marimo-studio view export`, and serves the exports below
 * `/exports/` on a loopback port the operating system picks. No marimo
 * process runs: each page loads Pyodide and runs the notebook itself.
 *
 * @module
 */
import { test as base } from "@playwright/test";
import { cp, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { appDirectory } from "../scripts/paths.ts";
import { serve, studio } from "./exported.ts";

const fixtures = join(appDirectory, "fixtures");
export const VIEWS = ["native", "values", "controls", "runner", "viewer", "paper"] as const;
const PREFIX = "/exports/";
const HEADER = `# [tool.marimo-studio]
# default = "runner"`;

/**
 * Origins a page whose notebook runs in it reaches besides its own: jsDelivr
 * for Pyodide, its packages, and the MathJax build marimo's Plotly plugin
 * loads, and PyPI for the packages Pyodide lacks.
 */
export const REMOTE = new Set([
  "https://cdn.jsdelivr.net",
  "https://pypi.org",
  "https://files.pythonhosted.org",
]);

export interface InBrowser {
  /** The static server's origin. */
  readonly origin: string;
  /** The URL of an exported view below the server's path prefix. */
  readonly url: (view: (typeof VIEWS)[number]) => string;
}

export const test = base.extend<{ inBrowser: InBrowser }, { browserExports: InBrowser }>({
  browserExports: [
    // eslint-disable-next-line no-empty-pattern
    async ({}, use) => {
      const root = await mkdtemp(join(tmpdir(), "marimo-studio-browser-"));
      const workspace = join(root, "workspace");
      const site = join(root, "site");
      const state = join(root, "state");
      await cp(fixtures, workspace, { recursive: true });
      const notebook = join(workspace, "notebook.py");
      const source = await readFile(notebook, "utf8");
      if (!source.includes(HEADER)) {
        throw new Error(`${notebook} has no ${HEADER}`);
      }
      await writeFile(
        notebook,
        source.replace(
          HEADER,
          [
            '# dependencies = ["anywidget", "matplotlib", "pandas", "plotly", "pyarrow"]',
            "#",
            HEADER,
            '# host = "browser"',
            '# hosts = ["browser"]',
          ].join("\n"),
        ),
      );
      const output = (view: string) => join(site, ...PREFIX.split("/").filter(Boolean), view);
      for (const view of VIEWS) {
        const result = await studio(
          ["view", "export", view, "--target", notebook, "--output", output(view), "--json"],
          state,
        );
        if (result.code !== 0) {
          throw new Error(`Exporting ${view} exited with ${result.code}: ${result.stderr}`);
        }
      }
      const { server, origin } = await serve(site);
      try {
        await use({ origin, url: (view) => `${origin}${PREFIX}${view}/` });
      } finally {
        await new Promise<void>((done) => {
          server.close(() => done());
        });
        await rm(root, { recursive: true, force: true });
      }
    },
    { scope: "worker", timeout: 300_000 },
  ],
  inBrowser: async ({ browserExports }, use) => {
    await use(browserExports);
  },
});

export { expect } from "@playwright/test";
