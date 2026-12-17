import type { HttpClientResponse } from "effect/http";
import type { HttpApi, HttpApiGroup } from "effect/http-api";

/**
 * Follow a resumable stream of records and send commands to the API that
 * serves it, as the host protocol defines both.
 *
 * A stream sends a snapshot of records, then `ready` with a cursor, then live
 * changes that carry cursors. A client that reconnects sends its last cursor,
 * and the server answers with the changes since or with `reset` and a fresh
 * snapshot. `follow` keeps such a stream's records in an atom, `shared` lets
 * consumers that come and go hold one such atom over one connection, `api`
 * makes the typed client of the API, and `commands` scopes the commands sent
 * to it and keeps an `Idempotency-Key` across an uncertain retry.
 *
 * ```ts
 * const state = yield* Client.follow({
 *   initial: State.initial,
 *   reduce: State.reduce,
 *   resume: (state) => state,
 *   value: (state) => state,
 *   open: (cursor) => client.Workspace.events({ headers: cursor === undefined ? {} : { cursor } }),
 * });
 * ```
 *
 * @module
 */
import * as Problems from "@marimo-team/host-protocol/Problems";
import {
  Cause,
  Clock,
  Context,
  Duration,
  Effect,
  Exit,
  Fiber,
  Option,
  RcRef,
  Schema,
  Scope,
  Semaphore,
  Stream,
} from "effect";
import { SecureRandom } from "effect/crypto";
import { Sse } from "effect/encoding";
import { HttpClient, HttpClientError } from "effect/http";
import { HttpApiClient } from "effect/http-api";
import { AsyncResult, Atom, AtomRegistry } from "effect/reactivity";

/** A local lifecycle or observation failure. */
export class ClientError extends Schema.TaggedError<ClientError>()("ClientError", {
  /**
   * `closed`: the scope that owned the stream or command ended.
   * `invalid-state`: an event could not be applied to the records.
   * `retry-expired`: a command was retried after its retry window.
   */
  reason: Schema.Literals(["closed", "invalid-state", "retry-expired"]),
  /** A description suitable for displaying to a caller. */
  message: Schema.String,
}) {}

/**
 * Whether the server definitively rejected a request without accepting its
 * work: a `4xx` problem, or `501` for an operation the host does not offer.
 *
 * These responses retire the request key. Transport and other server failures
 * retain it so retrying cannot repeat work whose outcome is unknown.
 */
export function isRejection(cause: unknown): cause is typeof Problems.UnknownProblem.Type {
  return Schema.is(Problems.UnknownProblem)(cause) && (cause.status < 500 || cause.status === 501);
}

/**
 * Whether a stream that failed with `cause` stays down: a local failure, a
 * response that does not match the API, or a rejection such as an expired
 * session. Any other failure reconnects.
 */
const isTerminal = (cause: unknown): boolean =>
  Schema.is(ClientError)(cause) || Schema.isSchemaError(cause) || isRejection(cause);

/**
 * The `HttpClient` in context, prepared for a typed client of an API whose
 * problems have the types `known`.
 */
const http = Effect.fnUntraced(function* (known: ReadonlySet<string>) {
  const services = Context.omit(Scope.Scope)(yield* Effect.context<never>());
  return (yield* HttpClient.HttpClient).pipe(
    HttpClient.transformResponse(Effect.provideContext(services)),
    HttpClient.transformResponse(
      Effect.flatMap(
        Effect.fnUntraced(function* (response) {
          if (
            response.status >= 400 &&
            response.status < 600 &&
            response.headers["content-type"]?.split(";", 1)[0]?.trim() ===
              "application/problem+json"
          ) {
            const problem = yield* Schema.decodeUnknownEffect(Problems.UnknownProblem)(
              yield* response.json,
            );
            // A known problem type decodes with the endpoint's stricter schema. An
            // unknown type keeps the response status and the server's details and
            // extensions.
            if (!known.has(problem.type)) {
              if (problem.status !== response.status) {
                return yield* new HttpClientError.HttpClientError({
                  reason: new HttpClientError.DecodeError({
                    request: response.request,
                    response,
                    description: "The problem status does not match the HTTP response.",
                  }),
                });
              }
              return yield* Effect.fail(problem);
            }
          }
          return response;
        }),
      ),
    ),
    HttpClient.transformResponse(
      Effect.map((response): HttpClientResponse.HttpClientResponse => {
        if (!response.headers["content-type"]?.includes("text/event-stream")) {
          return response;
        }
        // Measure incoming bytes, including SSE heartbeat comments.
        // SAFETY: the result takes `response` as its prototype and replaces
        // only `stream`, so it reads every other member from `response`.
        // oxlint-disable-next-line typescript/no-unsafe-type-assertion
        return Object.create(response, {
          stream: {
            value: response.stream.pipe(
              Stream.timeoutOrElse({
                duration: "45 seconds",
                orElse: () =>
                  Stream.fail(
                    new HttpClientError.HttpClientError({
                      reason: new HttpClientError.DecodeError({
                        request: response.request,
                        response,
                        description: "The event stream stopped receiving heartbeats.",
                      }),
                    }),
                  ),
              }),
            ),
          },
        }) as HttpClientResponse.HttpClientResponse;
      }),
    ),
  );
});

