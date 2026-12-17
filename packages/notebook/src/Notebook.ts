/**
 * Follow the one notebook a page shows, send its commands, and read the
 * values its view declares and its Lens dock.
 *
 * `layer` learns the notebook from the catalog stream, follows its notebook
 * stream into `state`, and gates each command and read by the notebook's
 * `operations`. A request is refused locally when `operations` lacks it.
 *
 * @module
 */
import type { NotebookEvent } from "@marimo-studio/protocol/Client";
import type { LensDock } from "@marimo-studio/protocol/experimental/Lens";
import type { MediaMetadata, ReadQuery } from "@marimo-studio/protocol/experimental/Values";
import type * as Problems from "@marimo-team/host-protocol/Problems";
import type * as S from "@marimo-team/host-protocol/Schemas";
import type { Scope, Types } from "effect";
import type { SecureRandom } from "effect/crypto";
import type { HttpClient } from "effect/http";
import type { Atom } from "effect/reactivity";

import * as Operations from "@marimo-studio/protocol/Operations";
import { Context, Effect, Latch, Layer, PubSub, Result, Schema, Stream } from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import type { HostClient } from "./internal/client.ts";

import * as Client from "./Client.ts";
import { hostClient } from "./internal/client.ts";
import * as State from "./State.ts";

/** A request the notebook refused, or an answer it could not use. */
export class NotebookError extends Schema.TaggedError<NotebookError>()("NotebookError", {
  /** The operation or lifecycle constraint that prevented progress. */
  reason: Schema.Literals([
    "not-connected",
    "forbidden",
    "too-large",
    "invalid-response",
    "revision-mismatch",
  ]),
  /** A description suitable for displaying to a caller. */
  message: Schema.String,
}) {}

type Method =
  | HostClient["Notebook"][Exclude<keyof HostClient["Notebook"], "events">]
  | HostClient["Notebook"]["readValue"]
  | HostClient["Notebook"]["readMedia"];

/** A transport, decoding, protocol, or local failure of one command or read. */
export type CommandError =
  | Effect.Error<ReturnType<Method>>
  | NotebookError
  | Client.ClientError
  | typeof Problems.Problem.Type
  | typeof Problems.UnknownProblem.Type;

type Opening<
  M extends (...args: never) => Effect.Effect<Stream.Stream<unknown, unknown>, unknown>,
> = Effect.Error<ReturnType<M>> | Stream.Error<Effect.Success<ReturnType<M>>>;

/**
 * A failure that can stop the notebook's state from following its stream:
 * one of opening or reading the catalog or notebook stream, or a local one.
 */
export type StreamError =
  | Opening<HostClient["Host"]["events"]>
  | Opening<HostClient["Notebook"]["events"]>
  | Client.ClientError;

/** A read of one value the view declares, by its name. */
export interface ValueRead {
  /** A `[values.NAME]` name, a selector such as `summary.total`, or a host's name for one. */
  readonly name: string;
  /**
   * Media types in order of preference. `*\/*` accepts the runtime's own
   * rendering. Empty reads in the types the value declares.
   */
  readonly accept: ReadonlyArray<string>;
  /**
   * The most bytes the value may have. A larger handle fails with
   * `NotebookError` reason `too-large` before its bytes are fetched.
   */
  readonly limit?: number | undefined;
  /** Read at this revision and verify the returned variable before fetching any handle. */
  readonly expected?: {
    readonly variableId: typeof S.ItemId.Type;
    readonly revision: typeof S.Revision.Encoded;
  };
}

/** A value as the host read it. */
export interface Value {
  /** The `variable` item the value was read from. */
  readonly variableId: typeof S.ItemId.Type;
  /** The revision the value was read at. Compare it with the `variable` record's. */
  readonly revision: typeof S.Revision.Type;
  /** The accept entry that produced the value: a media type for data, or `*\/*`. */
  readonly accepted: string;
  /**
   * Embedded media, or the bytes a handle named, already fetched. `metadata`
   * gives the size to display an image at, when the host sends one.
   */
  readonly content:
    | {
        readonly kind: "media";
        readonly media: typeof S.Media.Type;
        readonly metadata?: typeof MediaMetadata.Type | undefined;
      }
    | {
        readonly kind: "bytes";
        readonly mimetype: string;
        readonly bytes: Uint8Array<ArrayBuffer>;
        readonly metadata?: typeof MediaMetadata.Type | undefined;
      };
}

/**
 * One notebook's state and commands.
 *
 * Each command returns an Effect for one request. After a transport or server
 * failure, running the same Effect again within the 60 second retry window
 * repeats the request with the same `Idempotency-Key`. Success or a rejection
 * retires the key, and running the Effect again sends new work. Commands are
 * functions even without arguments, because each call draws its own key.
 */
