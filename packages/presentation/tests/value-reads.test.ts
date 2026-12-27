import { assert, describe, it, layer } from "@effect/vitest";
import * as Notebook from "@marimo-studio/notebook/Notebook";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Context, Deferred, Effect, Exit, Fiber, Layer, Queue, Schema, Scope } from "effect";
import { AsyncResult, Atom } from "effect/reactivity";

import type { Decoded } from "../src/values/Decode.ts";
import type { Key } from "../src/values/Target.ts";

import { drive } from "../src/values/Driver.ts";
import * as Lifecycle from "../src/values/Lifecycle.ts";
import * as Reads from "../src/values/Reads.ts";
import { sameKey } from "../src/values/Target.ts";

/** One request the notebook received, answered when the test completes `value`. */
interface Fetch {
  readonly request: Notebook.ValueRead;
  readonly value: Deferred.Deferred<Notebook.Value>;
  interrupted: boolean;
  answered: boolean;
}

/** The requests the notebook received: each one as it arrives, and every one so far. */
class Fetches extends Context.Service<
  Fetches,
  { readonly next: Queue.Queue<Fetch>; readonly all: Array<Fetch> }
>()("@marimo-studio/presentation/tests/value-reads.test/Fetches") {}

const unused = Effect.die("The reads use readValue alone.");

/** A notebook whose value reads wait for the test, and the reads over it. */
const reads = Layer.effectContext(
  Effect.gen(function* () {
    const next = yield* Queue.unbounded<Fetch>();
    const all: Array<Fetch> = [];
    const notebook = Notebook.Service.of({
      state: Atom.make(AsyncResult.initial()),
      run: () => unused,
      interrupt: () => unused,
      cancel: () => unused,
      startRuntime: () => unused,
      readLens: unused,
      subscribe: unused,
      readValue: (request) =>
        Effect.gen(function* () {
          const fetch: Fetch = {
            request,
            value: yield* Deferred.make<Notebook.Value>(),
            interrupted: false,
            answered: false,
          };
          all.push(fetch);
          yield* Queue.offer(next, fetch);
          return yield* Deferred.await(fetch.value).pipe(
            Effect.onInterrupt(() => Effect.sync(() => (fetch.interrupted = true))),
          );
        }),
    });
    const services = yield* Layer.build(
      Reads.layer.pipe(Layer.provide(Layer.succeed(Notebook.Service, notebook))),
    );
    return services.pipe(Context.add(Fetches, Fetches.of({ next, all })));
  }),
);

const keyOf = (update: number): Key => ({
  variableId: S.ItemId.make("v1"),
  executionId: "e1",
  update,
});

const decodeRevision = Schema.decodeUnknownSync(S.Revision);

/** A JSON value of variable `v1` at `update`. */
const json = (data: string, update = 0): Notebook.Value => ({
  variableId: S.ItemId.make("v1"),
  revision: decodeRevision({ execution_id: "e1", update }),
  accepted: "application/json",
  content: { kind: "media", media: { mimetype: "application/json", data } },
});

const read = (): Reads.Read => ({
  key: keyOf(0),
  name: "metrics.total",
  accept: ["application/json"],
  limit: 1000,
});

/** Hold `read` in a scope of its own until the returned effect closes it. */
const hold = Effect.fnUntraced(function* (value: Reads.Read) {
  const scope = yield* Scope.make();
  const fiber = yield* Effect.forkChild(
    (yield* Reads.Service).value(value).pipe(Scope.provide(scope)),
  );
  return { answer: Fiber.join(fiber), release: Scope.close(scope, Exit.void) };
});

layer(reads, { buildPerTest: true })("shared reads", (it) => {
  it.effect("holders of the same read share one request and its answer", () =>
    Effect.gen(function* () {
      const fetches = yield* Fetches;
      const first = yield* hold(read());
      const second = yield* hold(read());
      yield* Deferred.succeed((yield* Queue.take(fetches.next)).value, json("42"));

      const answers = [yield* first.answer, yield* second.answer];

      assert.deepStrictEqual(
        answers.map(
          (answer) => answer.ok && answer.payload.codec === "json-v1" && answer.payload.value,
        ),
        [42, 42],
      );
      assert.strictEqual(fetches.all.length, 1);
    }),
  );

  it.effect("a holder that arrives while the answer is held receives it without a request", () =>
    Effect.gen(function* () {
      const fetches = yield* Fetches;
      const first = yield* hold(read());
      yield* Deferred.succeed((yield* Queue.take(fetches.next)).value, json("42"));
      yield* first.answer;

      const later = yield* hold(read());

      assert.isTrue((yield* later.answer).ok);
      assert.strictEqual(fetches.all.length, 1);
    }),
  );

  it.effect("the read stays on its way while one holder remains", () =>
    Effect.gen(function* () {
      const fetches = yield* Fetches;
      const first = yield* hold(read());
      yield* hold(read());
      const fetch = yield* Queue.take(fetches.next);

      yield* first.release;

      assert.isFalse(fetch.interrupted);
    }),
  );

  it.effect("the last holder's release interrupts the read, and the next holder reads again", () =>
    Effect.gen(function* () {
      const fetches = yield* Fetches;
      const first = yield* hold(read());
      const fetch = yield* Queue.take(fetches.next);

      yield* first.release;
      yield* hold(read());
      yield* Queue.take(fetches.next);

      assert.isTrue(fetch.interrupted);
      assert.strictEqual(fetches.all.length, 2);
    }),
  );

  it.effect("pins the request and rejects a success for another variable or revision", () =>
    Effect.gen(function* () {
      const fetches = yield* Fetches;
      for (const reply of [json("43", 1), { ...json("41"), variableId: S.ItemId.make("v2") }]) {
        const holder = yield* hold(read());
        const fetch = yield* Queue.take(fetches.next);
        assert.deepStrictEqual(fetch.request.expected, {
          variableId: S.ItemId.make("v1"),
          revision: { execution_id: "e1", update: 0 },
        });
        yield* Deferred.succeed(fetch.value, reply);
        const answer = yield* holder.answer;
        assert.isFalse(answer.ok);
        if (!answer.ok) {
          assert.strictEqual(answer.failure.code, "value-changed");
        }
        yield* holder.release;
      }
    }),
  );
});