/**
 * The typed client of `api` over the `HttpClient` in context, which supplies
 * the base URL. `problems` are the problems the API declares.
 *
 * Responses run with the services of the context `api` ran in, so a
 * transport's request settings reach every request. A problem of another type
 * fails with `UnknownProblem`, keeping the server's details, and a problem
 * whose `status` disagrees with the response fails as a transport error. An
 * event stream fails when 45 seconds pass without a byte, heartbeat comments
 * included.
 */
export const api = Effect.fnUntraced(function* <
  ApiId extends string,
  Groups extends HttpApiGroup.Constraint,
>(
  api: HttpApi.HttpApi<ApiId, Groups>,
  problems: {
    readonly members: ReadonlyArray<{
      readonly fields: { readonly type: { readonly schema: { readonly literal: string } } };
    }>;
  },
) {
  const known = new Set(problems.members.map((problem) => problem.fields.type.schema.literal));
  return yield* HttpApiClient.makeWith(api, { httpClient: yield* http(known) });
});

/**
 * Commands owned by the enclosing scope. `owned` ends a command with either
 * its caller or the scope. A `mutation` keeps its request key across an
 * uncertain failure, so running it again within `retryWindow` retries the
 * same request, and retires the key on success or rejection. `keyed` keeps
 * the key for a request `identity` instead, so a new Effect for the same
 * request retries it, and a request whose window has passed draws a new key.
 * A `fresh` request draws a new key and replaces the one held for its
 * identity, for a caller that repeats a request it knows is settled. Keys are
 * UUIDv4 strings drawn from `SecureRandom`.
 */
export const commands = Effect.fnUntraced(function* (retryWindow: Duration.Input = "60 seconds") {
  const retryMillis = Duration.toMillis(Duration.fromInputUnsafe(retryWindow));
  const owner = yield* Effect.scope;
  const random = yield* SecureRandom.SecureRandom;
  const owned = <A, E>(effect: Effect.Effect<A, E>): Effect.Effect<A, E | ClientError> =>
    Effect.suspend<A, E | ClientError, never>(() =>
      owner.state._tag === "Closed"
        ? Effect.fail(ClientError.make({ reason: "closed", message: "The client is closed." }))
        : Effect.acquireUseRelease(Effect.forkIn(effect, owner), Fiber.join, Fiber.interrupt),
    );
  const settled = (exit: Exit.Exit<unknown, unknown>) =>
    Exit.isSuccess(exit) ||
    Option.match(Cause.findErrorOption(exit.cause), { onNone: () => false, onSome: isRejection });
  const keys = new Map<string, { readonly key: string; readonly started: number }>();
  return {
    owned,
    keyed: <A, E>(
      identity: string,
      prepare: (key: string) => Effect.Effect<A, E>,
      options: { readonly fresh?: boolean } = {},
    ) =>
      owned(
        Effect.gen(function* () {
          const now = yield* Clock.currentTimeMillis;
          const held = keys.get(identity);
          const entry =
            options.fresh !== true && held !== undefined && now - held.started < retryMillis
              ? held
              : { key: yield* random.uuidV4(), started: now };
          keys.set(identity, entry);
          return yield* prepare(entry.key).pipe(
            Effect.onExit((exit) =>
              Effect.sync(() => {
                if (settled(exit) && keys.get(identity) === entry) {
                  keys.delete(identity);
                }
              }),
            ),
          );
        }),
      ),
    mutation: <A, E>(prepare: (key: string) => Effect.Effect<A, E>) => {
      const semaphore = Semaphore.makeUnsafe(1);
      let command: { effect: Effect.Effect<A, E>; started: number } | undefined;
      return owned(
        semaphore.withPermit(
          Effect.gen(function* () {
            const now = yield* Clock.currentTimeMillis;
            if (command && now - command.started >= retryMillis) {
              return yield* ClientError.make({
                reason: "retry-expired",
                message: "The command's retry window has expired.",
              });
            }
            command ??= { effect: prepare(yield* random.uuidV4()), started: now };
            return yield* command.effect.pipe(
              Effect.onExit((exit) =>
                Effect.sync(() => {
                  if (settled(exit)) {
                    command = undefined;
                  }
                }),
              ),
            );
          }),
        ),
      );
    },
  };
});