export interface Interface {
  /**
   * The notebook's state, in the registry that acquired the notebook. It stays
   * initial until the first `ready`, and keeps the previous state while the
   * stream reconnects.
   */
  readonly state: Atom.Atom<AsyncResult.AsyncResult<State.State, StreamError>>;
  /** Run cells at the versions given. Requires `runtime.run`. */
  readonly run: (
    cells: ReadonlyArray<State.CellVersion>,
  ) => Effect.Effect<typeof S.Run.Type, CommandError>;
  /** Interrupt the runtime's active work. Requires `runtime.interrupt`. */
  readonly interrupt: () => Effect.Effect<typeof S.Runtime.Type, CommandError>;
  /** Cancel one run. Requires `runtime.cancel`. */
  readonly cancel: (run: typeof S.RunId.Type) => Effect.Effect<typeof S.Run.Type, CommandError>;
  /** Start a runtime, or find the one the notebook has. Requires `runtime.start`. */
  readonly startRuntime: () => Effect.Effect<typeof S.Runtime.Type, CommandError>;
  /**
   * Read a value by name, and fetch its bytes when the host answers with a
   * handle. Requires `studio.value.read`. A read takes no idempotency key,
   * so running the Effect again reads again. A host problem fails with that
   * problem, and a body whose length differs from its handle's `size` with
   * `NotebookError` reason `invalid-response`. Losing read access during a
   * request fails with reason `forbidden`, including while fetching the handle.
   */
  readonly readValue: (request: ValueRead) => Effect.Effect<Value, CommandError>;
  /**
   * Read the display of the Lens the notebook's runtime holds, or null while
   * it holds none, the runtime, and whether the runtime can import
   * marimo-lens. Requires `studio.lens.read`. A notebook without a runtime
   * fails with the host's `not-found` problem.
   */
  readonly readLens: Effect.Effect<typeof LensDock.Type, CommandError>;
  /**
   * Every event the notebook applies from now on, until the scope that
   * subscribes closes. Another adapter of the same notebook follows the
   * stream through it instead of opening a stream of its own.
   */
  readonly subscribe: Effect.Effect<PubSub.Subscription<Applied>, never, Scope.Scope>;
}

export class Service extends Context.Service<Service, Interface>()(
  "@marimo-studio/notebook/Notebook/Service",
) {}

/**
 * What the notebook's records took, in order. A connection without a cursor
 * starts the records over. `ready` carries the notebook and runtime at the
 * end of the opening, even for a subscriber that missed their records.
 */
export type Applied =
  | {
      readonly kind: "event";
      readonly event: NotebookEvent;
      /** Whether the event's connection had passed `ready`. */
      readonly ready: boolean;
    }
  | { readonly kind: "ready"; readonly snapshot: Pick<State.State, "notebook" | "runtime"> }
  | { readonly kind: "restarted" }
  | { readonly kind: "failed" };

const discover = Effect.fnUntraced(function* (client: HostClient) {
  const events = yield* client.Host.events({ query: {}, headers: {} });
  const catalog = yield* Stream.runCollect(
    events.pipe(Stream.takeUntil((event) => event.event === "ready")),
  );
  if (catalog.at(-1)?.event !== "ready") {
    return undefined;
  }
  const notebooks = catalog.flatMap((event) =>
    !("_tag" in event) && event.event === "notebook" ? [event.data.notebook] : [],
  );
  const [only] = notebooks;
  if (only === undefined || notebooks.length > 1) {
    return yield* Client.ClientError.make({
      reason: "invalid-state",
      message: `The catalog lists ${notebooks.length} notebooks instead of one.`,
    });
  }
  return only.id;
});

/** The notebook an event's record names, for the records that name one. */
const notebookOf = (event: NotebookEvent): string | undefined => {
  if ("_tag" in event) {
    return undefined;
  }
  switch (event.event) {
    case "notebook":
      return event.data.notebook.id;
    case "document":
      return event.data.document.notebook_id;
    case "cell":
      return event.data.cell.notebook_id;
    case "runtime":
      return event.data.runtime.notebook_id;
    case "attachment":
      return event.data.attachment.notebook_id;
    case "run":
      return event.data.run.notebook_id;
    default:
      return undefined;
  }
};

