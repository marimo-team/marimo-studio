/**
 * Follow a notebook's views through the workspace API, and change them.
 *
 * `layer` follows `/api/events` into `state` and sends each command over the
 * `HttpClient` in context, which supplies the API's base URL and the Studio
 * session. Every mutation carries the etag or revision of the record it was
 * built from as `If-Match`. A stale one fails with the API's `412` problem,
 * which carries the record as it now is.
 *
 * @module
 */
import type * as Problems from "@marimo-team/host-protocol/Problems";
import type { Option, Scope } from "effect";
import type { Sse } from "effect/encoding";
import type { HttpClient } from "effect/http";
import type { Atom } from "effect/reactivity";

import * as Client from "@marimo-studio/notebook/Client";
import * as Api from "@marimo-studio/protocol/Workspace";
import { Context, Data, Effect, Filter, Layer, Schedule, Stream } from "effect";
import { SecureRandom } from "effect/crypto";
import { HttpClientError } from "effect/http";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import * as State from "./State.ts";

const workspaceClient = Client.api(Api.ClientApi, Api.Problem);

type Methods = Effect.Success<typeof workspaceClient>["Workspace"];

/** A transport, decoding, protocol, or local failure of one command or read. */
export type CommandError =
  | Effect.Error<ReturnType<Methods[Exclude<keyof Methods, "events">]>>
  | Client.ClientError
  | typeof Api.Problem.Type
  | typeof Problems.UnknownProblem.Type;

/** A failure that can stop the workspace state from following its stream. */
export type StreamError = CommandError | Sse.SseError | Sse.Retry;

/** A document by its view and path. Two addresses of one document are equal. */
export class Address extends Data.Class<{
  readonly view: State.ViewName;
  readonly path: State.DocumentPath;
}> {}

/**
 * The notebook's views and the commands that change them.
 *
 * A mutation retried after a transport or server failure, within the 60
 * second retry window, sends the same `Idempotency-Key`, so the gateway's
 * receipt answers it instead of doing the work twice. The same request is
 * the same operation, record, precondition, and body.
 */
export interface Interface {
  /**
   * The workspace's records, in the registry that acquired the workspace. It
   * stays initial until the first `ready`, and keeps the previous state while
   * the stream reconnects.
   */
  readonly state: Atom.Atom<AsyncResult.AsyncResult<State.State, StreamError>>;
  /** The records `state` holds now, or held before it failed. */
  readonly current: Effect.Effect<Option.Option<State.State>>;
  /** The records `current` reads, now and after each change of `state`. */
  readonly changes: Stream.Stream<State.State>;
  readonly sources: Effect.Effect<typeof Api.SourceList.Type, CommandError>;
  readonly addSource: (input: {
    readonly etag: State.Workspace["etag"];
    readonly request: typeof Api.AddSourceRequest.Type;
  }) => Effect.Effect<void, CommandError>;
  /**
   * Ask the host of the notebook of `name`, or of the default one for null, to
   * open its editor. The page it answers with is the client's to open.
   */
  readonly openSource: (input: {
    readonly etag: State.Workspace["etag"];
    readonly name: string | null;
  }) => Effect.Effect<typeof Api.OpenedSource.Type, CommandError>;
  readonly providers: Effect.Effect<typeof Api.ProviderList.Type, CommandError>;
  readonly starters: Effect.Effect<typeof Api.StarterList.Type, CommandError>;
  /** Create a view against the workspace `etag` the author saw. */
  readonly createView: (input: {
    readonly etag: State.Workspace["etag"];
    readonly request: typeof Api.CreateViewRequest.Type;
  }) => Effect.Effect<State.View, CommandError>;
  /** Rename `view` or make it the default, against its etag. */
  readonly updateView: (input: {
    readonly view: State.View;
    readonly request: typeof Api.UpdateViewRequest.Type;
  }) => Effect.Effect<State.View, CommandError>;
  /** Delete `view`, against its etag. */
  readonly deleteView: (view: State.View) => Effect.Effect<void, CommandError>;
  /** Issue a link that opens `view` once, in a frame or a tab. */
  readonly launchView: (
    view: State.View,
  ) => Effect.Effect<typeof Api.ViewLaunch.Type, CommandError>;
  readonly readDocument: (document: Address) => Effect.Effect<State.DocumentContent, CommandError>;
  /**
   * Replace a document's text, when it still has `revision`. A `retry`
   * resends a write whose answer was lost, under that write's key. Any other
   * write draws a new key, because revisions name their text: an undo and a
   * redo repeat an earlier request whose receipt the gateway still holds.
   */
  readonly writeDocument: (input: {
    readonly document: Address;
    readonly revision: State.DocumentContent["revision"];
    readonly content: string;
    readonly retry: boolean;
  }) => Effect.Effect<State.Document, CommandError>;
}

export class Service extends Context.Service<Service, Interface>()(
  "@marimo-studio/studio/Workspace/Service",
) {}