/** An event as a typed client decodes it from a stream. */
export interface Event {
  readonly event: string;
  readonly id?: string | undefined;
}

/**
 * Keep a stream connected for as long as the enclosing scope lives.
 *
 * Each connection resumes from the last cursor the stream delivered, and
 * `connected` hears whether it resumes. If `open` discovers a new stream identity,
 * it calls `restart` before opening the replacement with a fresh snapshot. `event` handles each event with
 * whether the connection has passed `ready`. `reset` drops the cursor, so a
 * connection that ends before the fresh snapshot's `ready` starts over. A
 * connection that ends reconnects after a backoff of 250 ms doubling up to
 * 10 s, which `ready` resets, or after the stream's own `retry`.
 * `disconnected` hears every end, with the failure when there was one and
 * whether it is terminal, in which case the loop stops: a defect, or a
 * failure `isTerminal` reports.
 */
const resume = Effect.fnUntraced(function* <A extends Event, E, OpenError, HandleError>(options: {
  readonly open: (
    cursor: string | undefined,
    restart: () => void,
  ) => Effect.Effect<Stream.Stream<A, E>, OpenError>;
  readonly connected?: ((resuming: boolean) => void) | undefined;
  readonly event: (event: A, ready: boolean) => Effect.Effect<void, HandleError>;
  readonly disconnected?:
    | ((failure: Cause.Cause<E | OpenError | HandleError> | null, terminal: boolean) => void)
    | undefined;
}) {
  let cursor: string | undefined;
  let attempt = 0;
  const connect = Effect.suspend(() => {
    options.connected?.(cursor !== undefined);
    let ready = false;
    const restart = () => {
      cursor = undefined;
      options.connected?.(false);
    };
    return Stream.unwrap(options.open(cursor, restart)).pipe(
      Stream.runForEach((event) =>
        Effect.suspend(() => {
          if (event.event === "reset") {
            cursor = undefined;
            ready = false;
          }
          if (event.event === "ready") {
            ready = true;
            attempt = 0;
          }
          return options.event(event, ready).pipe(
            Effect.andThen(
              Effect.sync(() => {
                // Replay changes the retained records too. Resume after the last
                // applied event, even if this connection ends before ready.
                if (event.id !== undefined && (ready || cursor !== undefined)) {
                  cursor = event.id;
                }
              }),
            ),
          );
        }),
      ),
    );
  });
  const run = Effect.gen(function* () {
    while (true) {
      const exit = yield* Effect.exit(connect);
      let retryDelay: number | undefined;
      if (Exit.isFailure(exit)) {
        const error = Cause.findErrorOption(exit.cause);
        if (Option.isSome(error) && Sse.Retry.is(error.value)) {
          retryDelay = Duration.toMillis(error.value.duration);
          options.disconnected?.(null, false);
        } else {
          const terminal = Option.match(error, { onNone: () => true, onSome: isTerminal });
          options.disconnected?.(exit.cause, terminal);
          if (terminal) {
            return;
          }
        }
      } else {
        options.disconnected?.(null, false);
      }
      yield* Effect.sleep(retryDelay ?? Math.min(250 * 2 ** attempt++, 10_000));
    }
  });
  yield* Effect.forkScoped(run);
});

