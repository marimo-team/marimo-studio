import type { Browser, BrowserContext, Page } from "@playwright/test";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";

/**
 * A `marimo-studio serve` process per Playwright worker, behind a reverse
 * proxy that publishes it beneath `/occupancy/`, on a private copy of the
 * fixture notebook and its views.
 *
 * The proxy forwards the prefix in one of two modes. `strip` removes it and
 * rewrites `Host` to the address `serve` listens on, as a default nginx
 * `proxy_pass` does. `keep` forwards the path and `Host` unchanged, and
 * `serve` runs with `--base-url /occupancy`. The proxy answers `404` to any
 * request outside the prefix and records it, and teardown fails when a
 * page sent one. Teardown also interrupts `serve` and checks that every
 * process it started is gone.
 *
 * @module
 */
import { test as base } from "@playwright/test";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { cp, mkdir, mkdtemp, readdir, rm, writeFile } from "node:fs/promises";
import { createServer, request } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { liveProcessGroupMembers } from "../scripts/process-group.ts";
import { exited, fixtures, marimo, repository } from "./studio.ts";

export const PASSWORD = "correct horse battery staple";
const PREFIX = "/occupancy";
const STOP_TIMEOUT = 30_000;

export type Mode = "strip" | "keep";

interface Served {
  readonly url: string;
  readonly listening: string;
}

export interface Readers {
  /** The public root of the views, such as `http://127.0.0.1:53124/occupancy/`. */
  readonly root: string;
  /** The public URL of view `name`. */
  readonly url: (name: string) => string;
  /** A new browser context, one reader, with no session yet. */
  readonly reader: () => Promise<BrowserContext>;
  /** A new reader who signed in, and a page of theirs showing view `name`. */
  readonly signedIn: (name: string) => Promise<Page>;
}

/** Answer below `PREFIX` by forwarding to `target`, and record the rest. */
const proxy = (mode: Mode, target: () => string, strays: Array<string>) =>
  createServer((incoming, outgoing) => {
    const path = incoming.url ?? "/";
    if (path !== PREFIX && !path.startsWith(`${PREFIX}/`)) {
      strays.push(path);
      outgoing.writeHead(404).end();
      return;
    }
    const upstream = new URL(target());
    const forwarded = mode === "strip" ? path.slice(PREFIX.length) || "/" : path;
    const headers = { ...incoming.headers };
    if (mode === "strip") {
      headers.host = upstream.host;
    }
    const sent = request(
      {
        host: upstream.hostname,
        port: upstream.port,
        method: incoming.method,
        path: forwarded,
        headers,
      },
      (answer) => {
        outgoing.writeHead(answer.statusCode ?? 502, answer.headers);
        answer.pipe(outgoing);
      },
    );
    sent.on("error", () => outgoing.destroy());
    outgoing.on("close", () => sent.destroy());
    incoming.pipe(sent);
  });

const listening = async (server: Server) => {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  // SAFETY: a server listening on a TCP host reports an `AddressInfo`.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  const { port } = server.address() as AddressInfo;
  return port;
};

const served = (stdout: NodeJS.ReadableStream) =>
  new Promise<Served>((resolveServed) => {
    let output = "";
    stdout.setEncoding("utf8");
    stdout.on("data", (chunk: string) => {
      output += chunk;
      try {
        // SAFETY: `marimo-studio serve --json` prints this object once it listens.
        // oxlint-disable-next-line typescript/no-unsafe-type-assertion
        resolveServed(JSON.parse(output) as Served);
      } catch {
        // The JSON object arrives in several chunks.
      }
    });
  });

const signIn = async (page: Page) => {
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
};

const readers = async (browser: Browser, root: string): Promise<Readers> => {
  const url = (name: string) => `${root}${name}/`;
  const reader = () => browser.newContext();
  return {
    root,
    url,
    reader,
    signedIn: async (name) => {
      const context = await reader();
      const page = await context.newPage();
      await page.goto(url(name));
      await signIn(page);
      await page.waitForSelector("html[data-marimo-studio-revision]");
      return page;
    },
  };
};

export const test = base.extend<{ readers: Readers }, { mode: Mode; served: Readers }>({
  mode: ["strip", { option: true, scope: "worker" }],
  served: [
    async ({ browser, mode }, use) => {
      const root = await mkdtemp(join(tmpdir(), "marimo-studio-e2e-serve-"));
      const workspace = join(root, "workspace");
      const scratch = join(root, "scratch");
      const password = join(root, "password");
      await cp(fixtures, workspace, { recursive: true });
      await mkdir(scratch);
      await writeFile(password, `${PASSWORD}\n`, { mode: 0o600 });
      const strays: Array<string> = [];
      let upstream = "";
      const server = proxy(mode, () => upstream, strays);
      const port = await listening(server);
      const origin = `http://127.0.0.1:${port}`;
      const { VIRTUAL_ENV: _environment, ...environment } = process.env;
      const child = spawn(
        "uv",
        [
          "run",
          "--frozen",
          "marimo-studio",
          "serve",
          join(workspace, "notebook.py"),
          "--token-password-file",
          password,
          "--origin",
          origin,
          ...(mode === "keep" ? ["--base-url", PREFIX] : []),
          "--marimo",
          marimo,
          "--json",
        ],
        {
          cwd: repository,
          detached: true,
          env: { ...environment, XDG_STATE_HOME: join(root, "state"), TMPDIR: scratch },
          stdio: ["ignore", "pipe", "inherit"],
        },
      );
      const group = child.pid;
      let failure: Error | undefined;
      try {
        if (child.stdout === null) {
          throw new Error("serve has no output");
        }
        const started = await Promise.race([
          served(child.stdout),
          new Promise<never>((_, reject) => {
            child.once("exit", (code) => reject(new Error(`serve exited with ${code}`)));
          }),
        ]);
        upstream = `http://${started.listening}`;
        await use(await readers(browser, `${origin}${PREFIX}/`));
      } catch (cause) {
        failure = cause instanceof Error ? cause : new Error(String(cause));
      }
      child.kill("SIGINT");
      const code = await exited(child, STOP_TIMEOUT).catch((cause: unknown) => {
        if (group !== undefined) {
          process.kill(-group, "SIGKILL");
        }
        return cause instanceof Error ? cause.message : String(cause);
      });
      const members = group === undefined ? [] : (liveProcessGroupMembers(group) ?? []);
      const left = (await readdir(scratch)).filter((name) =>
        name.startsWith("marimo-studio-reader"),
      );
      server.close();
      await rm(root, { recursive: true, force: true });
      if (failure !== undefined) {
        throw failure;
      }
      if (code !== 0) {
        throw new Error(`marimo-studio serve exited with ${code}`);
      }
      if (members.length > 0 || left.length > 0) {
        throw new Error(
          `marimo-studio serve left processes ${members.join(", ")}, copies ${left.join(", ")}`,
        );
      }
      if (strays.length > 0) {
        throw new Error(`Pages requested paths outside ${PREFIX}: ${strays.join(", ")}`);
      }
    },
    { scope: "worker", timeout: 240_000 },
  ],
  readers: async ({ served: worker }, use) => {
    await use(worker);
  },
});

export { signIn };
export { expect } from "@playwright/test";
