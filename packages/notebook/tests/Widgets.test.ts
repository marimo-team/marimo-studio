import type { Scope } from "effect";

import { describe, it, layer } from "@effect/vitest";
import * as Fake from "@marimo-studio/hosts/testing/Fake";
import * as Overlay from "@marimo-studio/protocol/experimental/Widgets";
import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Context, Effect, Fiber, Layer, Logger, PubSub, Queue, Schema, Stream } from "effect";
import { SecureRandom } from "effect/crypto";
import { AtomRegistry } from "effect/reactivity";
import { TestClock } from "effect/testing";
import { assert, expect } from "vite-plus/test";

import * as Notebook from "../src/Notebook.ts";
import * as Widgets from "../src/Widgets.ts";

const notebook = {
  id: "nb-1",
  project_id: "p1",
  path: "report.py",
  name: "report",
  operations: ["runtime.run", "studio.widget.send", "studio.widget.read"],
  modified_at: null,
};

const TIME = "2026-11-23T12:00:00Z";

const runtime = (id: string) => ({
  event: "runtime",
  data: {
    runtime: {
      id,
      notebook_id: "nb-1",
      marimo_version: null,
      created_at: TIME,
      state: { status: "ready" },
    },
  },
});

const ready = (id: string) => ({ event: "ready", id, data: {} });

const record = (operations: ReadonlyArray<string> = notebook.operations) => ({
  event: "notebook",
  data: { notebook: { ...notebook, operations } },
});

const run = (status: "running" | "completed") => ({
  event: "run",
  data: {
    run: {
      id: "run-7",
      notebook_id: "nb-1",
      runtime_id: "rt-1",
      origin: { kind: "runtime" },
      created_at: TIME,
      state:
        status === "running"
          ? { status, started_at: TIME }
          : { status, started_at: TIME, completed_at: TIME, outcome: { kind: "succeeded" } },
    },
  },
});

const widgetMessage = (message: Schema.Json) => ({
  type: "studio.widget-message",
  data: { message },
});

const custom = (id: string, message: Schema.Json) => ({
  event: "custom",
  id,
  data: { custom: widgetMessage(message), time: TIME },
});

/** The widget message that answers the request `requestId`. */
const answer = (id: string, message: Schema.Json, requestId: string) => ({
  event: "custom",
  id,
  data: { custom: widgetMessage(message), request_id: requestId, time: TIME },
});

const update = (count: number) => ({
  op: "model-lifecycle",
  model_id: "m-1",
  message: { method: "update", state: { count }, buffer_paths: [], buffers: [] },
});

const state = (runtimeId: string, slider: number) => ({
  runtime_id: runtimeId,
  values: { "Xref-0": slider },
  models: [],
});

const decodeState = Schema.decodeUnknownSync(Overlay.WidgetState);

const LIMIT = Widgets.REPLAY_LIMIT;
const decodeRuntimeId = Schema.decodeUnknownSync(S.RuntimeId);

const synced = (runtimeId: string, slider: number) =>
  Widgets.Event.Synced({ state: decodeState(state(runtimeId, slider)) });

const message = (runtimeId: string, body: Schema.Json, requestId: string | null = null) =>
  Widgets.Event.Message({ runtimeId: decodeRuntimeId(runtimeId), requestId, message: body });

/** `widgets` over the fake host, with the notebook they follow. */
const fresh = (widgets = Widgets.layer()) =>
  widgets.pipe(
    Layer.provideMerge(Notebook.layer),
    Layer.provideMerge(Fake.layer(notebook)),
    Layer.provide(Layer.merge(AtomRegistry.layer, SecureRandom.layerWebCrypto)),
  );

const updates = (widgets: Widgets.Interface) =>
  widgets.messages.pipe(
    Stream.filter((event) => event._tag !== "Access" && event._tag !== "Reset"),
    Stream.toQueue({ capacity: "unbounded" }),
  );

/** Subscribe, connect, and answer the first read with `state("rt-1", 55)`. */
const hydrate = (operations?: ReadonlyArray<string>) =>
  Effect.gen(function* () {
    const widgets = yield* Widgets.Service;
    const host = yield* Fake.Service;
    const events = yield* updates(widgets);
    yield* host.connected;
    yield* host.send(record(operations), runtime("rt-1"), ready("1"));
    const read = yield* host.widgetRead;
    yield* read.reply({ kind: "state", state: state("rt-1", 55) });
    expect(yield* Queue.take(events)).toStrictEqual(synced("rt-1", 55));
    return { widgets, host, events };
  });