/**
 * The workspace API's path relative to the shell's document, which works at
 * the root of the Studio origin and below a path token on another origin.
 */
export const API_PATH = `${Api.BASE_PATH.slice(1)}/`;

/** The URL of a starter's preview image, relative to the shell's document. */
export const starterPreviewPath = (starter: typeof Api.Starter.Type): string | null =>
  starter.preview === null
    ? null
    : `${API_PATH}starters/${encodeURIComponent(starter.id)}/preview?etag=${encodeURIComponent(starter.preview)}`;

// A document may have no further stream updates after a lost read. Launch
// links are single use, so each attempt must request a fresh key.
const retryTransport = <A>(request: Effect.Effect<A, CommandError>) =>
  Effect.retry(request, {
    while: (error) =>
      HttpClientError.isHttpClientError(error) && error.reason._tag === "TransportError",
    times: 4,
    schedule: Schedule.exponential("200 millis"),
  });

export const make: Effect.Effect<
  Interface,
  never,
  HttpClient.HttpClient | AtomRegistry.AtomRegistry | SecureRandom.SecureRandom | Scope.Scope
> = Effect.gen(function* () {
  const client = yield* workspaceClient;
  const commands = yield* Client.commands();
  const random = yield* SecureRandom.SecureRandom;
  const registry = yield* AtomRegistry.AtomRegistry;
  const state = yield* Client.follow({
    initial: State.initial,
    reduce: State.reduce,
    resume: (state: State.State) => state,
    value: (state: State.State) => state,
    open: (cursor) => client.Workspace.events({ headers: cursor === undefined ? {} : { cursor } }),
  });
  const keyed = <A, E>(
    request: ReadonlyArray<unknown>,
    send: (idempotencyKey: string) => Effect.Effect<A, E>,
    options?: { readonly fresh?: boolean },
  ) => commands.keyed(JSON.stringify(request), send, options);

  return Service.of({
    state,
    current: Effect.sync(() => AsyncResult.value(registry.get(state))),
    changes: AtomRegistry.toStream(registry, state).pipe(
      Stream.filterMap(Filter.fromPredicateOption(AsyncResult.value)),
    ),
    sources: commands.owned(client.Workspace.listSources()),
    addSource: ({ etag, request }) =>
      keyed(["source.add", etag, request], (idempotencyKey) =>
        client.Workspace.addSource({
          headers: { idempotencyKey, ifMatch: etag },
          payload: request,
        }),
      ),
    // Each click opens the editor of its own.
    openSource: ({ etag, name }) =>
      random.uuidV4().pipe(
        Effect.flatMap((idempotencyKey) =>
          commands.owned(
            client.Workspace.openSource({
              headers: { idempotencyKey, ifMatch: etag },
              payload: { name },
            }),
          ),
        ),
      ),
    providers: commands.owned(client.Workspace.listProviders()),
    starters: commands.owned(client.Workspace.listStarters()),
    createView: ({ etag, request }) =>
      keyed(["view.create", etag, request], (idempotencyKey) =>
        client.Workspace.createView({
          headers: { idempotencyKey, ifMatch: etag },
          payload: request,
        }),
      ),
    updateView: ({ view, request }) =>
      keyed(["view.update", view.name, view.etag, request], (idempotencyKey) =>
        client.Workspace.updateView({
          params: { viewName: view.name },
          headers: { idempotencyKey, ifMatch: view.etag },
          payload: request,
        }),
      ),
    deleteView: (view) =>
      keyed(["view.delete", view.name, view.etag], (idempotencyKey) =>
        client.Workspace.deleteView({
          params: { viewName: view.name },
          headers: { idempotencyKey, ifMatch: view.etag },
        }),
      ),
    // Each launch draws a key of its own: a launch link opens its view once.
    launchView: (view) =>
      random.uuidV4().pipe(
        Effect.flatMap((idempotencyKey) =>
          commands.owned(
            client.Workspace.launchView({
              params: { viewName: view.name },
              headers: { idempotencyKey, ifMatch: view.etag },
            }),
          ),
        ),
        retryTransport,
      ),
    readDocument: ({ view, path }) =>
      commands
        .owned(client.Workspace.readDocument({ params: { viewName: view, path } }))
        .pipe(retryTransport),
    writeDocument: ({ document, revision, content, retry }) =>
      keyed(
        ["document.write", document.view, document.path, revision, content],
        (idempotencyKey) =>
          client.Workspace.writeDocument({
            params: { viewName: document.view, path: document.path },
            headers: { idempotencyKey, ifMatch: revision },
            payload: { content },
          }),
        { fresh: !retry },
      ),
  });
});

/** The workspace of the API the `HttpClient` in context reaches. */
export const layer: Layer.Layer<
  Service,
  never,
  HttpClient.HttpClient | AtomRegistry.AtomRegistry | SecureRandom.SecureRandom
> = Layer.effect(Service, make);