const make = Effect.fnUntraced(function* (): Effect.fn.Return<
  Interface,
  never,
  HttpClient.HttpClient | AtomRegistry.AtomRegistry | SecureRandom.SecureRandom | Scope.Scope
> {
  const client = yield* hostClient;
  const registry = yield* AtomRegistry.AtomRegistry;
  const commands = yield* Client.commands();
  const applied = yield* PubSub.unbounded<Applied>();
  type NotebookId = typeof S.NotebookId.Type;
  let target:
    | { kind: "found"; id: NotebookId }
    | { kind: "missing"; id: NotebookId; problem: typeof Problems.UnknownProblem.Type }
    | undefined;
  let valueAccess: { readonly id: NotebookId; readonly ended: Latch.Latch } | null = null;
  // Replay can revoke access before ready publishes the new notebook state.
  const observeValueAccess = (notebook: State.State["notebook"]) => {
    if (notebook !== null && notebook.operations.includes(Operations.ValueRead)) {
      if (valueAccess?.id !== notebook.id) {
        valueAccess?.ended.openUnsafe();
        valueAccess = { id: notebook.id, ended: Latch.makeUnsafe() };
      }
    } else {
      valueAccess?.ended.openUnsafe();
      valueAccess = null;
    }
  };
  const state = yield* Client.follow({
    initial: State.initial,
    reduce: (records, event: NotebookEvent) => {
      const owner = notebookOf(event);
      if (owner !== undefined && owner !== target?.id) {
        throw new Error("A record belongs to another notebook.");
      }
      const next = State.reduce(records, event);
      if (next.notebook !== records.notebook || event.event === "reset") {
        observeValueAccess(next.notebook);
      }
      return next;
    },
    resume: State.resume,
    value: State.view,
    applied: (event, ready, records) =>
      PubSub.publishUnsafe(
        applied,
        event.event === "ready"
          ? { kind: "ready", snapshot: { notebook: records.notebook, runtime: records.runtime } }
          : { kind: "event", event, ready },
      ),
    restarted: () => {
      observeValueAccess(null);
      PubSub.publishUnsafe(applied, { kind: "restarted" });
    },
    failed: () => {
      observeValueAccess(null);
      PubSub.publishUnsafe(applied, { kind: "failed" });
    },
    open: (cursor, restart) =>
      Effect.gen(function* () {
        if (target?.kind !== "found") {
          const id = yield* discover(client);
          if (id === undefined) {
            return Stream.empty;
          }
          if (target !== undefined) {
            if (target.id === id) {
              return yield* Effect.fail(target.problem);
            }
            restart();
            cursor = undefined;
          }
          target = { kind: "found", id };
        }
        const opened = yield* Effect.result(
          client.Notebook.events({
            params: { notebookId: target.id },
            query: {},
            headers: cursor === undefined ? {} : { cursor },
          }),
        );
        if (Result.isSuccess(opened)) {
          return opened.success;
        }
        const error = opened.failure;
        if (Client.isRejection(error) && error.status === 404) {
          target = { kind: "missing", id: target.id, problem: error };
          return Stream.empty;
        }
        return yield* Effect.fail(error);
      }),
  });

  const connected = Effect.suspend(() =>
    target?.kind !== "found"
      ? Effect.fail(
          NotebookError.make({
            reason: "not-connected",
            message: "The notebook is not connected.",
          }),
        )
      : Effect.succeed({ notebookId: target.id }),
  );

  const forbidden = (operation: string) =>
    Effect.fail(
      NotebookError.make({ reason: "forbidden", message: `This page may not call ${operation}.` }),
    );

  const permitted = (operation: string) =>
    Effect.suspend(() => {
      const current = registry.get(state);
      const notebook = AsyncResult.isSuccess(current) ? current.value.notebook : null;
      if (notebook === null || target?.kind !== "found" || notebook.id !== target.id) {
        return Effect.fail(
          NotebookError.make({
            reason: "not-connected",
            message: "The notebook is not connected.",
          }),
        );
      }
      if (!notebook.operations.includes(operation)) {
        return forbidden(operation);
      }
      return Effect.succeed(notebook.id);
    });

  // One mutation per command call keeps its key across retries of that call.
  const command = <A>(
    operation: string,
    request: (
      params: { readonly notebookId: typeof S.NotebookId.Type },
      idempotencyKey: string,
    ) => Effect.Effect<A, CommandError>,
  ): Effect.Effect<A, CommandError> => {
    const mutation = commands.mutation((idempotencyKey) =>
      Effect.flatMap(connected, (params) => request(params, idempotencyKey)),
    );
    return Effect.andThen(permitted(operation), mutation);
  };

  const valueForbidden = forbidden(Operations.ValueRead);
  const fetchValue = Effect.fnUntraced(function* (
    notebookId: NotebookId,
    request: ValueRead,
    ended: Latch.Latch,
  ): Effect.fn.Return<Value, CommandError> {
    if (ended.isOpen()) {
      return yield* valueForbidden;
    }
    const { expected } = request;
    const query: Types.Mutable<typeof ReadQuery.Type> = {};
    if (request.accept.length > 0) {
      query.accept = request.accept.join(",");
    }
    if (expected !== undefined) {
      query.executionId = expected.revision.execution_id;
      query.update = expected.revision.update;
    }
    const read = yield* client.Notebook.readValue({
      params: { notebookId, name: request.name },
      query,
    });
    if (ended.isOpen()) {
      return yield* valueForbidden;
    }
    if (
      expected !== undefined &&
      (read.variable_id !== expected.variableId ||
        read.revision.execution_id !== expected.revision.execution_id ||
        read.revision.update !== expected.revision.update)
    ) {
      return yield* NotebookError.make({
        reason: "revision-mismatch",
        message: "The host answered with a different variable or revision than Studio requested.",
      });
    }
    const value = read.value;
    if (value.kind === "media") {
      return {
        variableId: read.variable_id,
        revision: read.revision,
        accepted: read.accepted,
        content: { kind: "media", media: value.media, metadata: value.metadata },
      };
    }
    if (request.limit !== undefined && value.size > request.limit) {
      return yield* NotebookError.make({
        reason: "too-large",
        message: `The value has ${value.size.toLocaleString("en")} bytes, above the ${request.limit.toLocaleString("en")}-byte limit.`,
      });
    }
    const bytes = yield* Effect.flatMap(
      client.Notebook.readMedia({ params: { notebookId, mediaId: value.media_id } }),
      (body) => collect(body, value.size),
    );
    if (bytes === null) {
      return yield* NotebookError.make({
        reason: "invalid-response",
        message: `The host's body differs from the handle's ${value.size} bytes.`,
      });
    }
    return {
      variableId: read.variable_id,
      revision: read.revision,
      accepted: read.accepted,
      content: { kind: "bytes", mimetype: value.mimetype, bytes, metadata: value.metadata },
    };
  });

  const readValue = Effect.fnUntraced(function* (request: ValueRead) {
    const notebookId = yield* permitted(Operations.ValueRead);
    const access = valueAccess;
    if (access?.id !== notebookId) {
      return yield* valueForbidden;
    }
    const { ended } = access;
    const value = yield* commands
      .owned(fetchValue(notebookId, request, ended))
      .pipe(Effect.raceFirst(Effect.andThen(ended.await, valueForbidden)));
    return ended.isOpen() ? yield* valueForbidden : value;
  });

  const readLens: Effect.Effect<typeof LensDock.Type, CommandError> = Effect.gen(function* () {
    yield* permitted(Operations.LensRead);
    const { notebookId } = yield* connected;
    return yield* commands.owned(client.Notebook.readLens({ params: { notebookId } }));
  });

  return Service.of({
    state,
    readValue,
    readLens,
    subscribe: PubSub.subscribe(applied),
    run: (cells) =>
      command("runtime.run", (params, idempotencyKey) =>
        client.Notebook.run({
          params,
          payload: { cells: cells.map(({ id, etag }) => ({ id, etag })) },
          headers: { idempotencyKey },
        }),
      ),
    interrupt: () =>
      command("runtime.interrupt", (params, idempotencyKey) =>
        client.Notebook.interrupt({ params, headers: { idempotencyKey } }),
      ),
    cancel: (runId) =>
      command("runtime.cancel", (params, idempotencyKey) =>
        client.Notebook.cancel({ params: { ...params, runId }, headers: { idempotencyKey } }),
      ),
    startRuntime: () =>
      command("runtime.start", (params, idempotencyKey) =>
        client.Notebook.start({ params, payload: {}, headers: { idempotencyKey } }).pipe(
          Effect.map((response) => response.body),
        ),
      ),
  });
});

/** The bytes of `body` when it has exactly `size` of them, otherwise null. */
const collect = <E>(body: Stream.Stream<Uint8Array, E>, size: number) =>
  Effect.gen(function* () {
    const bytes = new Uint8Array(new ArrayBuffer(size));
    let length = 0;
    yield* Stream.runForEach(body, (chunk) =>
      Effect.sync(() => {
        if (length + chunk.byteLength <= size) {
          bytes.set(chunk, length);
        }
        length += chunk.byteLength;
      }),
    );
    return length === size ? bytes : null;
  });

/** The notebook of the API the `HttpClient` in context reaches. */
export const layer: Layer.Layer<
  Service,
  never,
  HttpClient.HttpClient | AtomRegistry.AtomRegistry | SecureRandom.SecureRandom
> = Layer.effect(Service, make());