const hydrated = hydrate();

it.effect("logs the first of the reads that fail in a row", () => {
  const logged: Array<unknown> = [];
  const logger = Logger.make(({ message }) => void logged.push(message));
  const problem = Problems.InternalProblem.make({ detail: "The replay is too large." });
  return Effect.gen(function* () {
    const { widgets, host, events } = yield* hydrated;
    const read = Effect.flatMap(host.widgetRead, ({ reply }) =>
      Effect.andThen(reply({ kind: "reject", problem }), TestClock.adjust("1 second")),
    );
    yield* widgets.refresh;
    yield* Effect.andThen(read, read);
    yield* Effect.flatMap(host.widgetRead, ({ reply }) =>
      reply({ kind: "state", state: state("rt-1", 60) }),
    );
    yield* Queue.take(events);
    expect(logged).toEqual([[expect.stringContaining("could not read"), problem]]);

    yield* widgets.refresh;
    yield* read;
    expect(logged).toHaveLength(2);
  }).pipe(Effect.provide(fresh().pipe(Layer.provide(Logger.layer([logger])))));
});

layer(fresh(), { buildPerTest: true })("Widgets.layer with both widget operations", (it) => {
  it.effect("publishes the read, then messages in the order the stream delivers them", () =>
    Effect.gen(function* () {
      const widgets = yield* Widgets.Service;
      const host = yield* Fake.Service;
      const events = yield* updates(widgets);
      yield* host.connected;
      yield* host.send(record(), runtime("rt-1"), ready("1"));
      const read = yield* host.widgetRead;
      yield* host.send(custom("2", update(4)));
      yield* read.reply({ kind: "state", state: state("rt-1", 55) });
      yield* host.send(custom("3", update(5)));

      expect(yield* Queue.takeN(events, 3)).toStrictEqual([
        synced("rt-1", 55),
        message("rt-1", update(4)),
        message("rt-1", update(5)),
      ]);
    }),
  );

  it.effect("drops a message that arrived before the read was sent", () =>
    Effect.gen(function* () {
      const widgets = yield* Widgets.Service;
      const host = yield* Fake.Service;
      const events = yield* updates(widgets);
      yield* host.connected;
      yield* host.send(record(), runtime("rt-1"), custom("1", update(2)), ready("2"));
      const read = yield* host.widgetRead;
      yield* read.reply({ kind: "state", state: state("rt-1", 55) });
      yield* host.send(custom("3", update(4)));

      expect(yield* Queue.takeN(events, 2)).toStrictEqual([
        synced("rt-1", 55),
        message("rt-1", update(4)),
      ]);
    }),
  );

  it.effect("starts a later subscriber from the read and the messages since", () =>
    Effect.gen(function* () {
      const { widgets, host, events } = yield* hydrated;
      yield* host.send(custom("2", update(4)));
      yield* Queue.take(events);
      const late = yield* updates(widgets);

      expect(yield* Queue.takeN(late, 2)).toStrictEqual([
        synced("rt-1", 55),
        message("rt-1", update(4)),
      ]);
    }),
  );

  it.effect("discards the state of a replaced runtime and reads the new one", () =>
    Effect.gen(function* () {
      const { widgets, host, events } = yield* hydrated;
      yield* host.send(custom("2", update(4)));
      yield* Queue.take(events);
      yield* host.send(runtime("rt-2"));
      const read = yield* host.widgetRead;
      yield* read.reply({ kind: "state", state: state("rt-2", 3) });
      expect(yield* Queue.take(events)).toStrictEqual(synced("rt-2", 3));
      const late = yield* updates(widgets);

      expect(yield* Queue.take(late)).toStrictEqual(synced("rt-2", 3));
      expect(yield* Queue.size(late)).toBe(0);
    }),
  );

  it.effect("reads the state again after a stream reset", () =>
    Effect.gen(function* () {
      const { host, events } = yield* hydrated;
      yield* host.send({ event: "reset", data: {} }, record(), runtime("rt-1"), ready("9"));
      const read = yield* host.widgetRead;
      yield* read.reply({ kind: "state", state: state("rt-1", 60) });

      expect(yield* Queue.take(events)).toStrictEqual(synced("rt-1", 60));
    }),
  );

  it.effect("forgets a runtime that the snapshot after a reset no longer lists", () =>
    Effect.gen(function* () {
      const { widgets, host } = yield* hydrated;
      yield* host.send({ event: "reset", data: {} }, record(), ready("9"));
      const late = yield* updates(widgets);
      yield* settle;

      expect(yield* Queue.size(late)).toBe(0);
    }),
  );

  it.effect("forgets a runtime that a snapshot without a cursor no longer lists", () =>
    Effect.gen(function* () {
      const { widgets, host } = yield* hydrated;
      yield* host.send(run("completed"));
      const read = yield* host.widgetRead;
      // The read answers between the reset's snapshot and its `ready`, and
      // the connection ends there, so the next one has no cursor.
      yield* host.send({ event: "reset", data: {} }, record(), runtime("rt-1"));
      yield* settle;
      yield* read.reply({ kind: "state", state: state("rt-1", 60) });
      yield* settle;
      yield* host.drop;
      yield* TestClock.adjust("250 millis");
      expect(yield* host.connected).toBeNull();
      yield* host.send(record(), ready("9"));
      const late = yield* updates(widgets);
      yield* settle;

      expect(yield* Queue.size(late)).toBe(0);
    }),
  );

  it.effect("reads the state again after the stream reconnects", () =>
    Effect.gen(function* () {
      const { host, events } = yield* hydrated;
      yield* host.drop;
      yield* TestClock.adjust("250 millis");
      expect(yield* host.connected).toBe("1");
      yield* host.send(ready("2"));
      const read = yield* host.widgetRead;
      yield* read.reply({ kind: "state", state: state("rt-1", 60) });

      expect(yield* Queue.take(events)).toStrictEqual(synced("rt-1", 60));
    }),
  );

  it.effect("suspends sends until replay reaches ready and retires the previous writer", () =>
    Effect.gen(function* () {
      const { widgets, host } = yield* hydrated;
      const applied = yield* (yield* Notebook.Service).subscribe;
      const access = yield* widgets.messages.pipe(
        Stream.filter((event) => event._tag === "Access"),
        Stream.toQueue({ capacity: "unbounded" }),
      );
      const previous = yield* Queue.take(access);
      const request = { kind: "set_values", values: { "Xref-0": 56 } } as const;
      const retrying = yield* Effect.forkChild(Effect.flip(widgets.send(request, "retrying")));
      expect((yield* host.answer({ kind: "drop" })).idempotencyKey).toBe("retrying");
      const queued = yield* Effect.forkChild(Effect.flip(widgets.send(request, "queued")));

      yield* host.drop;
      yield* settle;
      expect(yield* Queue.poll(access)).toMatchObject({
        value: Widgets.Event.Access({ writes: null }),
      });
      expect(yield* Effect.flip(widgets.send(request, "disconnected"))).toMatchObject({
        reason: "unavailable",
      });
      expect(yield* Fiber.join(retrying)).toMatchObject({ reason: "unavailable" });
      expect(yield* Fiber.join(queued)).toMatchObject({ reason: "unavailable" });

      yield* TestClock.adjust("250 millis");
      expect(yield* host.connected).toBe("1");
      yield* host.send(runtime("rt-2"));
      expect(yield* PubSub.take(applied)).toMatchObject({
        kind: "event",
        ready: false,
        event: { event: "runtime" },
      });
      expect(yield* Effect.flip(widgets.send(request, "replay"))).toMatchObject({
        reason: "unavailable",
      });
      expect(yield* Queue.size(access)).toBe(0);

      yield* host.send(ready("2"));
      expect(yield* Queue.take(access)).toEqual(
        Widgets.Event.Access({ writes: { controls: null } }),
      );
      expect(yield* Effect.flip(widgets.send(request, "previous", previous.writes))).toMatchObject({
        reason: "unavailable",
      });
      const sent = yield* Effect.forkChild(widgets.send(request, "current"));
      expect((yield* host.answer({ kind: "accept" })).idempotencyKey).toBe("current");
      yield* Fiber.join(sent);
    }),
  );

  it.effect("reads the state again when a run with origin runtime completes", () =>
    Effect.gen(function* () {
      const { host, events } = yield* hydrated;
      yield* host.send(run("running"), run("completed"));
      const read = yield* host.widgetRead;
      yield* read.reply({ kind: "state", state: state("rt-1", 70) });

      expect(yield* Queue.take(events)).toStrictEqual(synced("rt-1", 70));
    }),
  );

  it.effect("sets controls by variable once it may send, then reads the state again", () =>
    Effect.gen(function* () {
      const { widgets, host, events } = yield* hydrated;
      const sent = yield* Effect.forkChild(widgets.set({ total: 60 }));
      expect(yield* host.answer({ kind: "accept" })).toMatchObject({
        payload: { kind: "set_controls", controls: { total: 60 } },
      });
      yield* Fiber.join(sent);

      const read = yield* host.widgetRead;
      yield* read.reply({ kind: "state", state: state("rt-1", 60) });
      expect(yield* Queue.take(events)).toStrictEqual(synced("rt-1", 60));
    }),
  );

  it.effect("reads the state again when a renderer asks", () =>
    Effect.gen(function* () {
      const { widgets, host, events } = yield* hydrated;
      yield* widgets.refresh;
      const read = yield* host.widgetRead;
      yield* read.reply({ kind: "state", state: state("rt-1", 60) });

      expect(yield* Queue.take(events)).toStrictEqual(synced("rt-1", 60));
    }),
  );

  it.effect("delivers an invoke's result under its key while a read is outstanding", () =>
    Effect.gen(function* () {
      const { widgets, host, events } = yield* hydrated;
      const invoke = { kind: "invoke", namespace: "Hstk-0", name: "search", args: {} } as const;
      const sent = yield* Effect.forkChild(widgets.send(invoke, "call-1"));
      const command = yield* host.answer({ kind: "accept" });
      yield* Fiber.join(sent);
      yield* host.send(run("completed"));
      yield* host.widgetRead;
      const result = { op: "function-call-result", function_call_id: "call-1", found: true };
      yield* host.send(answer("2", result, "call-1"));

      expect(command).toStrictEqual({
        operation: "studio.widget.send",
        idempotencyKey: "call-1",
        payload: invoke,
      });
      expect(yield* Queue.take(events)).toStrictEqual(message("rt-1", result, "call-1"));
    }),
  );

  it.effect("retries an uncertain send with the same key", () =>
    Effect.gen(function* () {
      const { widgets, host } = yield* hydrated;
      const request = { kind: "set_values", values: { "Xref-0": 56 } } as const;
      const sent = yield* Effect.forkChild(widgets.send(request, "key-1"));
      const first = yield* host.answer({ kind: "drop" });
      yield* TestClock.adjust("250 millis");
      const second = yield* host.answer({ kind: "accept" });
      yield* Fiber.join(sent);

      expect([first.idempotencyKey, second.idempotencyKey]).toStrictEqual(["key-1", "key-1"]);
    }),
  );

  it.effect("fails a rejected send with the host's problem", () =>
    Effect.gen(function* () {
      const { widgets, host } = yield* hydrated;
      const request = { kind: "set_values", values: { "Xref-0": 56 } } as const;
      const sent = yield* Effect.forkChild(Effect.flip(widgets.send(request, "key-1")));
      yield* host.answer({ kind: "reject", problem: Problems.ConflictProblem.make() });

      expect(yield* Fiber.join(sent)).toBeInstanceOf(Problems.ConflictProblem);
    }),
  );
});

