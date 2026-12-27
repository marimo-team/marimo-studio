/**
 * The page API over a notebook connection: `open` connects, and the
 * notebook it resolves to follows the connection's state as plain data.
 * `api.ts` binds it to the page's connection and its `StudioError`.
 *
 * @module
 */
import type * as NotebookPort from "@marimo-studio/notebook/Notebook";

import * as Freshness from "@marimo-studio/notebook/Freshness";
import { Service as NotebookService } from "@marimo-studio/notebook/Notebook";
import * as State from "@marimo-studio/notebook/State";
import { Cause, Effect, Exit, Option, Stream } from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import type {
  CellResult,
  CellStatus,
  Notebook,
  NotebookSnapshot,
  RequestOptions,
  ValueOptions,
  ValueState,
} from "./api.ts";
import type { Connection, Lease, Services } from "./Connection.ts";
import type { Fail, Failure } from "./problems.ts";
import type { Decoded } from "./values/Decode.ts";
import type { Answer } from "./values/Lifecycle.ts";
import type { Declared, Key, Target } from "./values/Target.ts";

import { describe, PageError } from "./problems.ts";
import { ARROW, ARROW_LIMIT, JSON_LIMIT, JSON_TYPE } from "./values/Decode.ts";
import * as Follow from "./values/Follow.ts";
import { RETRIES } from "./values/Lifecycle.ts";
import * as Reads from "./values/Reads.ts";
import { observe, rootOf, sameKey } from "./values/Target.ts";

/**
 * Run `effect` on `lease`, rejecting with `fail`'s error for the problem it
 * fails with, or with the signal's reason once aborted.
 */
const settle = async <A>(
  lease: Lease,
  effect: Effect.Effect<A, Failure, Services>,
  signal: AbortSignal | undefined,
  fail: Fail,
): Promise<A> => {
  const exit = await lease.runtime.runPromiseExit(effect, signal === undefined ? {} : { signal });
  if (Exit.isSuccess(exit)) {
    return exit.value;
  }
  if (signal?.aborted && Cause.hasInterruptsOnly(exit.cause)) {
    throw signal.reason;
  }
  throw fail(describe(exit.cause));
};

/** The first element of `stream`, which follows an atom and so never ends. */
const head = <A>(stream: Stream.Stream<A>): Effect.Effect<A> =>
  stream.pipe(
    Stream.runHead,
    Effect.flatMap(Option.match({ onNone: () => Effect.never, onSome: Effect.succeed })),
  );

const statusOf = (execution: State.State["executions"][string] | undefined): CellStatus => {
  if (execution === undefined) {
    return "idle";
  }
  return execution.state.status === "completed"
    ? execution.state.outcome.kind
    : execution.state.status;
};

const snapshotOf = (
  state: State.State,
  connection: NotebookSnapshot["connection"],
): NotebookSnapshot => {
  const freshness = Freshness.forState(state);
  const cells = (state.document?.cells ?? []).flatMap((cell): Array<CellResult> => {
    if (cell.name === "_") {
      return [];
    }
    const execution = State.latestExecution(state, cell.id);
    const outcome = execution?.state.status === "completed" ? execution.state.outcome : null;
    return [
      {
        name: cell.name,
        id: cell.id,
        status: statusOf(execution),
        output: execution === undefined ? null : (State.output(state, execution.id)?.media ?? null),
        freshness: execution === undefined ? null : freshness(execution),
        error:
          outcome?.kind === "failed"
            ? { name: outcome.error.name, message: outcome.error.message }
            : null,
      },
    ];
  });
  return {
    connection,
    runtime: state.runtime?.state.status ?? null,
    cells,
  };
};

/**
 * Connect to the notebook of `connection`, whose view declares the values
 * `declared` names. Resolves once its state arrived.
 */
export async function open(
  connection: Connection,
  declared: Declared,
  options: RequestOptions,
  fail: Fail,
): Promise<Notebook> {
  const { signal } = options;
  signal?.throwIfAborted();
  const lease = connection.hold();
  try {
    const { notebook, registry, state } = await settle(
      lease,
      Effect.gen(function* () {
        const notebook = yield* NotebookService;
        const registry = yield* AtomRegistry.AtomRegistry;
        const result = yield* head(
          AtomRegistry.toStream(registry, notebook.state).pipe(
            Stream.filter(AsyncResult.isNotInitial),
            Stream.filter((result) => AsyncResult.isSuccess(result) || !result.waiting),
          ),
        );
        if (AsyncResult.isFailure(result)) {
          return yield* Effect.failCause(result.cause);
        }
        return { notebook, registry, state: result.value };
      }),
      signal,
      fail,
    );
    return follow(connection, lease, notebook, registry, state, declared, fail);
  } catch (cause) {
    lease.release();
    throw cause;
  }
}

