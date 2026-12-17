import type { Scope } from "effect";

/**
 * The behavior every `Notebook` adapter provides, as a test suite.
 *
 * An adapter's test file supplies a layer that builds the adapter together
 * with an `Upstream`, a host the suite scripts, and calls `contract`. The
 * host's catalog must list `notebook`. The suite provides the layer with an
 * `AtomRegistry`, `SecureRandom`, and `TestClock`, built for each case.
 *
 * ```ts
 * contract("Notebook.layer over the fake host", Notebook.layer.pipe(Layer.provideMerge(host)));
 * ```
 *
 * @module
 */
import * as Vitest from "@effect/vitest";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Context, Effect, Fiber, Layer, Schema, Stream } from "effect";
import { SecureRandom } from "effect/crypto";
import { AsyncResult, Atom, AtomRegistry } from "effect/reactivity";
import { expect } from "vite-plus/test";

import type { Fixture, WireEvent } from "./Stream.ts";

import * as Client from "../Client.ts";
import * as Notebook from "../Notebook.ts";
import * as State from "../State.ts";

/** A command the adapter sent. */
export interface Command {
  readonly operation: string;
  readonly idempotencyKey: string;
}

/**
 * How the host answers a command: `accept` the work, `reject` it with a
 * problem, or `drop`, which accepts the work and loses the response.
 */
export type Reply =
  | { readonly kind: "accept" }
  | { readonly kind: "reject"; readonly problem: typeof Problems.Mutation.Type }
  | { readonly kind: "drop" };

/** A value read the adapter sent, with its query as the host received it. */
export interface ValueRequest {
  readonly name: string;
  readonly accept: string | undefined;
}

/**
 * How the host answers a value read: with embedded `media`, with a handle to
 * `bytes` whose `size` defaults to their length, or with a problem.
 */
export type ValueReply =
  | {
      readonly kind: "media";
      readonly revision: { readonly execution_id: string; readonly update: number };
      readonly accepted: string;
      readonly media: { readonly mimetype: string; readonly data: string };
    }
  | {
      readonly kind: "bytes";
      readonly revision: { readonly execution_id: string; readonly update: number };
      readonly accepted: string;
      readonly mimetype: string;
      readonly bytes: Uint8Array;
      readonly size?: number | undefined;
    }
  | {
      readonly kind: "reject";
      readonly problem: typeof Problems.Common.Type | Problems.ConflictProblem;
    };

export interface UpstreamInterface {
  /** The next notebook stream the adapter opens, with the cursor it resumes from. */
  readonly connected: Effect.Effect<string | null>;
  /** Write events to the newest notebook stream. */
  readonly send: (...events: ReadonlyArray<WireEvent>) => Effect.Effect<void>;
  /** End the newest notebook stream. */
  readonly drop: Effect.Effect<void>;
  /** Answer the next command the adapter sends, and return that command. */
  readonly answer: (reply: Reply) => Effect.Effect<Command>;
  /** Answer the next value read the adapter sends, and return that read. */
  readonly read: (reply: ValueReply) => Effect.Effect<ValueRequest>;
}

export class Upstream extends Context.Service<Upstream, UpstreamInterface>()(
  "@marimo-studio/notebook/testing/Contract/Upstream",
) {}

const operations = [
  "runtime.start",
  "runtime.run",
  "runtime.interrupt",
  "runtime.cancel",
  "studio.value.read",
] as const;

/** The notebook the upstream's catalog lists. */
export const notebook = {
  id: "nb-1",
  project_id: "p1",
  path: "report.py",
  name: "report",
  operations,
  modified_at: null,
};

const cell = (id: string, name: string, fingerprint = `fp-${id}`) => ({
  event: "cell",
  data: {
    cell: {
      id,
      notebook_id: "nb-1",
      code: `${name} = 1`,
      name,
      config: { column: null, disabled: false, hide_code: false, expand_output: false },
      etag: `etag-${id}-${fingerprint}`,
      code_fingerprint: fingerprint,
      version: 1,
    },
  },
});

const document = (order: ReadonlyArray<string>) => ({
  event: "document",
  data: {
    document: {
      notebook_id: "nb-1",
      order,
      app_config: {},
      etag: `doc-${order.join("-")}`,
      saved_etag: null,
      order_etag: `order-${order.join("-")}`,
      app_config_etag: "config",
      version: 1,
    },
  },
});

const execution = (id: string, cellId: string) => ({
  event: "execution",
  data: {
    execution: {
      id,
      run_id: "run-1",
      runtime_id: "rt-1",
      caused_by_id: null,
      cell_id: cellId,
      code_fingerprint: `fp-${cellId}`,
      created_at: "2026-11-23T12:00:00Z",
      state: {
        status: "completed",
        started_at: "2026-11-23T12:00:00Z",
        completed_at: "2026-11-23T12:00:01Z",
        outcome: { kind: "succeeded" },
        depends_on: {},
      },
    },
  },
});

const output = (executionId: string, data: string) => ({
  event: "output",
  data: {
    output: {
      id: `${executionId}:output`,
      execution_id: executionId,
      media: { mimetype: "text/plain", data },
    },
  },
});

