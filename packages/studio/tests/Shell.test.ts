import * as View from "@marimo-studio/protocol/View";
import * as Api from "@marimo-studio/protocol/Workspace";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Effect, Exit, Layer, Scope } from "effect";
import { SecureRandom } from "effect/crypto";
import { HttpClient } from "effect/http";
import { AsyncResult, AtomRegistry } from "effect/reactivity";
import { afterEach, describe, expect, test, vi } from "vite-plus/test";

import type { Atoms } from "./atoms.ts";

import * as Document from "../src/Document.ts";
import * as Shell from "../src/Shell.ts";
import * as State from "../src/State.ts";
import * as Workspace from "../src/Workspace.ts";
import { atoms } from "./atoms.ts";
import { content, document, read, snapshot, view, workspace } from "./fixtures.ts";
import * as Server from "./Server.ts";

const address = new Workspace.Address({
  view: View.ViewName.make("report"),
  path: Api.DocumentPath.make("index.html"),
});

const cleanups: Array<() => Promise<void>> = [];

afterEach(async () => {
  vi.useRealTimers();
  for (const cleanup of cleanups.splice(0)) {
    await cleanup();
  }
});

/** A shell over the fake server, with a Source pane showing the document at its first text. */
async function open() {
  const scope = Scope.makeUnsafe();
  const { server, client } = await Effect.runPromise(Server.make().pipe(Scope.provide(scope)));
  const shell = Shell.make(
    Workspace.layer.pipe(
      Layer.provide(Layer.succeed(HttpClient.HttpClient, client)),
      Layer.provide(SecureRandom.layerWebCrypto),
    ),
  );
  const registry = AtomRegistry.make();
  cleanups.push(async () => {
    registry.dispose();
    await Effect.runPromise(Scope.close(scope, Exit.void));
  });
  const run = <A>(effect: Effect.Effect<A>) => Effect.runPromise(effect);
  const show = () => registry.mount(shell.document(address));
  const close = show();
  await run(server.connected);
  await run(server.send(...snapshot({ documents: [document()] })));
  await run(server.answer({ kind: "accept", body: content() }, "document.read"));
  const handle = await until(registry, shell, "saved");
  return { server, registry, shell, run, handle, close, show };
}

/** The document's handle once its model's status is `status`. */
const until = (registry: AtomRegistry.AtomRegistry, shell: Shell.Shell, status: Document.Status) =>
  new Promise<Document.Interface>((resolve) => {
    const stop = registry.subscribe(
      shell.document(address),
      (result) => {
        if (AsyncResult.isSuccess(result) && Document.status(result.value.model) === status) {
          resolve(result.value.handle);
          queueMicrotask(() => stop());
        }
      },
      { immediate: true },
    );
  });

/** Close the Source pane and let more than the idle time pass. */
const leave = async (close: () => void) => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  close();
  // The registry schedules each removal on the next macrotask, which stays real.
  for (let tick = 0; tick < 5; tick += 1) {
    await new Promise<void>((resolve) => {
      setImmediate(resolve);
    });
  }
  await vi.advanceTimersByTimeAsync(6 * 60_000);
  vi.useRealTimers();
};

describe("documents", () => {
  test.each([
    {
      status: "error" as const,
      problem: Problems.ForbiddenProblem.make({ detail: "index.html is read-only" }),
    },
    {
      status: "conflict" as const,
      problem: read(Api.SourceConflictProblem, "problems/source-conflict.json"),
    },
  ])(
    "keeps a draft whose write ended in $status after the pane closes",
    async ({ status, problem }) => {
      const { server, registry, shell, run, handle, close, show } = await open();
      handle.edit("my draft");
      await run(server.answer({ kind: "reject", problem }, "document.write"));
      await until(registry, shell, status);
      await leave(close);
      show();
      const shown = registry.get(shell.document(address));
      expect(AsyncResult.isSuccess(shown) && shown.value.model).toMatchObject({
        draft: "my draft",
      });
      expect(await run(server.waiting)).toEqual([]);
    },
  );

  test("reads a saved document again once the pane has been closed for the idle time", async () => {
    const { server, registry, shell, run, handle, close, show } = await open();
    handle.edit("my draft");
    await run(
      server.answer({ kind: "accept", body: document({ revision: "sha256:2" }) }, "document.write"),
    );
    await until(registry, shell, "saved");
    await leave(close);
    show();
    expect(AsyncResult.isSuccess(registry.get(shell.document(address)))).toBe(false);
    expect(await run(server.received(() => true))).toMatchObject({ operation: "document.read" });
  });
});

