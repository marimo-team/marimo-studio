import type { IncomingHttpHeaders, OutgoingHttpHeaders, Server } from "node:http";
import type { AddressInfo } from "node:net";

/**
 * `marimo edit --headless --host 0.0.0.0 --no-token` with Studio installed,
 * behind a reverse proxy that publishes it beneath `/notebooks/a1b2c3/`, one
 * per Playwright worker, on a notebook with a slider and no views.
 *
 * The proxy acts as hosted notebook services do. It drops `Cookie` and
 * `Set-Cookie`, rewrites `Origin` and `Host` to marimo's internal address,
 * and streams responses and WebSockets. `strip` removes the prefix, so the
 * browser sees a prefix marimo does not. `keep` forwards the path, and
 * marimo runs with `--base-url`. A second origin, which no marimo setting
 * names, serves a page that frames the editor.
 *
 * The proxy answers `404` to a request outside the prefix and records it,
 * and teardown fails when a page sent one. Teardown also stops marimo and
 * checks that every process it started is gone.
 *
 * @module
 */
import { test as base } from "@playwright/test";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { createServer, request } from "node:http";
import { connect } from "node:net";
import { join } from "node:path";

import { liveProcessGroupMembers, signalProcessGroup } from "../scripts/process-group.ts";
import { exited, repository, version } from "./studio.ts";

export const PREFIX = "/notebooks/a1b2c3";
const STOP_TIMEOUT = 30_000;
const READY_TIMEOUT = 120_000;
const PORT_ATTEMPTS = 5;

export type Mode = "strip" | "keep";

export const NOTEBOOK = `import marimo

app = marimo.App()


@app.cell
def setup():
    import marimo as mo
    return (mo,)


@app.cell
def size_control(mo):
    size = mo.ui.slider(1, 10, value=3, label="Size")
    size
    return (size,)


@app.cell
def area_out(mo, size):
    mo.md(f"Area {size.value * size.value}")
    return


if __name__ == "__main__":
    app.run()
`;

export interface Proxied {
  /** The editor's public URL, such as `http://127.0.0.1:53124/notebooks/a1b2c3/`. */
  readonly editor: string;
  /** A page on another origin that frames the editor. */
  readonly framing: string;
  /** The notebook file marimo edits. */
  readonly notebook: string;
  /** Requests a page sent outside the prefix. */
  readonly strays: ReadonlyArray<string>;
}

const listening = async (server: Server) => {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  // SAFETY: a server listening on a TCP host reports an `AddressInfo`.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  const { port } = server.address() as AddressInfo;
  return port;
};

/** A port the operating system picked and released for marimo to bind. */
const freePort = async () => {
  const server = createServer();
  const port = await listening(server);
  server.close();
  await once(server, "close");
  return port;
};

/** The headers marimo receives: no cookies, and marimo's own address. */
const forwarded = (headers: IncomingHttpHeaders, target: string): OutgoingHttpHeaders => {
  const { cookie: _cookie, origin, ...rest } = headers;
  const host = new URL(target).host;
  return origin === undefined ? { ...rest, host } : { ...rest, host, origin: target };
};

const proxy = (mode: Mode, address: () => string, strays: Array<string>) => {
  const outside = (path: string) => path !== PREFIX && !path.startsWith(`${PREFIX}/`);
  const upstreamPath = (path: string) =>
    mode === "strip" ? path.slice(PREFIX.length) || "/" : path;
  const server = createServer((incoming, outgoing) => {
    const path = incoming.url ?? "/";
    if (outside(path)) {
      strays.push(path);
      outgoing.writeHead(404).end();
      return;
    }
    const target = address();
    const upstream = new URL(target);
    const sent = request(
      {
        host: upstream.hostname,
        port: upstream.port,
        method: incoming.method,
        path: upstreamPath(path),
        headers: forwarded(incoming.headers, target),
      },
      (answer) => {
        const { "set-cookie": _cookies, ...headers } = answer.headers;
        outgoing.writeHead(answer.statusCode ?? 502, headers);
        answer.pipe(outgoing);
      },
    );
    sent.on("error", () => outgoing.destroy());
    outgoing.on("close", () => sent.destroy());
    incoming.pipe(sent);
  });
  server.on("upgrade", (incoming, socket, head) => {
    const path = incoming.url ?? "/";
    if (outside(path)) {
      strays.push(path);
      socket.destroy();
      return;
    }
    const target = address();
    const upstream = new URL(target);
    const tunnel = connect(Number(upstream.port), upstream.hostname, () => {
      const headers = forwarded(incoming.headers, target);
      const lines = Object.entries(headers).flatMap(([name, value]) =>
        value === undefined
          ? []
          : (Array.isArray(value) ? value : [value]).map((v) => `${name}: ${v}`),
      );
      tunnel.write(
        `${incoming.method} ${upstreamPath(path)} HTTP/1.1\r\n${lines.join("\r\n")}\r\n\r\n`,
      );
      tunnel.write(head);
      tunnel.pipe(socket);
      socket.pipe(tunnel);
    });
    tunnel.on("error", () => socket.destroy());
    socket.on("error", () => tunnel.destroy());
  });
  return server;
};