interface SnapshotOptions {
  readonly operations?: ReadonlyArray<string>;
  readonly cells?: ReadonlyArray<string>;
}

/** A notebook stream's snapshot, ending in `ready` with `cursor`. */
const snapshot = (cursor: string, options: SnapshotOptions = {}): ReadonlyArray<WireEvent> => {
  const names = options.cells ?? ["summary"];
  return [
    {
      event: "notebook",
      data: { notebook: { ...notebook, operations: options.operations ?? operations } },
    },
    ...names.map((name, index) => cell(`c${index + 1}`, name)),
    document(names.map((_, index) => `c${index + 1}`)),
    {
      event: "runtime",
      data: {
        runtime: {
          id: "rt-1",
          notebook_id: "nb-1",
          marimo_version: "0.0.0",
          created_at: "2026-11-23T12:00:00Z",
          state: { status: "ready" },
        },
      },
    },
    execution("e1", "c1"),
    output("e1", "42"),
    { event: "ready", id: cursor, data: {} },
  ];
};

/**
 * The notebook stream as the stream contract writes it: each named record is
 * an output whose text is its name.
 */
export const stream: Fixture<State.State> = {
  snapshot: (cursor, names) => [
    { event: "notebook", data: { notebook } },
    document([]),
    ...names.flatMap((name) => [execution(`e-${name}`, "c1"), output(`e-${name}`, name)]),
    { event: "ready", id: cursor, data: {} },
  ],
  added: (id, name) => ({ ...output(`e-${name}`, name), id }),
  names: (state) =>
    Object.values(state.outputs)
      .map((output) => output.media?.data ?? "")
      .sort(),
};

type Requirements = Notebook.Service | Upstream | AtomRegistry.AtomRegistry | Scope.Scope;

/** Wait until the notebook's state satisfies `predicate`. */
const until = (predicate: (state: State.State) => boolean) =>
  Effect.gen(function* () {
    const notebook = yield* Notebook.Service;
    const found = yield* Atom.toStream(notebook.state).pipe(
      Stream.filter(AsyncResult.isSuccess),
      Stream.filter((result) => predicate(result.value)),
      Stream.runHead,
      Effect.flatMap(Effect.fromOption),
    );
    return found.value;
  });

const versions = (state: State.State) =>
  (state.document?.cells ?? []).map(({ id, etag }) => ({ id, etag }));

export interface Options {
  /**
   * Cases this adapter does not provide, by title, each with the reason. The
   * suite reports them as skipped with their reason, and fails when a title
   * names no case.
   */
  readonly except?: Readonly<Record<string, string>> | undefined;
}

