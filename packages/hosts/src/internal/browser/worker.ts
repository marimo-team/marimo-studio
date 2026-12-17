/**
 * The worker of a `browser` page: Pyodide, marimo's in-browser host, and one
 * notebook.
 *
 * On `start` it loads Pyodide, installs marimo's dependencies from Pyodide's
 * lockfile and PyPI, then the marimo wheel without its dependencies, as
 * marimo's own lockfile entry for the browser does. It then opens the
 * notebook, installs the packages its PEP 723 metadata lists and those its
 * imports name in Pyodide's lockfile, and runs its cells. Messages that
 * arrive before the notebook is open wait for it.
 *
 * @module
 */
import type * as Messages from "./messages.ts";

import glue from "./worker.py?raw";

/** The part of Pyodide's API the worker uses. */
interface Pyodide {
  readonly FS: { writeFile(path: string, data: string): void };
  loadPackage(names: ReadonlyArray<string>): Promise<void>;
  loadPackagesFromImports(code: string): Promise<void>;
  runPythonAsync(code: string): Promise<void>;
  pyimport(name: string): { Notebook(filename: string): PyNotebook };
  readonly globals: { set(name: string, value: string): void };
}

/** `Notebook` of `worker.py`. Calls and commands answer `{"status", "body"}` JSON text. */
interface PyNotebook {
  install(): Promise<void>;
  start(load: (code: string) => Promise<void>): void;
  subscribe(
    id: string,
    stream: string,
    cursor: string | null,
    kinds: string | null,
    runId: string | null,
    emit: (event: string) => void,
  ): Promise<void>;
  unsubscribe(id: string): void;
  call(raw: string): Promise<string>;
  command(raw: string): string;
}

interface PyodideModule {
  loadPyodide(options: {
    readonly indexURL: string;
    readonly convertNullToNone: boolean;
  }): Promise<Pyodide>;
}

// The workspace's TypeScript library is the DOM's, so the worker scope is
// declared as far as the worker uses it.
declare const self: {
  postMessage(message: Messages.FromWorker): void;
  addEventListener(
    type: "message",
    listener: (event: MessageEvent<Messages.ToWorker>) => void,
  ): void;
};

const HOME = "/home/pyodide";
// Packages marimo imports that Pyodide's lockfile provides. marimo routes
// `urllib` through the browser's `fetch` when `pyodide_http` is installed.
const LOCKED = [
  "micropip",
  "msgspec",
  "packaging",
  "narwhals",
  "docutils",
  "pygments",
  "jedi",
  "pyodide-http",
];

const send = (message: Messages.FromWorker) => self.postMessage(message);

const internal = (detail: string) =>
  JSON.stringify({
    status: 500,
    body: { type: "urn:marimo:problem:internal", title: "Internal error", status: 500, detail },
  });

const open = async (start: Messages.Start): Promise<PyNotebook> => {
  // SAFETY: `pyodide.mjs` of every Pyodide release exports `loadPyodide`.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  const module = (await import(/* @vite-ignore */ `${start.pyodide}pyodide.mjs`)) as PyodideModule;
  // The page sends `null` for an absent cursor, which Python reads as None.
  const pyodide = await module.loadPyodide({ indexURL: start.pyodide, convertNullToNone: true });
  await pyodide.loadPackage(LOCKED);
  // marimo's two dependencies outside Pyodide's lockfile are pure-Python
  // wheels on PyPI.
  pyodide.globals.set("studio_wheel", start.wheel);
  await pyodide.runPythonAsync(
    [
      "import micropip",
      'await micropip.install(["markdown", "pymdown-extensions"])',
      "await micropip.install(studio_wheel, deps=False)",
      "import sys",
      `sys.path.insert(0, ${JSON.stringify(HOME)})`,
    ].join("\n"),
  );
  pyodide.FS.writeFile(`${HOME}/marimo_studio_worker.py`, glue);
  const path = `${HOME}/${start.filename}`;
  pyodide.FS.writeFile(path, start.source);
  const notebook = pyodide.pyimport("marimo_studio_worker").Notebook(path);
  await notebook.install();
  const load = (code: string) => pyodide.loadPackagesFromImports(code);
  await load(start.source);
  notebook.start(load);
  return notebook;
};

let notebook: Promise<PyNotebook> | null = null;

const serve = async (opened: PyNotebook, message: Exclude<Messages.ToWorker, Messages.Start>) => {
  switch (message.kind) {
    case "subscribe":
      try {
        await opened.subscribe(
          message.id,
          message.stream,
          message.cursor,
          message.kinds,
          message.runId,
          (event: string) => send({ kind: "event", id: message.id, event }),
        );
        send({ kind: "subscribed", id: message.id });
      } catch (cause) {
        send({ kind: "closed", id: message.id, message: String(cause) });
      }
      return;
    case "unsubscribe":
      opened.unsubscribe(message.id);
      return;
    case "call":
      try {
        send({
          kind: "reply",
          id: message.id,
          reply: await opened.call(JSON.stringify(message.call)),
        });
      } catch (cause) {
        send({ kind: "reply", id: message.id, reply: internal(String(cause)) });
      }
      return;
    case "command":
      try {
        send({
          kind: "reply",
          id: message.id,
          reply: opened.command(JSON.stringify(message.command)),
        });
      } catch (cause) {
        send({ kind: "reply", id: message.id, reply: internal(String(cause)) });
      }
  }
};

self.addEventListener("message", (event: MessageEvent<Messages.ToWorker>) => {
  const message = event.data;
  if (message.kind === "start") {
    notebook ??= open(message);
    notebook.catch((cause: unknown) => send({ kind: "failed", message: String(cause) }));
    return;
  }
  if (notebook === null) {
    send({ kind: "failed", message: "The page sent a request before it started the worker." });
    return;
  }
  // A worker whose notebook did not open answered `failed` already.
  notebook.then((opened) => serve(opened, message)).catch(() => undefined);
});