describe("Widgets.layer", () => {
  it.effect("hydrates when it subscribes partway through the notebook snapshot", () =>
    Effect.gen(function* () {
      const connected = yield* Layer.build(
        Notebook.layer.pipe(
          Layer.provideMerge(Fake.layer(notebook)),
          Layer.provideMerge(Layer.merge(AtomRegistry.layer, SecureRandom.layerWebCrypto)),
        ),
      );
      const host = Context.get(connected, Fake.Service);
      const applied = yield* Context.get(connected, Notebook.Service).subscribe;
      yield* host.connected;
      yield* host.send(record(), runtime("rt-1"));
      yield* PubSub.take(applied).pipe(
        Effect.repeat({ until: (item) => item.kind === "event" && item.event.event === "runtime" }),
      );

      const layer = yield* Layer.build(
        Widgets.layer().pipe(Layer.provide(Layer.succeedContext(connected))),
      );
      const widgets = Context.get(layer, Widgets.Service);
      yield* host.send(ready("1"));
      yield* (yield* host.widgetRead).reply({ kind: "state", state: state("rt-1", 55) });
      expect(
        yield* Stream.runHead(widgets.messages.pipe(Stream.filter((e) => e._tag === "Synced"))),
      ).toMatchObject({ value: synced("rt-1", 55) });
    }),
  );

  it.effect("follows widget permissions independently for each notebook source", () =>
    Effect.gen(function* () {
      const primary = yield* Layer.build(fresh());
      const secondary = yield* Layer.build(fresh());
      const first = Context.get(primary, Fake.Service);
      const second = Context.get(secondary, Fake.Service);
      const firstWidgets = Context.get(primary, Widgets.Service);
      const secondWidgets = Context.get(secondary, Widgets.Service);
      const firstEvents = yield* firstWidgets.messages.pipe(
        Stream.toQueue({ capacity: "unbounded" }),
      );
      yield* first.connected;
      yield* second.connected;
      yield* first.send(record(["studio.widget.read"]), runtime("rt-1"), ready("1"));
      yield* second.send(record(), runtime("rt-1"), ready("1"));
      yield* (yield* first.widgetRead).reply({ kind: "state", state: state("rt-1", 55) });
      yield* (yield* second.widgetRead).reply({ kind: "state", state: state("rt-1", 60) });
      yield* Queue.takeN(firstEvents, 2);

      const request = { kind: "set_values", values: { "Xref-0": 56 } } as const;
      expect(yield* Effect.flip(firstWidgets.send(request, "read-only"))).toMatchObject({
        reason: "unavailable",
      });
      yield* first.send(record());
      expect(yield* Queue.take(firstEvents)).toStrictEqual(
        Widgets.Event.Access({ writes: { controls: null } }),
      );
      const sent = yield* Effect.forkChild(secondWidgets.send(request, "second-source"));
      expect((yield* second.answer({ kind: "accept" })).idempotencyKey).toBe("second-source");
      yield* Fiber.join(sent);
    }),
  );

  it.effect("discards a revoked read and hydrates when the notebook restores it", () =>
    Effect.gen(function* () {
      const { widgets, host } = yield* hydrated;
      const events = yield* widgets.messages.pipe(Stream.toQueue({ capacity: "unbounded" }));
      expect(yield* Queue.takeN(events, 2)).toStrictEqual([
        Widgets.Event.Access({ writes: { controls: null } }),
        synced("rt-1", 55),
      ]);
      yield* host.send(run("completed"));
      const revoked = yield* host.widgetRead;
      yield* host.send(record(["studio.widget.send"]));
      expect(yield* Queue.takeN(events, 2)).toStrictEqual([
        Widgets.Event.Reset(),
        Widgets.Event.Access({ writes: null }),
      ]);

      yield* host.send(custom("2", update(4)), record());
      const restored = yield* host.widgetRead;
      yield* revoked.reply({ kind: "state", state: state("rt-1", 60) });
      yield* restored.reply({ kind: "state", state: state("rt-1", 65) });

      expect(yield* Queue.takeN(events, 2)).toStrictEqual([
        Widgets.Event.Access({ writes: { controls: null } }),
        synced("rt-1", 65),
      ]);
    }).pipe(Effect.provide(fresh())),
  );

  it.effect("cancels both an uncertain retry and a queued send when write access ends", () =>
    Effect.gen(function* () {
      const { widgets, host } = yield* hydrated;
      const events = yield* widgets.messages.pipe(Stream.toQueue({ capacity: "unbounded" }));
      const [previous] = yield* Queue.takeN(events, 2);
      const request = { kind: "set_values", values: { "Xref-0": 56 } } as const;
      const first = yield* Effect.forkChild(Effect.flip(widgets.send(request, "first")));
      expect((yield* host.answer({ kind: "drop" })).idempotencyKey).toBe("first");
      const queued = yield* Effect.forkChild(Effect.flip(widgets.send(request, "queued")));

      yield* host.send(record(["studio.widget.read"]));
      expect(yield* Queue.take(events)).toStrictEqual(Widgets.Event.Access({ writes: null }));
      expect(yield* Fiber.join(first)).toMatchObject({ reason: "unavailable" });
      expect(yield* Fiber.join(queued)).toMatchObject({ reason: "unavailable" });

      yield* host.send(record());
      expect(yield* Queue.take(events)).toStrictEqual(
        Widgets.Event.Access({ writes: { controls: null } }),
      );
      assert(previous?._tag === "Access");
      expect(
        yield* Effect.flip(widgets.send(request, "old-access", previous.writes)),
      ).toMatchObject({
        reason: "unavailable",
      });
      yield* TestClock.adjust("1 second");
      const replacement = yield* Effect.forkChild(widgets.send(request, "replacement"));
      expect((yield* host.answer({ kind: "accept" })).idempotencyKey).toBe("replacement");
      yield* Fiber.join(replacement);
    }).pipe(Effect.provide(fresh())),
  );

  it.effect("refreshes the recorded control ids after a reset with the same runtime id", () => {
    const controls = new Set(["Xref-0"]);
    return Effect.gen(function* () {
      const { widgets, host } = yield* hydrated;
      const events = yield* widgets.messages.pipe(Stream.toQueue({ capacity: "unbounded" }));
      yield* Queue.takeN(events, 2);
      yield* host.send(run("completed"));
      const previous = yield* host.widgetRead;

      controls.clear();
      controls.add("Other-0");
      yield* host.send({ event: "reset", data: {} }, record(), runtime("rt-1"), ready("9"));
      const current = yield* host.widgetRead;
      yield* previous.reply({ kind: "state", state: state("rt-1", 60) });
      yield* current.reply({ kind: "state", state: state("rt-1", 65) });
      expect(yield* Queue.takeN(events, 4)).toStrictEqual([
        Widgets.Event.Access({ writes: null }),
        Widgets.Event.Reset(),
        Widgets.Event.Access({ writes: { controls: new Set(["Other-0"]) } }),
        synced("rt-1", 65),
      ]);
    }).pipe(Effect.provide(fresh(Widgets.layer(controls))));
  });

  it.effect("follows the widget state of a notebook that permits only studio.widget.read", () =>
    Effect.gen(function* () {
      const { widgets } = yield* hydrate(["studio.widget.read"]);
      const sent = yield* Effect.flip(
        widgets.send({ kind: "set_values", values: { "Xref-0": 56 } }, "key-1"),
      );

      expect(yield* Stream.runHead(widgets.messages)).toMatchObject({
        value: Widgets.Event.Access({ writes: null }),
      });
      expect(sent).toMatchObject({ _tag: "WidgetsError", reason: "unavailable" });
    }).pipe(Effect.provide(fresh())),
  );

  it.effect("sends values to the controls it is limited to and refuses the rest", () =>
    Effect.gen(function* () {
      const { widgets } = yield* hydrated;
      const host = yield* Fake.Service;
      const refused = yield* Effect.flip(
        widgets.send({ kind: "set_values", values: { "Other-0": 1 } }, "key-1"),
      );
      const sent = yield* Effect.forkChild(
        widgets.send({ kind: "set_values", values: { "Xref-0": 56 } }, "key-2"),
      );
      const accepted = yield* host.answer({ kind: "accept" });
      yield* Fiber.join(sent);

      expect(yield* Stream.runHead(widgets.messages)).toMatchObject({
        value: Widgets.Event.Access({ writes: { controls: new Set(["Xref-0"]) } }),
      });
      expect(refused).toMatchObject({ _tag: "WidgetsError", reason: "unavailable" });
      expect(accepted.idempotencyKey).toBe("key-2");
    }).pipe(Effect.provide(fresh(Widgets.layer(new Set(["Xref-0"]))))),
  );

  it.effect("serves a notebook without studio.widget.read with controls unavailable", () =>
    Effect.gen(function* () {
      const widgets = yield* Widgets.Service;
      const host = yield* Fake.Service;
      yield* host.connected;
      yield* host.send(record(["studio.widget.send"]), runtime("rt-1"), ready("1"));
      yield* settle;
      const sent = yield* Effect.flip(
        widgets.send({ kind: "set_values", values: { "Xref-0": 55 } }, "key-1"),
      );

      expect(yield* Stream.runHead(widgets.messages)).toMatchObject({
        value: Widgets.Event.Access({ writes: null }),
      });
      expect(sent).toMatchObject({ _tag: "WidgetsError", reason: "unavailable" });
      yield* host.send(record());
      const read = yield* host.widgetRead;
      yield* read.reply({ kind: "state", state: state("rt-1", 55) });
      expect(
        yield* Stream.runHead(widgets.messages.pipe(Stream.filter((e) => e._tag === "Synced"))),
      ).toMatchObject({ value: synced("rt-1", 55) });
    }).pipe(Effect.provide(fresh())),
  );
});

