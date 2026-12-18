import { describe, layer } from "@effect/vitest";
import * as View from "@marimo-studio/protocol/View";
import { Effect, Exit, Fiber, Scope } from "effect";
import { AtomRegistry } from "effect/reactivity";
import { expect, test } from "vite-plus/test";

import * as Preview from "../src/Preview.ts";
import * as Workspace from "../src/Workspace.ts";
import { snapshot, view } from "./fixtures.ts";
import * as Server from "./Server.ts";

const revision = (value: string) => View.ViewRevision.make(value);
const launched = (model: Preview.Model, url: string, at: string) =>
  Preview.transition(model, Preview.Message.Launched({ url, revision: revision(at) }));
const loaded = (model: Preview.Model, key: number) =>
  Preview.transition(model, Preview.Message.FrameLoaded({ key }));

describe("transition", () => {
  test("shows the first frame while it loads", () => {
    const model = launched(Preview.initial, "/open#1", "r1");
    expect(model.shown?.url).toBe("/open#1");
    expect(model.loading).toBeNull();
  });

  test("keeps the frame on screen until a new revision's frame loads its view", () => {
    const first = loaded(loaded(launched(Preview.initial, "/open#1", "r1"), 1), 1);
    const reloading = launched(first, "/open#2", "r2");
    expect(Preview.frames(reloading).map((frame) => frame.url)).toEqual(["/open#1", "/open#2"]);
    // The launch page loads first, then the view's page.
    const launching = loaded(reloading, 2);
    expect(launching.shown?.url).toBe("/open#1");
    const swapped = loaded(launching, 2);
    expect(swapped.shown?.revision).toBe("r2");
    expect(swapped.loading).toBeNull();
  });

  test("a newer revision replaces a frame that is still loading", () => {
    const first = launched(Preview.initial, "/open#1", "r1");
    const model = launched(launched(first, "/open#2", "r2"), "/open#3", "r3");
    expect(Preview.frames(model).map((frame) => frame.url)).toEqual(["/open#1", "/open#3"]);
  });

  test("reports a failed launch and keeps the frame on screen", () => {
    const first = launched(Preview.initial, "/open#1", "r1");
    const failed = Preview.transition(
      first,
      Preview.Message.LaunchFailed({ message: "View report changed" }),
    );
    expect([failed.failure, failed.shown?.url]).toEqual(["View report changed", "/open#1"]);
  });
});

/** A workspace over the fake server, with its snapshot of `views` delivered. */
const workspace = (views: ReadonlyArray<ReturnType<typeof view>>) =>
  Effect.gen(function* () {
    const server = yield* Server.Service;
    const registry = yield* AtomRegistry.AtomRegistry;
    const service = yield* Workspace.Service;
    yield* server.connected;
    yield* server.send(...snapshot({ views }));
    yield* AtomRegistry.getResult(registry, service.state);
    return { server, registry };
  });

const launchLink = (name: string, key: string) => ({
  view: name,
  url: `http://127.0.0.1:9/_studio/open?view=${name}#key=${key}`,
});

/** Wait until the preview shows a frame at `revision`. */
const showing = (registry: AtomRegistry.AtomRegistry, preview: Preview.Interface, at: string) =>
  Effect.callback<Preview.Model>((resume) => {
    const stop = registry.subscribe(
      preview.model,
      (model) => {
        if ([model.shown, model.loading].some((frame) => frame?.revision === at)) {
          resume(Effect.succeed(model));
        }
      },
      { immediate: true },
    );
    return Effect.sync(stop);
  });

layer(Server.workspaceLayer, { buildPerTest: true })("make", (it) => {
  it.effect("launches the view when it opens and again for each new revision", () =>
    Effect.gen(function* () {
      const { server, registry } = yield* workspace([view({ revision: "sha256:1" })]);
      const preview = yield* Effect.forkChild(Preview.make(View.ViewName.make("report")));
      const first = yield* server.answer({ kind: "accept", body: launchLink("report", "a") });
      expect(first).toMatchObject({
        operation: "view.launch",
        params: { view: "report" },
        ifMatch: "a41b7c",
      });
      const model = yield* Fiber.join(preview);
      expect((yield* showing(registry, model, "sha256:1")).shown?.url).toContain("#key=a");

      yield* server.send({
        event: "view",
        id: "c-2",
        data: { view: view({ revision: "sha256:2" }) },
      });
      const second = yield* server.answer({ kind: "accept", body: launchLink("report", "b") });
      expect(second.idempotencyKey).not.toBe(first.idempotencyKey);
      expect((yield* showing(registry, model, "sha256:2")).loading?.url).toContain("#key=b");
    }),
  );

  it.effect("a newer revision supersedes a launch still in flight", () =>
    Effect.gen(function* () {
      const { server, registry } = yield* workspace([view({ revision: "sha256:1" })]);
      const model = yield* Preview.make(View.ViewName.make("report"));
      yield* server.received(({ operation }) => operation === "view.launch");
      yield* server.send({
        event: "view",
        id: "c-2",
        data: { view: view({ revision: "sha256:2", etag: "b52c" }) },
      });
      const launch = yield* server.received(({ ifMatch }) => ifMatch === "b52c");
      expect(yield* server.waiting).toEqual([launch]);
      yield* server.answer({ kind: "accept", body: launchLink("report", "b") });
      expect((yield* showing(registry, model, "sha256:2")).shown?.url).toContain("#key=b");
    }),
  );

  it.effect("a preview for another view launches that view", () =>
    Effect.gen(function* () {
      const { server } = yield* workspace([
        view({ revision: "sha256:1" }),
        view({ name: "draft", default: false, etag: "d1", revision: "sha256:9" }),
      ]);
      const scope = yield* Scope.make();
      yield* Effect.forkChild(
        Preview.make(View.ViewName.make("report")).pipe(Scope.provide(scope)),
      );
      expect(
        (yield* server.answer({ kind: "accept", body: launchLink("report", "a") })).params,
      ).toEqual({
        view: "report",
      });
      yield* Scope.close(scope, Exit.void);
      yield* Effect.forkChild(Preview.make(View.ViewName.make("draft")));
      const switched = yield* server.answer({ kind: "accept", body: launchLink("draft", "c") });
      expect(switched).toMatchObject({ params: { view: "draft" }, ifMatch: "d1" });
    }),
  );

  it.effect("waits for the first revision of a view that has not published", () =>
    Effect.gen(function* () {
      const { server, registry } = yield* workspace([view({ revision: null })]);
      const model = yield* Preview.make(View.ViewName.make("report"));
      expect(registry.get(model.model)).toEqual(Preview.initial);
      yield* server.send({
        event: "view",
        id: "c-2",
        data: { view: view({ revision: "sha256:1" }) },
      });
      yield* server.answer({ kind: "accept", body: launchLink("report", "a") });
      yield* showing(registry, model, "sha256:1");
    }),
  );
});
