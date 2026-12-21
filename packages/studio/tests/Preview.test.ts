import { describe, layer } from "@effect/vitest";
import * as View from "@marimo-studio/protocol/View";
import * as Api from "@marimo-studio/protocol/Workspace";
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

  test("a publication back at the shown revision drops the frame still loading", () => {
    const first = shown(launched(Preview.initial, "/open#1", "r1"), 1);
    const kept = Preview.transition(launched(first, "/open#2", "r2"), { kind: "kept" });
    expect(kept).toMatchObject({ shown: first.shown, phase: { kind: "idle" } });
    expect(shown(kept, 2)).toEqual(kept);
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

const publish = (server: Server.Interface, id: string, record: ReturnType<typeof view>) =>
  server.send({ event: "view", id, data: { view: record } });

/** Wait until the preview's model satisfies `predicate`. */
const until = (
  registry: AtomRegistry.AtomRegistry,
  preview: Preview.Interface,
  predicate: (model: Preview.Model) => boolean,
) =>
  Effect.callback<Preview.Model>((resume) => {
    const stop = registry.subscribe(
      preview.model,
      (model) => {
        if (predicate(model)) {
          resume(Effect.succeed(model));
        }
      },
      { immediate: true },
    );
    return Effect.sync(stop);
  });

/** Wait until the preview mounts a frame at `revision`. */
const showing = (registry: AtomRegistry.AtomRegistry, preview: Preview.Interface, at: string) =>
  until(registry, preview, (model) =>
    Preview.frames(model).some((frame) => frame.revision === at),
  ).pipe(Effect.map((model) => Preview.frames(model).find((frame) => frame.revision === at)!));

/** Wait for the frame at `revision`, and announce its page. */
const announce = (registry: AtomRegistry.AtomRegistry, preview: Preview.Interface, at: string) =>
  Effect.tap(showing(registry, preview, at), (frame) =>
    Effect.sync(() => preview.shown(frame.key)),
  );

/** A preview of `report` showing its page at `sha256:1`. */
const opened = Effect.gen(function* () {
  const { server, registry } = yield* workspace([view({ revision: "sha256:1" })]);
  const preview = yield* Preview.make(View.ViewName.make("report"));
  yield* server.answer({ kind: "accept", body: launchLink("report", "a") });
  const first = yield* announce(registry, preview, "sha256:1");
  return { server, registry, preview, first };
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

      yield* publish(server, "c-2", view({ revision: "sha256:2" }));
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
      yield* publish(server, "c-2", view({ revision: "sha256:2", etag: "b52c" }));
      const launch = yield* server.received(({ ifMatch }) => ifMatch === "b52c");
      expect(yield* server.waiting).toEqual([launch]);
      yield* server.answer({ kind: "accept", body: launchLink("report", "b") });
      expect((yield* showing(registry, model, "sha256:2")).url).toContain("#key=b");
    }),
  );

  it.effect("a newer revision discards a stalled frame at once and its late announcement", () =>
    Effect.gen(function* () {
      const { server, registry, preview, first } = yield* opened;
      yield* publish(server, "c-2", view({ revision: "sha256:2", etag: "e2" }));
      yield* server.answer({ kind: "accept", body: launchLink("report", "b") });
      const stalled = yield* showing(registry, preview, "sha256:2");
      yield* TestClock.adjust("5 seconds");
      yield* publish(server, "c-3", view({ revision: "sha256:3", etag: "e3" }));
      const latest = yield* server.received(({ ifMatch }) => ifMatch === "e3");
      expect(Preview.frames(registry.get(preview.model))).toEqual([first]);
      preview.shown(stalled.key);
      expect(registry.get(preview.model).shown).toEqual(first);
      expect(latest).toMatchObject({ operation: "view.launch" });
      yield* server.answer({ kind: "accept", body: launchLink("report", "c") });
      const next = yield* announce(registry, preview, "sha256:3");
      yield* TestClock.adjust("15 seconds");
      expect(registry.get(preview.model)).toMatchObject({ shown: next, phase: { kind: "idle" } });
    }),
  );

  it.effect("a publication back at the shown revision keeps the page without a launch", () =>
    Effect.gen(function* () {
      const { server, registry, preview, first } = yield* opened;
      yield* publish(server, "c-2", view({ revision: "sha256:2" }));
      yield* server.answer({ kind: "accept", body: launchLink("report", "b") });
      yield* showing(registry, preview, "sha256:2");
      yield* publish(server, "c-3", view({ revision: "sha256:1" }));
      yield* TestClock.adjust("1 minute");
      expect(yield* server.waiting).toEqual([]);
      expect(registry.get(preview.model)).toMatchObject({ shown: first, phase: { kind: "idle" } });
      expect(Preview.frames(registry.get(preview.model))).toEqual([first]);
    }),
  );

  it.effect("launches again when the view's etag moves under a launch at the same revision", () =>
    Effect.gen(function* () {
      const { server, registry, preview } = yield* opened;
      yield* publish(server, "c-2", view({ revision: "sha256:2", etag: "e2" }));
      yield* server.answer({
        kind: "reject",
        problem: Api.ViewChangedProblem.make({
          view: view({ revision: "sha256:2", etag: "e3" }),
          detail: "View report changed",
        }),
      });
      const repaired = yield* server.answer({ kind: "accept", body: launchLink("report", "b") });
      expect(repaired.ifMatch).toBe("e3");
      yield* announce(registry, preview, "sha256:2");
      expect(registry.get(preview.model).phase).toEqual({ kind: "idle" });
    }),
  );

  it.effect("stops repairing a view whose etag keeps moving", () =>
    Effect.gen(function* () {
      const { server, registry, preview } = yield* opened;
      yield* publish(server, "c-2", view({ revision: "sha256:2", etag: "e2" }));
      for (const etag of ["e3", "e4", "e5"]) {
        yield* server.answer({
          kind: "reject",
          problem: Api.ViewChangedProblem.make({
            view: view({ revision: "sha256:2", etag }),
            detail: "View report changed",
          }),
        });
      }
      yield* until(registry, preview, (model) => model.phase.kind === "failed");
      expect(yield* server.waiting).toEqual([]);
      expect(registry.get(preview.model).phase).toEqual({
        kind: "failed",
        message: "View report changed",
      });
    }),
  );

  it.effect("a conflict naming another revision waits for the stream within the deadline", () =>
    Effect.gen(function* () {
      const { server, registry, preview, first } = yield* opened;
      yield* publish(server, "c-2", view({ revision: "sha256:2", etag: "e2" }));
      yield* server.answer({
        kind: "reject",
        problem: Api.ViewChangedProblem.make({
          view: view({ revision: "sha256:3", etag: "e3" }),
          detail: "View report changed",
        }),
      });
      yield* TestClock.adjust("14 seconds");
      expect(registry.get(preview.model).phase).toEqual({ kind: "launching" });
      yield* TestClock.adjust("1 second");
      expect(registry.get(preview.model)).toMatchObject({
        shown: first,
        phase: {
          kind: "failed",
          message: "Studio did not return a launch link. Retry the preview.",
        },
      });
    }),
  );

  it.effect("a conflict for a removed view waits for the stream to remove it", () =>
    Effect.gen(function* () {
      const { server, registry, preview } = yield* opened;
      yield* publish(server, "c-2", view({ revision: "sha256:2", etag: "e2" }));
      yield* server.answer({
        kind: "reject",
        problem: Api.ViewChangedProblem.make({ view: null, detail: "View report changed" }),
      });
      yield* server.send({ event: "view.removed", id: "c-3", data: { id: "report" } });
      const removed = yield* until(registry, preview, (model) => model.shown === null);
      expect(removed).toEqual({ ...Preview.initial, next: 2 });
    }),
  );

  it.effect("repeats a launch whose response was lost with a new key", () =>
    Effect.gen(function* () {
      const { server, registry } = yield* workspace([view({ revision: "sha256:1" })]);
      const preview = yield* Preview.make(View.ViewName.make("report"));
      const lost = yield* server.answer({ kind: "drop", body: launchLink("report", "lost") });
      yield* TestClock.adjust("200 millis");
      const again = yield* server.answer({ kind: "accept", body: launchLink("report", "a") });
      expect(again.idempotencyKey).not.toBe(lost.idempotencyKey);
      expect((yield* showing(registry, preview, "sha256:1")).url).toContain("#key=a");
    }),
  );

  it.effect("reports a launch whose responses keep getting lost", () =>
    Effect.gen(function* () {
      const { server, registry } = yield* workspace([view({ revision: "sha256:1" })]);
      const preview = yield* Preview.make(View.ViewName.make("report"));
      for (let attempt = 0; attempt < 5; attempt++) {
        yield* server.answer({ kind: "drop", body: launchLink("report", `lost-${attempt}`) });
        yield* TestClock.adjust(attempt === 4 ? 0 : 200 * 2 ** attempt);
      }
      const failed = yield* until(registry, preview, (model) => model.phase.kind === "failed");
      expect(failed.phase).toEqual({
        kind: "failed",
        message: "Studio could not reach its server.",
      });
      expect(yield* server.waiting).toEqual([]);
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
      const frame = yield* announce(registry, preview, "sha256:1");
      yield* TestClock.adjust("16 seconds");
      expect(registry.get(preview.model)).toMatchObject({ shown: frame, phase: { kind: "idle" } });
    }),
  );

  it.effect("keeps the visible page when a replacement stalls or announces itself late", () =>
    Effect.gen(function* () {
      const { server, registry, preview, first } = yield* opened;
      yield* publish(server, "c-2", view({ revision: "sha256:2" }));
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
      const next = yield* announce(registry, preview, "sha256:2");
      expect(Preview.frames(registry.get(preview.model))).toEqual([next]);
    }),
  );

  it.effect("a workspace stream that reconnects at the same revision keeps the page", () =>
    Effect.gen(function* () {
      const { server, registry, preview, first } = yield* opened;
      yield* server.drop;
      yield* TestClock.adjust("1 second");
      yield* server.connected;
      yield* server.send(...snapshot({ views: [view({ revision: "sha256:1", etag: "e9" })] }));
      yield* TestClock.adjust("1 minute");
      expect(yield* server.waiting).toEqual([]);
      expect(registry.get(preview.model)).toMatchObject({ shown: first, phase: { kind: "idle" } });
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
      yield* publish(server, "c-2", view({ revision: "sha256:1" }));
      yield* server.answer({ kind: "accept", body: launchLink("report", "a") });
      yield* showing(registry, model, "sha256:1");
    }),
  );
});
