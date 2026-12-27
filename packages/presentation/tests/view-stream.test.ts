import { assert, layer } from "@effect/vitest";
import { Effect, Exit, Fiber, ManagedRuntime, Option, Scope, Stream } from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";
import { expect, test } from "vite-plus/test";

import * as RenderRecords from "../src/renders/Records.ts";
import * as Revisions from "../src/Revisions.ts";
import * as ViewStream from "../src/ViewStream.ts";
import * as ViewServer from "./view-server.ts";

const render = JSON.stringify({
  render: { source: "main.typ", state: { status: "rendering" }, bundle: null },
});

const snapshot = [
  `event: view\ndata: ${ViewServer.view("sha256:1")}\n\n`,
  `event: render\ndata: ${render}\n\n`,
  "event: ready\nid: c-1\ndata: {}\n\n",
];

/** Hold the stream in a scope of its own, and wait for records past `ready`. */
const hold = Effect.fnUntraced(function* () {
  const stream = yield* ViewStream.Service;
  const scope = yield* Scope.make();
  const records = yield* stream.acquire.pipe(Scope.provide(scope));
  const ready = AtomRegistry.toStream(yield* AtomRegistry.AtomRegistry, records).pipe(
    Stream.filter(AsyncResult.isSuccess),
    Stream.map((result) => result.value),
    Stream.runHead,
    Effect.map(Option.getOrThrow),
  );
  return { ready, release: Scope.close(scope, Exit.void) };
});

layer(ViewServer.layer, { buildPerTest: true })("the view stream", (it) => {
  it.effect("every holder reads the records of one connection", () =>
    Effect.gen(function* () {
      const server = yield* ViewServer.ViewServer;
      const first = yield* hold();
      const second = yield* hold();
      yield* server.connected;
      yield* server.send(...snapshot);

      const [one, two] = yield* Effect.all([first.ready, second.ready], { concurrency: 1 });

      assert.strictEqual(one.view?.revision, "sha256:1");
      assert.deepStrictEqual([...two.renders.keys()], ["main.typ"]);
      assert.strictEqual(server.opened(), 1);
    }),
  );

  it.effect("a holder that arrives later reads the records the stream already holds", () =>
    Effect.gen(function* () {
      const server = yield* ViewServer.ViewServer;
      const first = yield* hold();
      yield* server.connected;
      yield* server.send(...snapshot);
      yield* first.ready;

      const later = yield* hold();

      assert.deepStrictEqual([...(yield* later.ready).renders.keys()], ["main.typ"]);
      assert.strictEqual(server.opened(), 1);
    }),
  );

  it.effect("the last holder to leave closes the connection, and the next one opens another", () =>
    Effect.gen(function* () {
      const server = yield* ViewServer.ViewServer;
      const first = yield* hold();
      const second = yield* hold();
      yield* server.connected;
      yield* server.send(...snapshot);
      yield* first.ready;

      yield* first.release;
      assert.strictEqual(server.closed(), 0);
      yield* second.release;
      assert.strictEqual(server.closed(), 1);

      yield* hold();
      assert.isNull(yield* server.connected);
      assert.strictEqual(server.opened(), 2);
    }),
  );
});

test("the revision follower and the render hosts of one page share its connection", async () => {
  const runtime = ManagedRuntime.make(ViewServer.layer);
  const server = await runtime.runPromise(ViewServer.ViewServer);
  const root = new URL("http://view.test/report/");
  const reloads: Array<string> = [];
  const follower = runtime.runFork(
    Effect.scoped(
      Effect.andThen(
        Revisions.follow({ loaded: "sha256:1", reload: () => reloads.push("reload") }),
        Effect.never,
      ),
    ),
  );
  const records = RenderRecords.live(root, runtime);
  const shown: Array<RenderRecords.Snapshot> = [];
  const leave = [records.subscribe((next) => shown.push(next)), records.subscribe(() => {})];
  await runtime.runPromise(server.connected);
  await runtime.runPromise(server.send(...snapshot));
  await expect.poll(() => shown.at(-1)?.ready).toBe(true);

  expect([...(shown.at(-1)?.renders.keys() ?? [])]).toEqual(["main.typ"]);
  expect(reloads).toEqual([]);
  expect(server.opened()).toBe(1);
  for (const unsubscribe of leave) {
    unsubscribe();
  }
  await runtime.runPromise(Fiber.interrupt(follower));
  expect(server.closed()).toBe(1);
  await runtime.dispose();
});

test("a page that shows another recorded state follows its renders from the start", async () => {
  let state = "lab:default";
  let change = () => {};
  const runtime = ManagedRuntime.make(
    ViewServer.showing({
      current: Effect.sync(() => [state]),
      changed: Effect.callback<void>((resume) => {
        change = () => resume(Effect.void);
      }),
    }),
  );
  const server = await runtime.runPromise(ViewServer.ViewServer);
  const shown: Array<RenderRecords.Snapshot> = [];
  const leave = RenderRecords.live(new URL("http://view.test/report/"), runtime).subscribe((next) =>
    shown.push(next),
  );
  expect(await runtime.runPromise(server.connected)).toBeNull();
  await runtime.runPromise(server.send(...snapshot));
  await expect.poll(() => shown.at(-1)?.ready).toBe(true);

  state = "lab:high";
  change();

  // A cursor would leave out the records of the state the page shows now.
  expect(await runtime.runPromise(server.connected)).toBeNull();
  expect(server.states()).toEqual([["lab:default"], ["lab:high"]]);
  leave();
  await runtime.dispose();
});