/** Run the `Notebook` contract against `layer`. */
export const contract = (
  name: string,
  layer: Layer.Layer<
    Notebook.Service | Upstream,
    never,
    AtomRegistry.AtomRegistry | SecureRandom.SecureRandom
  >,
  options: Options = {},
) =>
  Vitest.layer(
    Layer.provideMerge(layer, Layer.merge(AtomRegistry.layer, SecureRandom.layerWebCrypto)),
    { buildPerTest: true },
  )(name, (it) => {
    const except = new Map(Object.entries(options.except ?? {}));
    const test = <E>(title: string, body: Effect.Effect<void, E, Requirements>) => {
      const reason = except.get(title);
      except.delete(title);
      if (reason === undefined) {
        it.effect(title, () => body);
      } else {
        it.effect.skip(`${title}: ${reason}`, () => body);
      }
    };

    test(
      "replaces a record with the one that has its id",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        yield* upstream.connected;
        yield* upstream.send(...snapshot("c-1"), { ...output("e1", "43"), id: "c-2" });
        const state = yield* until((state) => State.output(state, "e1")?.media?.data === "43");
        expect(Object.keys(state.outputs)).toEqual(["e1:output"]);
      }),
    );

    test(
      "deletes removed records and an execution's items with it",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        yield* upstream.connected;
        yield* upstream.send(...snapshot("c-1"), {
          event: "execution.removed",
          id: "c-2",
          data: { id: "e1" },
        });
        const state = yield* until((state) => state.executions["e1"] === undefined);
        expect(state.outputs).toEqual({});
      }),
    );

    test(
      "surfaces a rejection and sends new work with a new key",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const notebook = yield* Notebook.Service;
        yield* upstream.connected;
        yield* upstream.send(...snapshot("c-1"));
        const command = notebook.run(versions(yield* until(() => true)));
        const first = yield* Effect.forkChild(Effect.flip(command));
        const rejected = yield* upstream.answer({
          kind: "reject",
          problem: Problems.ForbiddenProblem.make(),
        });
        expect(rejected.operation).toBe("runtime.run");
        expect(yield* Fiber.join(first)).toMatchObject({ type: "urn:marimo:problem:forbidden" });
        const second = yield* Effect.forkChild(command);
        const accepted = yield* upstream.answer({ kind: "accept" });
        yield* Fiber.join(second);
        expect(accepted.idempotencyKey).not.toBe(rejected.idempotencyKey);
      }),
    );

    test(
      "retries an uncertain command with the same key",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const notebook = yield* Notebook.Service;
        yield* upstream.connected;
        yield* upstream.send(...snapshot("c-1"));
        const command = notebook.run(versions(yield* until(() => true)));
        const first = yield* Effect.forkChild(Effect.flip(command));
        const lost = yield* upstream.answer({ kind: "drop" });
        yield* Fiber.join(first);
        const second = yield* Effect.forkChild(command);
        const retried = yield* upstream.answer({ kind: "accept" });
        const run = yield* Fiber.join(second);
        expect(retried.idempotencyKey).toBe(lost.idempotencyKey);
        expect(run.origin).toEqual({ kind: "cells", cell_ids: ["c1"] });
      }),
    );

    const revision = { execution_id: "e1", update: 0 };
    const reading = (read: Notebook.ValueRead) =>
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const notebook = yield* Notebook.Service;
        yield* upstream.connected;
        yield* upstream.send(...snapshot("c-1"));
        yield* until(() => true);
        return yield* Effect.forkChild(notebook.readValue(read));
      });

    test(
      "reads an embedded value by name at its revision with the accept list",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const read = yield* reading({
          name: "v1.rows[0]",
          accept: ["application/vnd.apache.arrow.stream", "application/json"],
        });
        const request = yield* upstream.read({
          kind: "media",
          revision,
          accepted: "application/json",
          media: { mimetype: "application/json", data: "42" },
        });
        const value = yield* Fiber.join(read);
        expect(request).toEqual({
          name: "v1.rows[0]",
          accept: "application/vnd.apache.arrow.stream,application/json",
        });
        expect(value).toEqual({
          variableId: "v1",
          revision,
          accepted: "application/json",
          content: { kind: "media", media: { mimetype: "application/json", data: "42" } },
        });
      }),
    );

    test(
      "fetches the bytes a handle names",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const arrow = "application/vnd.apache.arrow.stream";
        const read = yield* reading({ name: "v1", accept: [arrow] });
        const bytes = new Uint8Array([1, 2, 3, 4]);
        const request = yield* upstream.read({
          kind: "bytes",
          revision,
          accepted: arrow,
          mimetype: arrow,
          bytes,
        });
        const value = yield* Fiber.join(read);
        expect(request).toEqual({ name: "v1", accept: arrow });
        expect(value.content).toEqual({
          kind: "bytes",
          mimetype: "application/vnd.apache.arrow.stream",
          bytes,
        });
      }),
    );

    test(
      "fails a handle whose body has another length than its size",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const read = yield* reading({ name: "v1", accept: [] });
        yield* upstream.read({
          kind: "bytes",
          revision,
          accepted: "*/*",
          mimetype: "application/octet-stream",
          bytes: new Uint8Array([1, 2]),
          size: 3,
        });
        const error = yield* Effect.flip(Fiber.join(read));
        expect(Schema.is(Notebook.NotebookError)(error) && error.reason).toBe("invalid-response");
      }),
    );

    test(
      "refuses a handle above the read's limit",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const arrow = "application/vnd.apache.arrow.stream";
        const read = yield* reading({ name: "v1", accept: [arrow], limit: 3 });
        yield* upstream.read({
          kind: "bytes",
          revision,
          accepted: arrow,
          mimetype: arrow,
          bytes: new Uint8Array([1, 2, 3, 4]),
        });
        const error = yield* Effect.flip(Fiber.join(read));
        expect(Schema.is(Notebook.NotebookError)(error) && error.reason).toBe("too-large");
      }),
    );

    test(
      "surfaces a host's problem with a value read as a rejection",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const read = yield* reading({ name: "v1.missing", accept: [] });
        yield* upstream.read({ kind: "reject", problem: Problems.NotFoundProblem.make() });
        const error = yield* Effect.flip(Fiber.join(read));
        expect(Client.isRejection(error)).toBe(true);
        expect(error).toMatchObject({ type: "urn:marimo:problem:not-found" });
      }),
    );

    test(
      "refuses a value read the notebook's operations do not list",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const notebook = yield* Notebook.Service;
        yield* upstream.connected;
        yield* upstream.send(...snapshot("c-1", { operations: ["runtime.run"] }));
        yield* until(() => true);
        const error = yield* Effect.flip(notebook.readValue({ name: "v1", accept: [] }));
        expect(Schema.is(Notebook.NotebookError)(error) && error.reason).toBe("forbidden");
      }),
    );

    test(
      "refuses a command the notebook's operations do not list",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const notebook = yield* Notebook.Service;
        yield* upstream.connected;
        yield* upstream.send(...snapshot("c-1", { operations: ["runtime.start"] }));
        const state = yield* until(() => true);
        const error = yield* Effect.flip(notebook.run(versions(state)));
        expect(Schema.is(Notebook.NotebookError)(error) && error.reason).toBe("forbidden");
      }),
    );
    if (except.size > 0) {
      throw new Error(
        `No case of the Notebook contract is titled ${[...except.keys()].join(", ")}`,
      );
    }
  });
