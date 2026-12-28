import type { Server } from "node:http";
import type { AddressInfo } from "node:net";

/**
 * Exports of the fixture views, served by a static file server per
 * Playwright worker.
 *
 * The worker exports each view of `VIEWS` from a private copy of the
 * fixtures with `marimo-studio export`, then serves the exports below
 * `/exports/` on a loopback port the operating system picks. The server knows nothing of Studio: it answers files by path.
 *
 * @module
 */
import { test as base } from "@playwright/test";
import { spawn } from "node:child_process";
import { createReadStream } from "node:fs";
import { cp, mkdtemp, rm, stat } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { extname, join, normalize, resolve, sep } from "node:path";
import { pathToFileURL } from "node:url";

import { appDirectory } from "../scripts/paths.ts";
import { marimo } from "./studio.ts";

const repository = resolve(appDirectory, "../..");
const fixtures = join(appDirectory, "fixtures");
export const VIEWS = [
  "native",
  "values",
  "controls",
  "viewer",
  "paper",
  "states",
  "states-paper",
] as const;
const PREFIX = "/exports/";
// The fixture's cells that raise, for which an export exits with status 1.
const FAILING = ["Cell 'broken' raised ", "Cell 'refused' raised "];

const TYPES = new Map([
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript"],
  [".mjs", "text/javascript"],
  [".pdf", "application/pdf"],
  [".css", "text/css"],
  [".json", "application/json"],
  [".png", "image/png"],
  [".svg", "image/svg+xml"],
  [".woff2", "font/woff2"],
  [".woff", "font/woff"],
  [".ttf", "font/ttf"],
]);

export interface Result {
  readonly code: number | null;
  readonly stdout: string;
  readonly stderr: string;
}

/** Whether an export wrote its folder and named the cells that raise, and no others. */
const complete = ({ code, stdout }: Result) => {
  if (code !== 1 || stdout === "") {
    return false;
  }
  // SAFETY: `export --json` prints one result, which lists its failures.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  const { failures } = JSON.parse(stdout) as { failures: ReadonlyArray<{ message: string }> };
  return (
    failures.length === FAILING.length &&
    FAILING.every((failing, index) => failures[index]?.message.startsWith(failing))
  );
};

/** Run `marimo-studio` from the repository's environment. */
export const studio = (args: ReadonlyArray<string>, state: string) =>
  new Promise<Result>((resolveRun, reject) => {
    const { VIRTUAL_ENV: _environment, ...environment } = process.env;
    const child = spawn("uv", ["run", "--frozen", "marimo-studio", ...args], {
      cwd: repository,
      env: { ...environment, XDG_STATE_HOME: state },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (chunk: string) => (stdout += chunk));
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => (stderr += chunk));
    child.once("error", reject);
    child.once("exit", (code) => resolveRun({ code, stdout, stderr }));
  });

/** A static file server for `root` on a loopback port the system picks. */
export const serve = (root: string) =>
  new Promise<{ readonly server: Server; readonly origin: string }>((resolveServe) => {
    const server = createServer((request, response) => {
      const path = decodeURIComponent(new URL(request.url ?? "/", "http://x").pathname);
      const relative = normalize(path.endsWith("/") ? `${path}index.html` : path);
      const file = join(root, relative);
      if (!file.startsWith(root + sep)) {
        response.writeHead(404).end();
        return;
      }
      stat(file).then(
        (found) => {
          if (!found.isFile()) {
            response.writeHead(404).end();
            return;
          }
          response.writeHead(200, {
            "content-type": TYPES.get(extname(file)) ?? "application/octet-stream",
            "content-length": found.size,
          });
          createReadStream(file).pipe(response);
        },
        () => response.writeHead(404).end(),
      );
    });
    server.listen(0, "127.0.0.1", () => {
      // SAFETY: a server listening on a TCP port reports an `AddressInfo`.
      // oxlint-disable-next-line typescript/no-unsafe-type-assertion
      const { port } = server.address() as AddressInfo;
      resolveServe({ server, origin: `http://127.0.0.1:${port}` });
    });
  });

export interface Exported {
  /** The static server's origin, the only one an exported page may reach. */
  readonly origin: string;
  /** The URL of an exported view below the server's path prefix. */
  readonly url: (view: (typeof VIEWS)[number]) => string;
  /** The `file://` URL of an exported view's entry document. */
  readonly file: (view: (typeof VIEWS)[number]) => string;
  /** The fixture notebook in the worker's copy, and the state directory its exports use. */
  readonly notebook: string;
  readonly state: string;
}

export const test = base.extend<{ exported: Exported }, { exports: Exported }>({
  exports: [
    // eslint-disable-next-line no-empty-pattern
    async ({}, use) => {
      const root = await mkdtemp(join(tmpdir(), "marimo-studio-export-"));
      try {
        const workspace = join(root, "workspace");
        const site = join(root, "site");
        const state = join(root, "state");
        await cp(fixtures, workspace, { recursive: true });
        const notebook = join(workspace, "notebook.py");
        const output = (view: string) => join(site, ...PREFIX.split("/").filter(Boolean), view);
        for (const view of VIEWS) {
          const result = await studio(
            [
              "export",
              notebook,
              view,
              "--output",
              output(view),
              "--marimo",
              marimo,
              "--record-timeout",
              "120",
              "--json",
            ],
            state,
          );
          if (!complete(result)) {
            throw new Error(`Exporting ${view} exited with ${result.code}: ${result.stderr}`);
          }
        }
        const { server, origin } = await serve(site);
        try {
          await use({
            origin,
            url: (view) => `${origin}${PREFIX}${view}/`,
            file: (view) => pathToFileURL(join(output(view), "index.html")).href,
            notebook,
            state,
          });
        } finally {
          await new Promise<void>((done) => {
            server.close(() => done());
          });
        }
      } finally {
        await rm(root, { recursive: true, force: true });
      }
    },
    { scope: "worker", timeout: 300_000 },
  ],
  exported: async ({ exports }, use) => {
    await use(exports);
  },
});

export { expect } from "@playwright/test";
