import type { ChildProcess } from "node:child_process";
import type { ServerResponse } from "node:http";

import { test as base } from "@playwright/test";
import { Schema } from "effect";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { appendFile, cp, mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import { liveProcessGroupMembers } from "../scripts/process-group.ts";
import { serve, studio } from "./exported.ts";
import { exited, marimo, repository } from "./studio.ts";

interface Workspace {
  readonly root: string;
  readonly project: string;
  readonly state: string;
  readonly scratch: string;
}

interface ObservedSite {
  readonly url: string;
  readonly unexpectedRequests: ReadonlyArray<string>;
  readonly resumedFrom: ReadonlyArray<string>;
  readonly replaceForecast: (heads: number) => void;
  /** Stop the forecast host, ending its streams and refusing connections. */
  readonly stopHost: () => Promise<void>;
  /** Serve the forecast host again on its port, with the same token and records. */
  readonly startHost: () => Promise<void>;
}

const decodeLaunch = Schema.decodeUnknownSync(
  Schema.fromJsonString(
    Schema.Struct({ url: Schema.String, studio: Schema.optionalKey(Schema.String) }),
  ),
);

const stop = async (child: ChildProcess, command: string) => {
  const group = child.pid;
  if (group === undefined) {
    return;
  }
  let code: number | string | null = child.exitCode;
  if (code === null && child.signalCode === null) {
    child.kill("SIGINT");
    code = await exited(child, 30_000).catch(String);
  }
  const members = liveProcessGroupMembers(group) ?? [];
  if (members.length > 0) {
    process.kill(-group, "SIGKILL");
    throw new Error(`marimo-studio ${command} left processes ${members.join(", ")}`);
  }
  if (code !== 0) {
    throw new Error(`marimo-studio ${command} stopped with ${code ?? child.signalCode}`);
  }
};

const launch = async (
  workspace: Workspace,
  command: "open" | "serve",
  use: (url: string) => Promise<void>,
  args: ReadonlyArray<string> = [],
  entry: "studio" | "url" = "url",
) => {
  const { VIRTUAL_ENV: _environment, ...environment } = process.env;
  if (process.platform === "win32") {
    environment.USERPROFILE = workspace.state;
  }
  const child = spawn(
    "uv",
    [
      "run",
      "--frozen",
      "marimo-studio",
      command,
      workspace.project,
      "--json",
      "--marimo",
      marimo,
      ...(command === "serve" ? ["--no-token"] : []),
      ...args,
    ],
    {
      cwd: repository,
      detached: true,
      env: { ...environment, XDG_STATE_HOME: workspace.state, TMPDIR: workspace.scratch },
      stdio: ["ignore", "pipe", "inherit"],
    },
  );
  try {
    const launched = new Promise<string>((resolve) => {
      let json = "";
      child.stdout.setEncoding("utf8").on("data", (chunk: string) => {
        json += chunk;
        if (json.trimEnd().endsWith("}")) {
          try {
            const link = decodeLaunch(json)[entry];
            if (link) {
              resolve(link);
            }
          } catch {
            // Pretty-printed JSON can reach a nested object's closing brace first.
          }
        }
      });
    });
    await use(
      await Promise.race([
        launched,
        once(child, "exit", { signal: AbortSignal.timeout(180_000) }).then(() => {
          throw new Error(
            `marimo-studio ${command} exited with ${child.exitCode ?? child.signalCode} before printing its URL`,
          );
        }),
      ]),
    );
  } finally {
    await stop(child, command);
  }
};

const frame = (event: string, data: Schema.JsonObject, id?: string) =>
  `${id === undefined ? "" : `id: ${id}\n`}event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;

const openObservedSite = async (
  workspace: Workspace,
  use: (site: ObservedSite) => Promise<void>,
  editing = false,
) => {
  const compare = join(workspace.project, "views", "compare");
  if (!editing) {
    await Promise.all([
      writeFile(
        join(workspace.project, "studio.toml"),
        `title = "The Coin Lab"
default = "compare"
[sources.forecast]
observe = true
[sources.lab]
notebook = "lab.py"
[pages.compare]
title = "Compare"
`,
      ),
      writeFile(
        join(compare, "view.toml"),
        `schema = 2
provider = "marimo-studio/vanilla"
[sources.forecast]
capabilities = ["run", "execute", "values", "controls"]
[sources.lab]
capabilities = ["values", "controls"]
`,
      ),
      writeFile(
        join(compare, "index.html"),
        `<!doctype html><html lang="en"><head><title>Compare forecasts</title></head>
<body><main id="app-shell">
  <marimo-cell source="forecast" name="coin_bias"></marimo-cell>
  <marimo-cell source="lab" name="coin_bias"></marimo-cell>
  <strong mo-source="lab" mo-value="expected_heads"></strong>
</main></body></html>
`,
      ),
    ]);
  }
  const hostId = randomUUID();
  const token = randomUUID();
  const api = "/api/marimo/v1";
  const operations = ["runtime.start", "runtime.run", "runtime.execute"];
  const notebook = {
    id: "nb-forecast",
    name: "Forecast",
    path: null,
    project_id: "proj-forecast",
    modified_at: null,
    operations,
  };
  // Share the Coin Lab slider's cell id on the pinned stock host.
  const cell = {
    id: "vblA",
    notebook_id: notebook.id,
    name: "coin_bias",
    code: null,
    code_fingerprint: "forecast-code",
    config: { column: null, disabled: false, expand_output: false, hide_code: false },
    etag: "forecast-cell",
    version: 1,
  };
  const document = {
    notebook_id: notebook.id,
    order: [cell.id],
    order_etag: "forecast-order",
    etag: "forecast-document",
    saved_etag: "forecast-document",
    app_config: {},
    app_config_etag: "forecast-config",
    version: 1,
  };
  const project = {
    id: notebook.project_id,
    name: "Forecasts",
    root: null,
    status: "indexed",
    message: null,
    operations: [],
  };

  const unexpectedRequests: Array<string> = [];
  const resumedFrom: Array<string> = [];
  const streams = new Set<ServerResponse>();
  let heads = 6;
  let revision = 1;
  const server = createServer((request, response) => {
    const path = new URL(request.url ?? "/", "http://127.0.0.1").pathname;
    const catalog = path === `${api}/events`;
    if (
      request.method !== "GET" ||
      request.headers.authorization !== `Bearer ${token}` ||
      (!catalog && path !== `${api}/notebooks/${notebook.id}/events`)
    ) {
      unexpectedRequests.push(`${request.method} ${path}`);
      response.writeHead(404).end();
      return;
    }

    response.writeHead(200, { "Content-Type": "text/event-stream" });
    if (catalog) {
      response.end(
        frame("host", { host: { operations } }) +
          frame("project", { project }) +
          frame("project", { project: { ...project, id: "proj-unrelated", name: "Unrelated" } }) +
          frame("mori.guide", { guide: "Unrelated forecast guide" }) +
          frame("notebook", { notebook }) +
          frame("ready", {}, "forecast-catalog"),
      );
      return;
    }

    const cursor = `forecast-${revision}`;
    const resume = request.headers["last-event-id"];
    if (typeof resume === "string") {
      resumedFrom.push(resume);
      if (resume !== cursor) {
        response.write(frame("reset", {}));
      }
    }
    if (resume !== cursor) {
      const execution = {
        id: `forecast-execution-${revision}`,
        cell_id: cell.id,
        code_fingerprint: cell.code_fingerprint,
        caused_by_id: null,
        created_at: null,
        run_id: null,
        runtime_id: null,
        state: {
          status: "completed",
          started_at: null,
          completed_at: null,
          depends_on: {},
          outcome: { kind: "succeeded" },
        },
      };
      const output = {
        id: `forecast-output-${revision}`,
        execution_id: execution.id,
        media: {
          mimetype: "text/html",
          data: `<h2>Forecast: ${heads} heads</h2>`,
          metadata: { producer: "mori", interval: [heads - 1, heads + 1] },
        },
      };
      response.write(
        frame("notebook", { notebook }) +
          frame("document", { document }) +
          frame("cell", { cell }) +
          frame("execution", { execution }) +
          frame("output", { output }),
      );
    }
    response.write(frame("ready", {}, cursor));
    streams.add(response);
    response.once("close", () => streams.delete(response));
  });

  try {
    await once(server.listen(0, "127.0.0.1"), "listening");
    const address = server.address();
    if (address === null || typeof address === "string") {
      throw new Error("Forecast host did not bind to a TCP port");
    }
    const state = process.platform === "win32" ? ".marimo" : "marimo";
    const discovery = join(workspace.state, state, "hosts-v1");
    await mkdir(discovery, { recursive: true, mode: 0o700 });
    await writeFile(
      join(discovery, `${hostId}.json`),
      JSON.stringify({
        version: 1,
        name: "Forecast host",
        url: `http://127.0.0.1:${address.port}${api}`,
        token,
        process: {
          pid: process.pid,
          started_at: new Date(Date.now() - process.uptime() * 1000).toISOString(),
        },
      }),
      { mode: 0o600 },
    );
    await launch(
      workspace,
      "open",
      (url) =>
        use({
          url,
          unexpectedRequests,
          resumedFrom,
          replaceForecast(next) {
            heads = next;
            revision += 1;
            for (const stream of streams) {
              stream.end();
            }
          },
          stopHost: () =>
            new Promise<void>((done) => {
              server.close(() => done());
              server.closeAllConnections();
            }),
          startHost: async () => {
            await once(server.listen(address.port, "127.0.0.1"), "listening");
          },
        }),
      editing ? [] : ["--bind", "forecast", hostId, notebook.id],
      editing ? "studio" : "url",
    );
  } finally {
    if (server.listening) {
      await new Promise<void>((done) => {
        server.close(() => done());
        server.closeAllConnections();
      });
    }
  }
};

