/**
 * The page API over the notebooks a page reads. `open` connects to each one,
 * and the `Notebook` it resolves to follows their states as plain data. A
 * `Part` holds one of them, by its own names, and `combine` finds the part
 * each reference names. `api.ts` binds it to the page's notebooks and its
 * `StudioError`.
 *
 * @module
 */
import type * as NotebookPort from "@marimo-studio/notebook/Notebook";

import * as Freshness from "@marimo-studio/notebook/Freshness";
import { Service as NotebookService } from "@marimo-studio/notebook/Notebook";
import * as State from "@marimo-studio/notebook/State";
import { Service as WidgetsService } from "@marimo-studio/notebook/Widgets";
import { compile } from "@marimo-studio/protocol/experimental/ValueNames";
import { WidgetRead, WidgetSend } from "@marimo-studio/protocol/Operations";
import * as Reference from "@marimo-studio/protocol/Reference";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Cause, Effect, Exit, Option, Schema, Stream } from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import type {
  CellResult,
  CellStatus,
  ConnectionStatus,
  JsonValue,
  MarimoValue,
  Notebook,
  NotebookSnapshot,
  NotebookSource,
  NotebookValue,
  RequestOptions,
  ValueOptions,
  ValueState,
} from "./api.ts";
import type { Lease, Services } from "./Connection.ts";
import type { Grant } from "./Grant.ts";
import type { Fail, Failure } from "./problems.ts";
import type { Source, Sources } from "./Sources.ts";
import type { Target } from "./values/Target.ts";

import { shows } from "./Grant.ts";
import { CONTROLS_HINT, describe, PageError } from "./problems.ts";
import { ownSource, resolver } from "./Sources.ts";
import { ARROW, ARROW_LIMIT, JSON_LIMIT, JSON_TYPE } from "./values/Decode.ts";
import * as Follow from "./values/Follow.ts";
import * as Reads from "./values/Reads.ts";
import { bind, observe, rootOf, sameKey } from "./values/Target.ts";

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