layer(Widgets.unavailable)("Widgets.unavailable", (it) => {
  it.effect("reports that requests cannot reach a runtime", () =>
    Effect.gen(function* () {
      const widgets = yield* Widgets.Service;
      expect(yield* Stream.runHead(widgets.messages)).toMatchObject({
        value: Widgets.Event.Access({ writes: null }),
      });
    }),
  );

  it.effect("fails every send with the unavailable error", () =>
    Effect.gen(function* () {
      const widgets = yield* Widgets.Service;
      const error = yield* Effect.flip(
        widgets.send({ kind: "set_values", values: { "Xref-0": 55 } }, "key-1"),
      );

      expect(error).toStrictEqual(
        Widgets.WidgetsError.make({
          reason: "unavailable",
          message: "Controls are not available on this page.",
        }),
      );
    }),
  );

  it.effect("reports unavailable access and ends", () =>
    Effect.gen(function* () {
      const widgets = yield* Widgets.Service;

      expect(yield* Stream.runCollect(widgets.messages)).toStrictEqual([
        Widgets.Event.Access({ writes: null }),
      ]);
    }),
  );
});

/**
 * The host's side of the widget stream, from a hydrated page: the host
 * replaces its runtime, which the stream reports at once or later, the
 * stream reports `ready`, completed runs, and widget messages, it resets
 * with a snapshot that lists the runtime or, as when the runtime stopped
 * while the page was away, lists none, and a `Tick`
 * lets time pass, so reads waiting to retry are sent, and answers every read
 * with the state while the host is up, with a failure while it is down, and
 * with a refusal while it turns the page away. Another page subscribes at
 * any point.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Replace", { reported: Schema.Boolean }),
  Schema.TaggedStruct("Ready", {}),
  Schema.TaggedStruct("Reset", { listed: Schema.Boolean }),
  Schema.TaggedStruct("Run", {}),
  Schema.TaggedStruct("Burst", {
    count: Schema.Int.check(Schema.isBetween({ minimum: 1, maximum: LIMIT + 16 })),
  }),
  Schema.TaggedStruct("Tick", { host: Schema.Literals(["up", "down", "refusing"]) }),
  Schema.TaggedStruct("Subscribe", {}),
]);
type Command = typeof Command.Type;

/**
 * Let every fiber that the last step woke run until it waits again. The fake
 * host answers in memory, so each hop of a request or an event costs one
 * turn of the event loop.
 */