function follow(
  shared: Connection,
  lease: Lease,
  notebook: NotebookPort.Interface,
  registry: AtomRegistry.AtomRegistry,
  first: State.State,
  declared: Declared,
  fail: Fail,
): Notebook {
  let state = first;
  let connection: NotebookSnapshot["connection"] = "live";
  let snapshot: NotebookSnapshot | undefined;
  const listeners = new Set<(snapshot: NotebookSnapshot) => void>();
  const followers = new Set<() => void>();
  let closed = false;
  const current = (): NotebookSnapshot => (snapshot ??= snapshotOf(state, connection));
  const stop = registry.subscribe(
    notebook.state,
    (result) => {
      const next = AsyncResult.getOrElse(result, () => state);
      let status: NotebookSnapshot["connection"] = "live";
      if (result.waiting) {
        status = "reconnecting";
      } else if (AsyncResult.isFailure(result)) {
        status = "failed";
      }
      if (next === state && status === connection) {
        return;
      }
      state = next;
      connection = status;
      snapshot = undefined;
      for (const listener of listeners) {
        try {
          listener(current());
        } catch (cause) {
          globalThis.reportError(cause);
        }
      }
    },
    { immediate: true },
  );

  return {
    get id() {
      return state.notebook?.id ?? "";
    },
    get name() {
      return state.notebook?.name ?? "";
    },
    get operations() {
      return state.notebook?.operations ?? [];
    },
    snapshot: current,
    subscribe: (listener) => {
      if (closed) {
        return () => {};
      }
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    cell: (name) => current().cells.find((cell) => cell.name === name),
    run: async (names, options = {}) => {
      options.signal?.throwIfAborted();
      if (closed) {
        throw fail({ code: "closed", message: "This notebook connection is closed." });
      }
      if (names.length === 0) {
        throw fail({ code: "invalid-request", message: "Name at least one cell to run." });
      }
      const cells = names.map((name) => {
        const cell = State.cell(state, name);
        if (cell === undefined) {
          throw fail({ code: "unknown-cell", message: `The notebook has no cell named ${name}.` });
        }
        return { id: cell.id, etag: cell.etag };
      });
      await settle(lease, notebook.run(cells), options.signal, fail);
    },
    value: async (name: string, options: ValueOptions = {}) => {
      const { signal } = options;
      signal?.throwIfAborted();
      if (closed) {
        throw fail({ code: "closed", message: "This notebook connection is closed." });
      }
      const resolved = rootOf(declared, name);
      if (resolved.kind === "invalid") {
        throw fail(resolved);
      }
      const { root } = resolved;
      const arrow = options.codec === "arrow-ipc-v1";
      const accept = [arrow ? ARROW : JSON_TYPE];
      const limit = arrow ? ARROW_LIMIT : JSON_LIMIT;
      return settle(
        lease,
        Effect.gen(function* () {
          const reads = yield* Reads.Service;
          // A read answered at a later update than the record waits for the
          // record that names it.
          let behind: Key | null = null;
          for (let attempt = 0; attempt <= RETRIES; attempt += 1) {
            const skipped: Key | null = behind;
            const target: Target = yield* head(
              AtomRegistry.toStream(registry, notebook.state).pipe(
                Stream.map((result) => observe(result, root)),
                Stream.filter((target) =>
                  target.kind === "bound"
                    ? skipped === null || !sameKey(target.key, skipped)
                    : target.kind === "missing" || target.kind === "unavailable",
                ),
              ),
            );
            if (target.kind === "unavailable") {
              return yield* PageError.make(target.failure);
            }
            if (target.kind !== "bound") {
              return yield* PageError.make({
                code: "value-missing",
                message: `No cell binds ${root}.`,
              });
            }
            const key: Key = target.key;
            const answer: Answer<Decoded> = yield* Effect.scoped(
              reads.value({ key, attempt, name, accept, limit }),
            );
            if (!answer.ok) {
              return yield* PageError.make(answer.failure);
            }
            const { revision, payload } = answer;
            if (revision.executionId === key.executionId && revision.update === key.update) {
              return { value: payload.value, revision };
            }
            behind =
              revision.executionId === key.executionId && revision.update > key.update ? key : null;
          }
          return yield* PageError.make({
            code: "value-changed",
            message: "The value kept changing while Studio read it.",
          });
        }),
        signal,
        fail,
      );
    },
    follow: <Value>(
      name: string,
      listener: (state: ValueState<Value>) => void,
      options: ValueOptions = {},
    ) => {
      const { codec, signal } = options;
      if (closed || signal?.aborted) {
        return () => {};
      }
      const release = Follow.follow({
        connection: shared,
        declared,
        name,
        codec,
        // SAFETY: the page names the type of the value it reads.
        // oxlint-disable-next-line typescript/no-unsafe-type-assertion
        listener: listener as (state: ValueState) => void,
        fail,
      });
      const stop = () => {
        followers.delete(stop);
        signal?.removeEventListener("abort", stop);
        release();
      };
      followers.add(stop);
      signal?.addEventListener("abort", stop);
      return stop;
    },
    close: () => {
      if (closed) {
        return;
      }
      closed = true;
      listeners.clear();
      for (const release of followers) {
        release();
      }
      stop();
      lease.release();
    },
  };
}
