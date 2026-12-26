import type { BrowserContext, Page } from "@playwright/test";
import type { ChildProcess } from "node:child_process";

/**
 * A `marimo-studio open` process per Playwright worker, on a private copy of
 * the fixture notebook and its views, with the marimo release `version` names.
 *
 * The worker waits for the run that `marimo-studio open` starts to finish
 * before its first test, redeems each view's link in a browser context its
 * tests share, and on teardown interrupts the command and checks that every
 * process it started is gone.
 *
 * @module
 */
import { test as base } from "@playwright/test";
import { spawn } from "node:child_process";
import { cp, mkdtemp, readdir, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

import { marimoVersion } from "../../../scripts/lib/MarimoVersion.ts";
import { appDirectory } from "../scripts/paths.ts";
import { liveProcessGroupMembers } from "../scripts/process-group.ts";

export const repository = resolve(appDirectory, "../..");
export const fixtures = join(appDirectory, "fixtures");
export const version = marimoVersion();
// The fixture notebook shows pandas DataFrames, Plotly charts, a matplotlib
// figure, and an anywidget, and its views read DataFrames as Arrow.
export const marimo = `uv run --no-project --with marimo==${version} --with pandas --with plotly --with matplotlib --with pyarrow --with anywidget marimo`;
const STOP_TIMEOUT = 30_000;

interface Served {
  readonly api: string;
  readonly record: string;
  /** The Studio link, which opens the shell on the Studio origin once. */
  readonly studio: string;
  readonly origins: { readonly studio: string };
  /** Each view's launch link, on the view's own origin. */
  readonly views: ReadonlyArray<{
    readonly view: string;
    readonly origin: string;
    readonly url: string;
  }>;
}

interface HostRecord {
  readonly token: string;
  readonly process: { readonly pid: number };
}

export interface Studio {
  /** The origin of the view `name`, such as `http://127.0.0.1:53124`. */
  readonly origin: (name: string) => string;
  /** The gateway's Studio origin, which serves the shell. */
  readonly shellOrigin: string;
  /** The Studio link `marimo-studio open` printed, which `context` redeemed. */
  readonly link: string;
  /** The directory of view `name`, in the worker's copy of the fixtures. */
  readonly viewDirectory: (name: string) => string;
  /** A context whose pages hold the gateway's browser session. */
  readonly context: BrowserContext;
  /** The root URL of the view `name`. */
  readonly url: (name: string) => string;
  /** Open the view `name` in a new page of `context`. */
  readonly open: (name: string) => Promise<Page>;
  /** Open the Studio shell in a new page of `context`. */
  readonly shell: () => Promise<Page>;
  /** Run the named cell through the host surface, as a client other than the page. */
  readonly run: (cell: string) => Promise<void>;
  /**
   * Edit the named cell's code with `change` through the host surface, without
   * running it. Resolves to the function that restores the code.
   */
  readonly edit: (cell: string, change: (code: string) => string) => Promise<() => Promise<void>>;
}

interface Cell {
  readonly id: string;
  readonly name: string;
  readonly code: string;
  readonly config: unknown;
}

interface Status {
  readonly state: { readonly status: string };
}

/** The records of the frames this harness reads. */
interface FrameData {
  readonly notebook?: { readonly id: string };
  readonly cell?: Cell;
  readonly runtime?: Status;
  readonly run?: Status & { readonly id: string };
  readonly execution?: Status & { readonly id: string; readonly cell_id: string | null };
  /** The item a `<kind>.removed` event removes. */
  readonly id?: string;
}

/** The cells of a run, or the changes of an edit. */
interface RequestBody {
  readonly cells?: ReadonlyArray<{ readonly id: string | undefined }>;
  readonly changes?: ReadonlyArray<{
    readonly kind: "replace_cell";
    readonly base_etag: "*";
    readonly cell: Cell;
  }>;
}

interface Frame {
  readonly text: string;
  readonly event: string;
  readonly data: FrameData;
}

/** The frames of an event stream, until the caller stops reading. */
async function* frames(url: string, headers: Record<string, string>): AsyncGenerator<Frame> {
  const response = await fetch(url, { headers });
  if (!response.ok || response.body === null) {
    throw new Error(`GET ${url}: ${response.status}`);
  }
  const decoder = new TextDecoder();
  const reader = response.body.getReader();
  let buffered = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        return;
      }
      buffered += decoder.decode(value, { stream: true });
      const texts = buffered.split("\n\n");
      buffered = texts.pop() ?? "";
      for (const text of texts) {
        const lines = text.split("\n");
        const event = lines.find((line) => line.startsWith("event: "))?.slice(7);
        const data = lines.find((line) => line.startsWith("data: "))?.slice(6);
        if (event === undefined || data === undefined) {
          continue;
        }
        // SAFETY: the tests read the fields of these events that they assert on.
        // oxlint-disable-next-line typescript/no-unsafe-type-assertion
        yield { text, event, data: JSON.parse(data) as FrameData };
      }
    }
  } finally {
    await reader.cancel();
  }
}