const settle = Effect.callback<void>((resume) => {
  const turn = setImmediate(() => resume(Effect.void));
  return Effect.sync(() => clearImmediate(turn));
}).pipe(Effect.repeat({ times: 50 }));

/** Run `commands` from a hydrated page, then quiet the host. Returns whether the contract held. */
const model = (commands: ReadonlyArray<Command>) =>
  Effect.gen(function* () {
    const reads: Array<Fake.WidgetRead> = [];
    let issued = 0;
    const { widgets, host } = yield* hydrated;
    yield* Effect.forkChild(
      Effect.forever(
        Effect.flatMap(host.widgetRead, (read) =>
          Effect.sync(() => {
            issued += 1;
            reads.push(read);
          }),
        ),
      ),
    );
    let runtimes = 1;
    let reported = "rt-1";
    let sent = 0;
    let cursor = 1;
    // Whether a subscriber started from the state of a runtime the stream no longer reports.
    let stale = false;
    const current = () => `rt-${runtimes}`;
    const id = () => `${(cursor += 1)}`;
    const report = Effect.suspend(() => {
      reported = current();
      return host.send(runtime(reported));
    });
    const answer = (host: "up" | "down" | "refusing") =>
      Effect.forEach(
        reads.splice(0),
        (read) =>
          read.reply(
            host === "up"
              ? { kind: "state", state: state(current(), runtimes) }
              : {
                  kind: "reject",
                  problem:
                    host === "down"
                      ? Problems.InternalProblem.make()
                      : Problems.ForbiddenProblem.make(),
                },
          ),
        { concurrency: 1 },
      );
    const step = (command: Command): Effect.Effect<void, never, Scope.Scope> =>
      Effect.gen(function* () {
        switch (command._tag) {
          case "Replace":
            runtimes += 1;
            return command.reported ? yield* report : undefined;
          case "Ready":
            return yield* host.send(ready(id()));
          case "Reset":
            reported = command.listed ? current() : "";
            return yield* host.send(
              { event: "reset", data: {} },
              record(),
              ...(command.listed ? [runtime(current())] : []),
              ready(id()),
            );
          case "Run":
            return yield* host.send(run("completed"));
          case "Burst":
            return yield* host.send(
              ...Array.from({ length: command.count }, () => custom(id(), update((sent += 1)))),
            );
          case "Tick":
            for (let pass = 0; pass < 6; pass += 1) {
              yield* settle;
              yield* answer(command.host);
              // A host turning the page away answers each read at once.
              for (let turn = 0; command.host === "refusing" && turn < 40; turn += 1) {
                yield* settle;
                if (reads.length === 0) {
                  break;
                }
                yield* answer(command.host);
              }
              // The client drops a stream that is silent for 45 seconds, and
              // the fake writes no heartbeat comments, so a running run's
              // record stands in for one.
              yield* host.send(run("running"));
              yield* TestClock.adjust("5 seconds");
            }
            return yield* settle;
          case "Subscribe": {
            const queue = yield* updates(widgets);
            yield* settle;
            const [opening] = yield* Queue.clear(queue);
            if (opening?._tag === "Synced" && opening.state.runtime_id !== reported) {
              stale = true;
            }
            return;
          }
        }
      });
    let busiest = 0;
    for (const command of commands) {
      const before = issued;
      yield* step(command);
      yield* settle;
      busiest = Math.max(busiest, issued - before);
    }
    // Quiet: the host is up, the stream has reported its runtime and a
    // completed run, and every read on its way or waiting to retry is
    // answered.
    if (reported !== current()) {
      yield* report;
    }
    yield* step({ _tag: "Run" });
    yield* step({ _tag: "Tick", host: "up" });
    const late = yield* updates(widgets);
    yield* settle;
    const replay = yield* Queue.clear(late);
    yield* step({ _tag: "Burst", count: 1 });
    yield* settle;
    const after = yield* Queue.clear(late);
    const first = replay[0];
    // Each pass of a `Tick` answers the reads on their way, so a page that
    // retries on its schedule sends a few reads in one step, never a loop.
    return (
      !stale &&
      busiest <= 12 &&
      first?._tag === "Synced" &&
      first.state.runtime_id === current() &&
      replay.length - 1 <= LIMIT &&
      after.length === 1 &&
      after[0]?._tag === "Message" &&
      JSON.stringify(after[0].message) === JSON.stringify(update(sent))
    );
  });

describe("widget stream model", () => {
  /** Run `commands` on a fresh page and host, each with its own clock. */
  const holds = (commands: ReadonlyArray<Command>) =>
    model(commands).pipe(
      Effect.scoped,
      Effect.provide(fresh().pipe(Layer.provideMerge(TestClock.layer()))),
    );

  it.effect("a refused read with a full replay waits for the stream instead of reading again", () =>
    Effect.gen(function* () {
      const held = yield* holds([
        { _tag: "Tick", host: "up" },
        { _tag: "Burst", count: LIMIT + 4 },
        { _tag: "Tick", host: "refusing" },
      ]);
      expect(held).toBe(true);
    }),
  );

  it.effect.prop(
    "a new subscriber starts from the reported runtime, and once quiet from a read of the current one and a bounded replay",
    [Schema.Array(Command).check(Schema.isMaxLength(10))],
    ([commands]) => holds(commands),
    { arbitrary: { runs: 40 } },
  );
});