/** How `follow` builds a stream's records into the value its atom holds. */
export interface Following<S, A, E, OpenError, B extends Event> {
  readonly initial: () => S;
  readonly reduce: (state: S, event: B) => S;
  readonly resume: (state: S) => S;
  readonly value: (state: S) => A;
  readonly open: (
    cursor: string | undefined,
    restart: () => void,
  ) => Effect.Effect<Stream.Stream<B, E>, OpenError>;
  /** Hears each event after it applies, with whether its connection has passed `ready`. */
  readonly applied?: ((event: B, ready: boolean, records: S) => void) | undefined;
  /** Hears each connection without a cursor, which starts the records over from `initial`. */
  readonly restarted?: (() => void) | undefined;
  /** Hears a terminal stream failure after it replaces the last successful state. */
  readonly failed?: (() => void) | undefined;
}

/**
 * Follow a stream into an atom for as long as the enclosing scope lives.
 *
 * The atom stays initial until the first `ready`, then holds `value` of the
 * records `reduce` built from the snapshot and every later event. A
 * connection that resumes keeps `resume` of the records, and `reset` starts
 * them over from `initial`. While the stream reconnects, and while the
 * snapshot after a `reset` arrives, the atom keeps its previous value and is
 * `waiting`, so the fresh snapshot replaces it in one step at `ready`. A
 * terminal failure ends the observation with that failure: a local failure, a
 * response that does not match the API, a rejection such as an expired
 * session, or a defect. A `reduce` that throws ends it with `ClientError`
 * reason `invalid-state`. Closing the scope ends it with
 * reason `closed`. `applied` hears every event the records took, so a
 * second consumer of the same stream needs no connection of its own.
 *
 * Read the atom through the registry in context.
 */
export const follow = Effect.fnUntraced(function* <S, A, E, OpenError, B extends Event>(
  options: Following<S, A, E, OpenError, B>,
) {
  const registry = yield* AtomRegistry.AtomRegistry;
  type Error = E | OpenError | ClientError;
  const current = Atom.make<AsyncResult.AsyncResult<A, Error>>(AsyncResult.initial(true));
  yield* Atom.mount(current);
  const publish = (next: AsyncResult.AsyncResult<A, Error>) => registry.set(current, next);
  // A scope that an atom runtime owns closes while its registry is disposed,
  // and the registry then refuses access to its atoms.
  yield* Effect.addFinalizer(() =>
    Effect.ignoreCause(
      Effect.sync(() =>
        publish(
          AsyncResult.failureWithPrevious(
            Cause.fail(ClientError.make({ reason: "closed", message: "The stream is closed." })),
            { previous: Option.some(registry.get(current)) },
          ),
        ),
      ),
    ),
  );
  let state = options.initial();
  yield* resume({
    open: options.open,
    connected: (resuming) => {
      state = resuming ? options.resume(state) : options.initial();
      publish(AsyncResult.waiting(registry.get(current)));
      if (!resuming) {
        options.restarted?.();
      }
    },
    event: (event, ready) =>
      Effect.try({
        try: () => {
          if (event.event === "reset") {
            state = options.initial();
            publish(AsyncResult.waiting(registry.get(current)));
          }
          state = options.reduce(state, event);
          if (ready) {
            publish(AsyncResult.success(options.value(state)));
          }
          options.applied?.(event, ready, state);
        },
        catch: (cause) => ClientError.make({ reason: "invalid-state", message: String(cause) }),
      }),
    disconnected: (failure, terminal) => {
      publish(
        failure === null
          ? AsyncResult.waiting(registry.get(current))
          : AsyncResult.failureWithPrevious(failure, {
              previous: Option.some(registry.get(current)),
              waiting: !terminal,
            }),
      );
      if (terminal) {
        options.failed?.();
      }
    },
  });
  return Atom.readable((get) => {
    if (get.registry !== registry) {
      throw new Error("Use the registry that acquired this stream.");
    }
    return get(current);
  });
});

/**
 * `follow` for consumers that come and go, such as the hosts of one page.
 *
 * Each run of the returned Effect holds the stream until its scope closes,
 * and every holder reads the same atom over one connection. The first holder
 * connects and the last one to leave closes the connection, so a stream that
 * its server serves only while someone follows it stops with its last
 * consumer. A holder that arrives later reads the records the atom already
 * holds.
 */
export const shared = <S, A, E, OpenError, B extends Event>(
  options: Following<S, A, E, OpenError, B>,
) => Effect.map(RcRef.make({ acquire: follow(options) }), RcRef.get);