/** A page that frames `editor`, as a hosted notebook service frames its editors. */
const framingPage = (editor: () => string) =>
  createServer((_incoming, outgoing) => {
    outgoing.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    outgoing.end(
      `<!doctype html><title>Notebooks</title>` +
        `<style>body{margin:0}iframe{border:0;width:100vw;height:100vh}</style>` +
        `<iframe title="Notebook editor" src="${editor()}"></iframe>`,
    );
  });

const ready = async (url: string) => {
  const deadline = Date.now() + READY_TIMEOUT;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok && (await response.text()).includes("</body>")) {
        return;
      }
    } catch {
      // marimo is still starting.
    }
    await new Promise((resolveWait) => {
      setTimeout(resolveWait, 250);
    });
  }
  throw new Error(`marimo did not answer at ${url}`);
};

/** Run marimo's editor on `notebook.py` in `root`, passing its messages through. */
const edit = (mode: Mode, root: string, port: number) => {
  const { VIRTUAL_ENV: _environment, ...environment } = process.env;
  const child = spawn(
    "uv",
    [
      "run",
      "--project",
      repository,
      "--frozen",
      "--with",
      `marimo==${version}`,
      "marimo",
      "edit",
      "notebook.py",
      "--headless",
      "--host",
      "0.0.0.0",
      "--port",
      String(port),
      "--no-token",
      "--skip-update-check",
      ...(mode === "keep" ? ["--base-url", PREFIX] : []),
    ],
    {
      // marimo saves a notebook below its working directory under its name.
      cwd: root,
      detached: true,
      env: { ...environment, XDG_STATE_HOME: join(root, "state") },
      stdio: ["ignore", "inherit", "pipe"],
    },
  );
  let errors = "";
  child.stderr.on("data", (chunk: Buffer) => {
    errors += chunk.toString();
    process.stderr.write(chunk);
  });
  const closed = new Promise<number | null>((resolveClosed) => {
    child.once("close", resolveClosed);
  });
  return { child, closed, portTaken: () => /address already in use/i.test(errors) };
};

export const test = base.extend<{}, { mode: Mode; proxied: Proxied }>({
  mode: ["strip", { option: true, scope: "worker" }],
  proxied: [
    async ({ mode }, use) => {
      // marimo's editor saves a notebook below the system's temporary folder
      // only through its Save as dialog, so the notebook lives in the
      // repository's cache folder.
      const scratch = join(repository, ".cache", "e2e");
      await mkdir(scratch, { recursive: true });
      const root = await mkdtemp(join(scratch, "proxied-"));
      const notebook = join(root, "notebook.py");
      await writeFile(notebook, NOTEBOOK);
      const strays: Array<string> = [];
      let target = "";
      const server = proxy(mode, () => target, strays);
      const origin = `http://127.0.0.1:${await listening(server)}`;
      const editor = `${origin}${PREFIX}/`;
      const outer = framingPage(() => editor);
      const framing = `http://localhost:${await listening(outer)}/`;
      const launch = async () => {
        const port = await freePort();
        target = `http://127.0.0.1:${port}`;
        return edit(mode, root, port);
      };
      let marimo = await launch();
      let failure: Error | undefined;
      try {
        // Another process can take the free port before marimo binds it.
        for (let attempt = 1; ; attempt += 1) {
          const outcome = await Promise.race([
            ready(editor),
            marimo.closed.then((code) => ({ code })),
          ]);
          if (outcome === undefined) {
            break;
          }
          if (!marimo.portTaken() || attempt === PORT_ATTEMPTS) {
            throw new Error(`marimo exited with ${outcome.code}`);
          }
          marimo = await launch();
        }
        await use({ editor, framing, notebook, strays });
      } catch (cause) {
        failure = cause instanceof Error ? cause : new Error(String(cause));
      }
      const { child } = marimo;
      const group = child.pid;
      if (group !== undefined) {
        signalProcessGroup(group, "SIGINT");
      }
      const code = await exited(child, STOP_TIMEOUT).catch((cause: unknown) => {
        if (group !== undefined) {
          signalProcessGroup(group, "SIGKILL");
        }
        return cause instanceof Error ? cause.message : String(cause);
      });
      const members = group === undefined ? [] : (liveProcessGroupMembers(group) ?? []);
      server.closeAllConnections();
      server.close();
      outer.close();
      await rm(root, { recursive: true, force: true });
      if (failure !== undefined) {
        throw failure;
      }
      if (members.length > 0) {
        throw new Error(`marimo left processes running (${String(code)}): ${members.join(", ")}`);
      }
      if (strays.length > 0) {
        throw new Error(`Pages requested paths outside ${PREFIX}: ${strays.join(", ")}`);
      }
    },
    { scope: "worker" },
  ],
});

export { expect } from "@playwright/test";
