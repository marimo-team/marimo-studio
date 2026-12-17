import { describe, layer } from "@effect/vitest";
import * as View from "@marimo-studio/protocol/View";
import { Effect, Exit, Fiber, Scope } from "effect";
import { AtomRegistry } from "effect/reactivity";
import { TestClock } from "effect/testing";
import { expect, test } from "vite-plus/test";

import * as Preview from "../src/Preview.ts";
import * as Workspace from "../src/Workspace.ts";
import { snapshot, view } from "./fixtures.ts";
import * as Server from "./Server.ts";

const revision = (value: string) => View.ViewRevision.make(value);
const launched = (model: Preview.Model, url: string, at: string) =>
  Preview.transition(model, { kind: "launched", url, revision: revision(at) });
const shown = (model: Preview.Model, key: number) =>
  Preview.transition(model, { kind: "shown", key });

describe("transition", () => {
  test("waits for the first page to announce itself", () => {
    const model = launched(Preview.initial, "/open#1", "r1");
    expect(Preview.frames(model)[0]?.url).toBe("/open#1");
    expect(shown(model, 1).shown?.revision).toBe("r1");
  });

  test("keeps the frame on screen until a new revision's frame loads its view", () => {
    const first = shown(launched(Preview.initial, "/open#1", "r1"), 1);
    const reloading = launched(first, "/open#2", "r2");
    expect(Preview.frames(reloading).map((frame) => frame.url)).toEqual(["/open#1", "/open#2"]);
    expect(reloading.shown?.url).toBe("/open#1");
    const swapped = shown(reloading, 2);
    expect(swapped.shown?.revision).toBe("r2");
    expect(Preview.frames(swapped)).toEqual([swapped.shown]);
  });

  test("a newer revision replaces a frame that is still loading", () => {
    const first = shown(launched(Preview.initial, "/open#1", "r1"), 1);
    const model = launched(launched(first, "/open#2", "r2"), "/open#3", "r3");
    expect(Preview.frames(model).map((frame) => frame.url)).toEqual(["/open#1", "/open#3"]);
    expect(shown(model, 2)).toEqual(model);
  });

  test("reports a failed launch and keeps the frame on screen", () => {
    const first = shown(launched(Preview.initial, "/open#1", "r1"), 1);
    const failed = Preview.transition(first, { kind: "failed", message: "View report changed" });
    expect(failed).toMatchObject({
      phase: { kind: "failed", message: "View report changed" },
      shown: { url: "/open#1" },
    });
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
  Effect.callback<Preview.Frame>((resume) => {
    const stop = registry.subscribe(
      preview.model,
      (model) => {
        const frame = Preview.frames(model).find((item) => item.revision === at);
        if (frame) {
          resume(Effect.succeed(frame));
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
      expect((yield* showing(registry, model, "sha256:1")).url).toContain("#key=a");

      yield* server.send({
        event: "view",
        id: "c-2",
        data: { view: view({ revision: "sha256:2" }) },
      });
      const second = yield* server.answer({ kind: "accept", body: launchLink("report", "b") });
      expect(second.idempotencyKey).not.toBe(first.idempotencyKey);
      expect((yield* showing(registry, model, "sha256:2")).url).toContain("#key=b");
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
      expect((yield* showing(registry, model, "sha256:2")).url).toContain("#key=b");
    }),
  );

  it.effect("cancels a stalled launch request and lets the author retry", () =>
    Effect.gen(function* () {
      const { server, registry } = yield* workspace([view({ revision: "sha256:1" })]);
      const preview = yield* Preview.make(View.ViewName.make("report"));
      yield* server.received(({ operation }) => operation === "view.launch");
      yield* TestClock.adjust("15 seconds");
      expect(yield* server.waiting).toEqual([]);
      expect(registry.get(preview.model).phase).toMatchObject({ kind: "failed" });
      preview.retry();
      yield* server.answer({ kind: "accept", body: launchLink("report", "retry") });
      const frame = yield* showing(registry, preview, "sha256:1");
      preview.shown(frame.key);
      yield* TestClock.adjust("16 seconds");
      expect(registry.get(preview.model)).toMatchObject({ shown: frame, phase: { kind: "idle" } });
    }),
  );

  it.effect("keeps the visible page when a replacement stalls or announces itself late", () =>
    Effect.gen(function* () {
      const { server, registry } = yield* workspace([view({ revision: "sha256:1" })]);
      const preview = yield* Preview.make(View.ViewName.make("report"));
      yield* server.answer({ kind: "accept", body: launchLink("report", "a") });
      const first = yield* showing(registry, preview, "sha256:1");
      preview.shown(first.key);
      yield* server.send({
        event: "view",
        id: "c-2",
        data: { view: view({ revision: "sha256:2" }) },
      });
      yield* server.answer({ kind: "accept", body: launchLink("report", "b") });
      const late = yield* showing(registry, preview, "sha256:2");
      yield* TestClock.adjust("15 seconds");
      preview.shown(late.key);
      expect(registry.get(preview.model)).toMatchObject({
        shown: first,
        phase: { kind: "failed" },
      });
      preview.retry();
      yield* server.answer({ kind: "accept", body: launchLink("report", "c") });
      const next = yield* showing(registry, preview, "sha256:2");
      preview.shown(next.key);
      expect(Preview.frames(registry.get(preview.model))).toEqual([next]);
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