describe("the shown view", () => {
  /** The records of a notebook with the views `names`, of which `default_view` is the default. */
  const records = (default_view: string, ...names: ReadonlyArray<string>) =>
    [
      { event: "workspace" as const, data: { workspace: workspace({ default_view }) } },
      ...names.map((name) => ({
        event: "view" as const,
        data: { view: view({ name, etag: name, default: name === default_view }) },
      })),
    ].reduce(State.reduce, State.initial());

  const shells: Array<Atoms> = [];
  afterEach(() => {
    for (const shell of shells.splice(0)) {
      shell.dispose();
    }
  });
  const shell = () => {
    const opened = atoms();
    shells.push(opened);
    return opened;
  };

  test("stays when an agent changes the default right after the records arrive", () => {
    const studio = shell();
    studio.records(records("report", "draft", "report"));
    expect(studio.shown()).toBe("report");
    studio.records(records("draft", "draft", "report"));
    expect(studio.shown()).toBe("report");
  });

  test("is the first view an agent creates in a notebook without views, until the person picks", () => {
    const studio = shell();
    studio.records(
      State.reduce(State.initial(), {
        event: "workspace",
        data: { workspace: workspace({ default_view: null }) },
      }),
    );
    expect(studio.shown()).toBeNull();
    studio.records(records("report", "report"));
    expect(studio.shown()).toBe("report");
    studio.records(records("draft", "draft", "report"));
    expect(studio.shown()).toBe("report");
    studio.choose("draft");
    expect(studio.shown()).toBe("draft");
  });

  test("moves to the default when an agent removes it, and stays there when the default changes", () => {
    const studio = shell();
    studio.records(records("report", "draft", "report", "summary"));
    studio.records(records("draft", "draft", "report", "summary"));
    studio.records(records("draft", "draft", "summary"));
    expect(studio.shown()).toBe("draft");
    studio.records(records("summary", "draft", "summary"));
    expect(studio.shown()).toBe("draft");
  });

  test("returns to the view the shell showed first when an agent removes the chosen view", () => {
    const studio = shell();
    studio.records(records("report", "draft", "report", "summary"));
    studio.choose("draft");
    studio.records(records("summary", "draft", "report", "summary"));
    studio.records(records("summary", "report", "summary"));
    expect(studio.shown()).toBe("report");
  });

  test("shows the view the address names once an agent creates it", () => {
    const studio = shell();
    studio.choose("draft");
    studio.records(records("report", "report"));
    expect(studio.shown()).toBe("report");
    studio.records(records("summary", "report", "summary"));
    expect(studio.shown()).toBe("report");
    studio.records(records("summary", "draft", "report", "summary"));
    expect(studio.shown()).toBe("draft");
  });
});

describe("the Source pane", () => {
  const manifest = document({ id: "report/view.toml", path: "view.toml", language: "toml" });
  const data = document({ id: "report/data.json", path: "data.json", access: "read" });
  const index = document();
  const records = (...documents: ReadonlyArray<State.Document>) =>
    [
      { event: "workspace" as const, data: { workspace: workspace({ default_view: "report" }) } },
      { event: "view" as const, data: { view: view({ name: "report", default: true }) } },
      ...documents.map((document) => ({ event: "document" as const, data: { document } })),
    ].reduce(State.reduce, State.initial());

  test("keeps the document it opened when an agent adds one it would open first", () => {
    const studio = atoms();
    try {
      studio.records(records());
      const tab = studio.source("report");
      expect(tab()).toBeNull();
      studio.records(records(manifest, data));
      expect(tab()).toBe("view.toml");
      studio.records(records(manifest, data, index));
      expect(tab()).toBe("view.toml");
    } finally {
      studio.dispose();
    }
  });
});