const cellsOf = (state: State.State, grant: Grant): ReadonlyArray<CellResult> => {
  const freshness = Freshness.forState(state);
  return (state.document?.cells ?? []).flatMap((cell): Array<CellResult> => {
    if (cell.name === "_") {
      return [];
    }
    const execution = State.latestExecution(state, cell.id);
    const outcome = execution?.state.status === "completed" ? execution.state.outcome : null;
    return [
      {
        name: cell.name,
        id: cell.id,
        shown: shows(grant, cell.name),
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
};

/** Values for controls, by the variable that holds each. */
type Controls = Readonly<Record<string, JsonValue>>;

/** One notebook of the page, which it names results of by their own names. */
interface Part {
  readonly source: () => NotebookSource;
  readonly cells: () => ReadonlyArray<CellResult>;
  readonly run: (names: ReadonlyArray<string>, options: RequestOptions) => Promise<void>;
  readonly set: (controls: Controls, options: RequestOptions) => Promise<void>;
  readonly value: (name: string, options: ValueOptions) => Promise<NotebookValue<MarimoValue>>;
  readonly close: () => void;
}

/** Connect to `source`, and resolve once its state arrived. `changed` hears each later one. */
async function connectPart(
  source: Source,
  options: RequestOptions,
  fail: Fail,
  changed: () => void,
): Promise<Part> {
  const { connection } = source;
  const { signal } = options;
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
    return follow(source, lease, notebook, registry, state, fail, changed);
  } catch (cause) {
    lease.release();
    throw cause;
  }
}

function follow(
  { declared, connection: { grant } }: Source,
  lease: Lease,
  notebook: NotebookPort.Interface,
  registry: AtomRegistry.AtomRegistry,
  first: State.State,
  fail: Fail,
  changed: () => void,
): Part {
  let state = first;
  let connection: ConnectionStatus = "live";
  let cells: ReadonlyArray<CellResult> | undefined;
  const lifetime = new AbortController();
  const stop = registry.subscribe(
    notebook.state,
    (result) => {
      const next = AsyncResult.getOrElse(result, () => state);
      let status: ConnectionStatus = "live";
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
      cells = undefined;
      changed();
    },
    { immediate: true },
  );

  /** A signal that aborts with `options` or when the page closes the notebook. */
  const lasting = (options: RequestOptions) =>
    options.signal === undefined
      ? lifetime.signal
      : AbortSignal.any([options.signal, lifetime.signal]);
  const observed = (root: string, look = observe) =>
    AtomRegistry.toStream(registry, notebook.state).pipe(
      Stream.map((result) => look(result, root)),
    );
  /** The states of the variable `root` that a call on it can act on. */
  const settled = (root: string, look = observe) =>
    observed(root, look).pipe(
      Stream.filter(({ kind }) => kind === "bound" || kind === "missing" || kind === "unavailable"),
    );
  const unbound = (target: Target, root: string) =>
    PageError.make(
      target.kind === "unavailable"
        ? target.failure
        : { code: "value-missing", message: `No cell binds ${root}.` },
    );

  return {
    source: () => ({
      id: state.notebook?.id ?? "",
      name: state.notebook?.name ?? "",
      operations: state.notebook?.operations ?? [],
      connection,
      runtime: state.runtime?.state.status ?? null,
    }),
    cells: () => (cells ??= cellsOf(state, grant)),
    run: async (names, options) => {
      options.signal?.throwIfAborted();
      lifetime.signal.throwIfAborted();
      const requested = names.map((name) => {
        const cell = State.cell(state, name);
        if (cell === undefined) {
          throw fail({ code: "unknown-cell", message: `The notebook has no cell named ${name}.` });
        }
        return { id: cell.id, etag: cell.etag };
      });
      await settle(lease, notebook.run(requested), options.signal, fail);
    },
    set: async (controls, options) => {
      const signal = lasting(options);
      signal.throwIfAborted();
      if (state.notebook !== null && !state.notebook.operations.includes(WidgetSend)) {
        // Every view may read controls, so only the host can leave the read out.
        throw fail(
          state.notebook.operations.includes(WidgetRead)
            ? {
                code: "forbidden",
                message: "This page may not change the notebook's controls.",
                hint: 'Add "controls" to the capabilities in view.toml.',
              }
            : {
                code: "unsupported-operation",
                message: "The notebook's host lets no page change controls.",
                hint: CONTROLS_HINT,
              },
        );
      }
      await settle(
        lease,
        Effect.gen(function* () {
          for (const name of Object.keys(controls)) {
            const target = yield* head(settled(name, bind));
            if (target.kind !== "bound") {
              return yield* unbound(target, name);
            }
          }
          const widgets = yield* WidgetsService;
          yield* widgets.set(controls);
        }).pipe(
          Effect.catchIf(Schema.is(Problems.ForbiddenProblem), (problem) =>
            Effect.fail(
              PageError.make({
                code: "projection-target-not-allowed",
                message: problem.detail ?? "This view does not show the control.",
                hint: "Show the control in the output of a <marimo-cell>, or of a cell that cells in view.toml lists.",
              }),
            ),
          ),
        ),
        signal,
        fail,
      );
    },
    value: async (name, options) => {
      const signal = lasting(options);
      signal.throwIfAborted();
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
          const available = head(settled(root));
          while (true) {
            const target = yield* available;
            if (target.kind !== "bound") {
              return yield* unbound(target, root);
            }
            const { key } = target;
            const replaced = head(
              observed(root).pipe(
                Stream.filter((next) => next.kind !== "bound" || !sameKey(next.key, key)),
              ),
            );
            const answer = yield* Effect.raceFirst(
              Effect.scoped(reads.value({ key, name, accept, limit })),
              Effect.as(replaced, null),
            );
            const current = observe(registry.get(notebook.state), root);
            if (answer === null || current.kind !== "bound" || !sameKey(current.key, key)) {
              continue;
            }
            if (!answer.ok) {
              return yield* PageError.make(answer.failure);
            }
            return {
              value: answer.payload.value,
              revision: { executionId: key.executionId, update: key.update },
            };
          }
        }),
        signal,
        fail,
      );
    },
    close: () => {
      lifetime.abort(fail(CLOSED));
      stop();
      lease.release();
    },
  };
}