export const test = base.extend<{
  workspace: Workspace;
  openSite: string;
  twoLabs: string;
  menuSite: string;
  observedSite: ObservedSite;
  editorSite: ObservedSite;
  servedSite: string;
  exportedSite: string;
}>({
  // eslint-disable-next-line no-empty-pattern
  workspace: async ({}, use) => {
    const root = await mkdtemp(join(tmpdir(), "marimo-studio-e2e-site-"));
    try {
      const project = join(root, "project");
      const scratch = join(root, "scratch");
      await cp(join(repository, "examples", "multi-notebook"), project, { recursive: true });
      await mkdir(scratch);
      await use({ root, project, state: join(root, "state"), scratch });
    } finally {
      await rm(root, { recursive: true, force: true });
    }
  },
  twoLabs: [
    async ({ workspace }, use) => {
      await cp(join(workspace.project, "lab.py"), join(workspace.project, "theory.py"));
      await cp(
        join(repository, "apps/e2e/fixtures/two-labs"),
        join(workspace.project, "views/compare"),
        { recursive: true },
      );
      await launch(workspace, "open", use);
    },
    { timeout: 240_000 },
  ],
  menuSite: [
    async ({ workspace }, use) => {
      const fixture = join(repository, "apps/e2e/fixtures/menus");
      await cp(join(fixture, "menus.py"), join(workspace.project, "menus.py"));
      await rm(join(workspace.project, "views/compare"), { recursive: true });
      await cp(join(fixture, "view"), join(workspace.project, "views/compare"), {
        recursive: true,
      });
      await appendFile(
        join(workspace.project, "studio.toml"),
        '\n[sources.menus]\nnotebook = "menus.py"\n',
      );
      await launch(workspace, "open", use);
    },
    { timeout: 240_000 },
  ],
  openSite: [async ({ workspace }, use) => launch(workspace, "open", use), { timeout: 240_000 }],
  editorSite: [
    async ({ workspace }, use) => openObservedSite(workspace, use, true),
    { timeout: 240_000 },
  ],
  observedSite: [
    async ({ workspace }, use) => openObservedSite(workspace, use),
    { timeout: 240_000 },
  ],
  servedSite: [async ({ workspace }, use) => launch(workspace, "serve", use), { timeout: 240_000 }],
  exportedSite: [
    async ({ workspace }, use) => {
      const web = join(workspace.root, "web");
      const prefix = "lessons/coin-lab";
      const output = join(web, prefix);
      await mkdir(dirname(output), { recursive: true });
      const result = await studio(
        [
          "site",
          "export",
          join(workspace.project, "studio.toml"),
          "--output",
          output,
          "--marimo",
          marimo,
        ],
        workspace.state,
      );
      if (result.code !== 0) {
        throw new Error(`marimo-studio site export exited with ${result.code}: ${result.stderr}`);
      }
      const { server, origin } = await serve(web);
      try {
        await use(`${origin}/${prefix}/`);
      } finally {
        await new Promise<void>((done) => {
          server.close(() => done());
        });
      }
    },
    { timeout: 300_000 },
  ],
});

export { expect } from "@playwright/test";