/** The frames of an event stream up to and including `ready`, with each frame's text. */
export const untilReady = async (url: string, headers: Record<string, string>) => {
  const read: Array<Frame> = [];
  for await (const frame of frames(url, headers)) {
    read.push(frame);
    if (frame.event === "ready") {
      return read;
    }
  }
  throw new Error(`${url} ended before ready`);
};

/**
 * Follow a notebook stream until the run that `marimo-studio open` starts
 * has finished: the runtime is ready, no run is pending, and every cell has a
 * completed execution.
 */
const opened = async (url: string, headers: Record<string, string>) => {
  const cells = new Set<string>();
  const executions = new Map<string, Status & { readonly cell_id: string | null }>();
  const runs = new Map<string, Status>();
  let runtime: Status | undefined;
  let ready = false;
  for await (const { event, data } of frames(url, headers)) {
    if (data.cell !== undefined) {
      cells.add(data.cell.id);
    }
    if (data.runtime !== undefined) {
      runtime = data.runtime;
    }
    if (data.run !== undefined) {
      runs.set(data.run.id, data.run);
    }
    if (data.execution !== undefined) {
      executions.set(data.execution.id, data.execution);
    }
    if (event === "run.removed" && data.id !== undefined) {
      runs.delete(data.id);
    }
    if (event === "execution.removed" && data.id !== undefined) {
      executions.delete(data.id);
    }
    if (event === "ready") {
      ready = true;
    }
    const completed = new Set(
      [...executions.values()].flatMap((execution) =>
        execution.state.status === "completed" && execution.cell_id !== null
          ? [execution.cell_id]
          : [],
      ),
    );
    if (
      ready &&
      runtime?.state.status === "ready" &&
      [...runs.values()].every((run) => run.state.status === "completed") &&
      [...cells].every((cell) => completed.has(cell))
    ) {
      return;
    }
  }
  throw new Error(`${url} ended before the notebook's cells ran`);
};

/** The links `marimo-studio open --json` prints once it serves. */
export const served = (child: ChildProcess) =>
  new Promise<Served>((resolveServed, reject) => {
    let output = "";
    child.stdout?.setEncoding("utf8");
    child.stdout?.on("data", (chunk: string) => {
      output += chunk;
      try {
        // SAFETY: `marimo-studio open --json` prints this object once it serves.
        // oxlint-disable-next-line typescript/no-unsafe-type-assertion
        resolveServed(JSON.parse(output) as Served);
      } catch {
        // The JSON object arrives in several chunks.
      }
    });
    child.once("exit", (code) => reject(new Error(`marimo-studio open exited with ${code}`)));
  });

export const exited = (child: ChildProcess, timeout: number) =>
  new Promise<number | null>((resolveExit, reject) => {
    if (child.exitCode !== null) {
      resolveExit(child.exitCode);
      return;
    }
    const timer = setTimeout(() => reject(new Error("marimo-studio did not stop")), timeout);
    child.once("exit", (code) => {
      clearTimeout(timer);
      resolveExit(code);
    });
  });

const alive = (pid: number) => {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
};