const CLOSED = { code: "closed", message: "This notebook connection is closed." };

const liveness: ReadonlyArray<ConnectionStatus> = ["failed", "connecting", "reconnecting"];

/** `promise`, or the reason of `signal` when it aborts first. */
const raced = <A>(promise: Promise<A>, signal: AbortSignal | undefined): Promise<A> =>
  signal === undefined
    ? promise
    : new Promise((resolve, reject) => {
        const abort = () => reject(signal.reason);
        if (signal.aborted) {
          abort();
          return;
        }
        signal.addEventListener("abort", abort, { once: true });
        promise.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
      });

/**
 * Connect to every notebook of the page. Resolves once the state of its own
 * arrived, or of the first one that answers when it has none or that one
 * failed. The others join as they answer. Rejects when none connects.
 */
export async function open(
  sources: Sources,
  options: RequestOptions,
  fail: Fail,
): Promise<Notebook> {
  options.signal?.throwIfAborted();
  const listeners = new Set<(snapshot: NotebookSnapshot) => void>();
  let snapshot: NotebookSnapshot | undefined;
  let current: (() => NotebookSnapshot) | null = null;
  const changed = () => {
    snapshot = undefined;
    if (current === null) {
      return;
    }
    for (const listener of listeners) {
      try {
        listener(current());
      } catch (cause) {
        globalThis.reportError(cause);
      }
    }
  };
  const lifetime = new AbortController();
  const parts = new Map<string | null, Part>();
  const failures = new Map<string | null, unknown>();
  const joining = new Map(
    Array.from(sources, ([key, source]) => {
      const joined = connectPart(source, { signal: lifetime.signal }, fail, changed).then(
        (part) => {
          if (lifetime.signal.aborted) {
            part.close();
            throw lifetime.signal.reason;
          }
          parts.set(key, part);
          changed();
          return part;
        },
        (cause: unknown) => {
          failures.set(key, cause);
          changed();
          throw cause;
        },
      );
      // Each call that needs the notebook hears why it did not connect.
      joined.catch(() => {});
      return [key, joined] as const;
    }),
  );
  const closeParts = (reason: unknown) => {
    lifetime.abort(reason);
    for (const part of parts.values()) {
      part.close();
    }
  };

  const resolve = resolver(sources);
  const own = ownSource(sources);
  const any = () => Promise.any(joining.values());
  try {
    const first = own === undefined ? undefined : joining.get(own.name)?.catch(any);
    await raced(first ?? any(), options.signal);
  } catch {
    const reason: unknown = options.signal?.aborted
      ? options.signal.reason
      : failures.values().next().value;
    closeParts(reason);
    throw reason;
  }
  const followers = new Set<() => void>();
  let closed = false;

  /** The source and local name that `reference` names. */
  const find = (reference: string) => {
    const resolved = resolve(reference);
    if ("failure" in resolved) {
      throw fail(resolved.failure);
    }
    return { source: resolved.source.name, name: resolved.target };
  };
  /** The notebook of `source`, once it joined. */
  const joined = (source: string | null, signal: AbortSignal | undefined) =>
    raced(
      joining.get(source) ?? Promise.reject(failures.get(source)),
      signal === undefined ? lifetime.signal : AbortSignal.any([signal, lifetime.signal]),
    );
  const about = (source: string | null): NotebookSource =>
    parts.get(source)?.source() ?? {
      id: "",
      name: "",
      operations: [],
      connection: failures.has(source) ? "failed" : "connecting",
      runtime: null,
    };
  const requireOwn = (): NotebookSource => {
    if (own === undefined) {
      const calls = Array.from(sources.keys(), (key) => `notebook.source("${key}")`);
      throw fail({
        code: "source-required",
        message: "This page reads several notebooks, and none is its own.",
        hint: `Use ${calls.join(" or ")}.`,
      });
    }
    return about(own.name);
  };
  const cellsNamed = (key: string | null, part: Part) =>
    key === own?.name
      ? part.cells()
      : part.cells().map((cell) => ({
          ...cell,
          name: Reference.format({ source: key, target: cell.name }),
        }));
  current = () => {
    if (snapshot === undefined) {
      const connections = new Set(Array.from(sources.keys(), (key) => about(key).connection));
      snapshot = {
        connection: liveness.find((status) => connections.has(status)) ?? "live",
        runtime: own === undefined ? null : about(own.name).runtime,
        cells: Array.from(parts, ([key, part]) => cellsNamed(key, part)).flat(),
      };
    }
    return snapshot;
  };
  const requireOpen = () => {
    if (closed) {
      throw fail(CLOSED);
    }
  };

  return {
    get id() {
      return requireOwn().id;
    },
    get name() {
      return requireOwn().name;
    },
    get operations() {
      return requireOwn().operations;
    },
    source: (key) => {
      if (!sources.has(key)) {
        throw fail({
          code: "unknown-source",
          message: `The view declares no notebook named ${key}.`,
          hint: `Declare [sources.${key}] in view.toml.`,
        });
      }
      return about(key);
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
    cell: (reference) => {
      const { source, name } = find(reference);
      const cell = parts
        .get(source)
        ?.cells()
        .find((item) => item.name === name);
      return cell === undefined ? undefined : { ...cell, name: reference };
    },
    run: async (references, options = {}) => {
      options.signal?.throwIfAborted();
      requireOpen();
      if (references.length === 0) {
        throw fail({ code: "invalid-request", message: "Name at least one cell to run." });
      }
      const requests = new Map<string | null, Array<string>>();
      for (const reference of references) {
        const { source, name } = find(reference);
        requests.set(source, [...(requests.get(source) ?? []), name]);
      }
      const runs = await Promise.all(
        Array.from(requests, async ([source, names]) => {
          const part = await joined(source, options.signal);
          const missing = names.find((name) => !part.cells().some((cell) => cell.name === name));
          if (missing !== undefined) {
            const reference = references.find((item) => {
              const found = find(item);
              return found.source === source && found.name === missing;
            });
            throw fail({
              code: "unknown-cell",
              message: `The notebook has no cell named ${reference}.`,
            });
          }
          return () => part.run(names, options);
        }),
      );
      await Promise.all(runs.map((run) => run()));
    },
    set: async (controls, options = {}) => {
      options.signal?.throwIfAborted();
      requireOpen();
      const references = Object.entries(controls);
      if (references.length === 0) {
        throw fail({ code: "invalid-request", message: "Name at least one control to set." });
      }
      const requests = new Map<string | null, Record<string, JsonValue>>();
      for (const [reference, value] of references) {
        const { source, name } = find(reference);
        const compiled = compile(name);
        if (compiled.kind === "invalid" || compiled.pointer !== "") {
          throw fail({
            code: "projection-target-invalid",
            message: `${reference} does not name a variable.`,
            hint: "Name the variable that holds the control.",
          });
        }
        requests.set(source, { ...requests.get(source), [name]: value });
      }
      const parts = await Promise.all(
        Array.from(requests, async ([source, values]) => {
          const part = await joined(source, options.signal);
          return () => part.set(values, options);
        }),
      );
      await Promise.all(parts.map((set) => set()));
    },
    value: async (reference, options = {}) => {
      options.signal?.throwIfAborted();
      requireOpen();
      const { source, name } = find(reference);
      return (await joined(source, options.signal)).value(name, options);
    },
    follow: <Value>(
      reference: string,
      listener: (state: ValueState<Value>) => void,
      options: ValueOptions = {},
    ) => {
      const { codec, signal } = options;
      if (closed || signal?.aborted) {
        return () => {};
      }
      const release = Follow.follow({
        resolved: resolve(reference),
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
      closeParts(fail(CLOSED));
    },
  };
}