/**
 * Two hosts of one variable, each driving its own lifecycle over the shared
 * reads, and the notebook that answers their reads. The variable changes
 * before the stream announces its record, so an answer can carry another
 * revision than the host observed.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Observe", { host: Schema.Literals([0, 1]) }),
  Schema.TaggedStruct("Change", {}),
  Schema.TaggedStruct("Announce", {}),
  Schema.TaggedStruct("Answer", { behind: Schema.Boolean }),
]);
type Command = typeof Command.Type;

/** Let every fiber the last step woke run until it waits again. */
const settle = Effect.repeat(Effect.yieldNow, { times: 20 });

interface ObservedHost {
  readonly inbox: Queue.Queue<Lifecycle.Message<Decoded>>;
  state: Lifecycle.State;
  shown: Extract<Decoded, { codec: "json-v1" }>["value"];
}

const holds = Effect.fnUntraced(function* (commands: ReadonlyArray<Command>) {
  const service = yield* Reads.Service;
  const fetches = yield* Fetches;
  let changed = 0;
  let announced = 0;
  // The reads each update started.
  const started = new Map<number, number>();
  const hosts = yield* Effect.forEach(
    [0, 1],
    () =>
      Effect.gen(function* () {
        const inbox = yield* Queue.unbounded<Lifecycle.Message<Decoded>>();
        const host: ObservedHost = {
          inbox,
          state: Lifecycle.initial,
          shown: null,
        };
        yield* Effect.forkScoped(
          drive<Decoded>(inbox, {
            fold: (message) => {
              const step = Lifecycle.transition(host.state, message);
              host.state = step.state;
              return step.effects;
            },
            read: (key) =>
              Effect.suspend(() => {
                started.set(key.update, (started.get(key.update) ?? 0) + 1);
                return service.value({
                  key,
                  name: "metrics",
                  accept: ["application/json"],
                  limit: 1000,
                });
              }),
            perform: (effects) =>
              Effect.sync(() => {
                for (const effect of effects) {
                  if (effect._tag === "Show" && effect.payload.codec === "json-v1") {
                    host.shown = effect.payload.value;
                  } else if (effect._tag === "Clear") {
                    host.shown = null;
                  }
                }
              }),
          }),
        );
        return host;
      }),
    { concurrency: 1 },
  );
  const observe = (index: number) =>
    Queue.offer(
      hosts[index].inbox,
      Lifecycle.Message.Observed({
        target: { kind: "bound", key: keyOf(announced), cellId: "c1", freshness: null },
      }),
    );
  const waiting = () => fetches.all.filter((fetch) => !fetch.interrupted && !fetch.answered);
  const answer = (behind: boolean) =>
    Effect.suspend(() => {
      const fetch = waiting()[0];
      if (fetch === undefined) {
        return Effect.void;
      }
      fetch.answered = true;
      const asked = fetch.request.expected?.revision.update ?? 0;
      const update = behind && asked > 0 ? asked - 1 : changed;
      return Deferred.succeed(fetch.value, json(String(update), update));
    });
  const bounded = () => [...started.values()].every((count) => count <= hosts.length);
  const consistent = () =>
    bounded() &&
    hosts.every(
      ({ state, shown }) =>
        (state.shown === null ? shown === null : shown === state.shown.key.update) &&
        (Lifecycle.phase(state) !== "ready" ||
          (state.shown !== null &&
            state.target.kind === "bound" &&
            sameKey(state.shown.key, state.target.key))),
    );

  for (const command of commands) {
    switch (command._tag) {
      case "Observe":
        yield* observe(command.host);
        break;
      case "Change":
        changed += 1;
        break;
      case "Announce":
        announced = changed;
        break;
      case "Answer":
        yield* answer(command.behind);
        break;
    }
    yield* settle;
    if (!consistent()) {
      return false;
    }
  }
  // The stream announces the latest record to both hosts, and the notebook
  // answers every read on its way, until nothing is left to read.
  announced = changed;
  yield* observe(0);
  yield* observe(1);
  yield* settle;
  while (waiting().length > 0) {
    yield* answer(false);
    yield* settle;
  }
  return (
    consistent() && hosts.every(({ state }) => ["ready", "error"].includes(Lifecycle.phase(state)))
  );
});

describe("hosts sharing reads", () => {
  it.effect.prop(
    "each host shows values that match the record it read",
    [Schema.Array(Command).check(Schema.isMaxLength(24))],
    ([commands]) => holds(commands).pipe(Effect.provide(reads), Effect.scoped),
    { arbitrary: { runs: 300, size: 30 } },
  );
});