export const test = base.extend<{ studio: Studio }, { worker: Studio }>({
  worker: [
    async ({ browser }, use) => {
      const root = await mkdtemp(join(tmpdir(), "marimo-studio-e2e-"));
      const workspace = join(root, "workspace");
      const state = join(root, "state");
      await cp(fixtures, workspace, { recursive: true });
      const { VIRTUAL_ENV: _environment, ...environment } = process.env;
      const child = spawn(
        "uv",
        [
          "run",
          "--frozen",
          "marimo-studio",
          "open",
          join(workspace, "notebook.py"),
          "--marimo",
          marimo,
          "--json",
        ],
        {
          cwd: repository,
          detached: true,
          env: { ...environment, XDG_STATE_HOME: state },
          stdio: ["ignore", "pipe", "inherit"],
        },
      );
      const group = child.pid;
      const records = join(state, "marimo", "hosts-v1");
      const studioRecords = join(state, "marimo-studio", "hosts-v1");
      let pids: Array<number> = [];
      let failure: Error | undefined;
      try {
        const studio = await served(child);
        // SAFETY: Studio writes its record in this shape.
        // oxlint-disable-next-line typescript/no-unsafe-type-assertion
        const record = JSON.parse(await readFile(studio.record, "utf8")) as HostRecord;
        pids = await Promise.all(
          (await readdir(records)).map(async (name) => {
            // SAFETY: marimo writes its host records in this shape.
            // oxlint-disable-next-line typescript/no-unsafe-type-assertion
            const host = JSON.parse(await readFile(join(records, name), "utf8")) as HostRecord;
            return host.process.pid;
          }),
        );
        const bearer = { Authorization: `Bearer ${record.token}` };
        const request = (method: string, path: string, body: RequestBody) =>
          fetch(`${studio.api}${path}`, {
            method,
            headers: {
              ...bearer,
              "Content-Type": "application/json",
              "Idempotency-Key": crypto.randomUUID(),
            },
            body: JSON.stringify(body),
          }).then((response) => {
            if (!response.ok) {
              throw new Error(`${method} ${path}: ${response.status}`);
            }
          });
        const [notebook] = (await untilReady(`${studio.api}/events`, bearer)).flatMap((event) =>
          event.data.notebook === undefined ? [] : [event.data.notebook.id],
        );
        const stream = `${studio.api}/notebooks/${notebook}/events`;
        const cells = new Map(
          (await untilReady(stream, bearer)).flatMap((event) =>
            event.data.cell === undefined
              ? []
              : [[event.data.cell.name, event.data.cell.id] as const],
          ),
        );
        // `marimo-studio open` starts the runtime and runs every cell once.
        // Tests start from that state, with no run of their own in flight.
        await opened(stream, bearer);

        const context = await browser.newContext();
        const origins = new Map(studio.views.map(({ view, origin }) => [view, origin]));
        if (origins.size === 0) {
          throw new Error("The fixture notebook has no views");
        }
        const launch = await context.newPage();
        // Each view has an origin and a session of its own.
        for (const { view, url } of studio.views) {
          await launch.goto(url);
          await launch.waitForURL(`**/${view}/`);
        }
        // The Studio link gives the context the Studio origin's session.
        await launch.goto(studio.studio);
        await launch.waitForURL(`${studio.origins.studio}/`);
        await launch.close();
        const origin = (name: string) => {
          const found = origins.get(name);
          if (found === undefined) {
            throw new Error(`The fixture notebook has no view ${name}`);
          }
          return found;
        };
        const url = (name: string) => `${origin(name)}/${name}/`;
        await use({
          origin,
          shellOrigin: studio.origins.studio,
          link: studio.studio,
          viewDirectory: (name) => join(workspace, "studio", "notebook", name),
          context,
          url,
          open: async (name) => {
            const page = await context.newPage();
            await page.goto(url(name));
            return page;
          },
          shell: async () => {
            const page = await context.newPage();
            await page.goto(`${studio.origins.studio}/`);
            return page;
          },
          run: (cell) =>
            request("POST", `/notebooks/${notebook}/runtime/runs`, {
              cells: [{ id: cells.get(cell) }],
            }),
          edit: async (name, change) => {
            const frames = await untilReady(stream, bearer);
            const cell = frames.find((frame) => frame.data.cell?.name === name)?.data.cell;
            if (cell === undefined) {
              throw new Error(`The fixture notebook has no cell ${name}`);
            }
            const { id, code, config } = cell;
            const replace = (next: string) =>
              request("POST", `/notebooks/${notebook}/edits`, {
                changes: [
                  {
                    kind: "replace_cell",
                    base_etag: "*",
                    cell: { id, name, config, code: next },
                  },
                ],
              });
            await replace(change(code));
            return () => replace(code);
          },
        });
        await context.close();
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
      const remaining = [
        ...(await readdir(records).catch(() => [])),
        ...(await readdir(studioRecords).catch(() => [])),
      ];
      const running = pids.filter(alive);
      const members = group === undefined ? [] : (liveProcessGroupMembers(group) ?? []);
      await rm(root, { recursive: true, force: true });
      if (failure !== undefined) {
        throw failure;
      }
      if (code !== 0) {
        throw new Error(`marimo-studio open exited with ${code}`);
      }
      if (remaining.length > 0 || running.length > 0 || members.length > 0) {
        throw new Error(
          `marimo-studio open left records ${remaining.join(", ")}, ` +
            `processes ${[...running, ...members].join(", ")}`,
        );
      }
    },
    { scope: "worker", timeout: 180_000 },
  ],
  studio: async ({ worker }, use) => {
    await use(worker);
  },
});

export { expect } from "@playwright/test";
