/**
 * Reach the runtime's controls and widgets: send control values, model
 * messages, and function calls, and follow the widget state a renderer shows.
 *
 * The shapes are Studio's widget overlay: `studio.widget.send`,
 * `studio.widget.read`, and `custom` events of type
 * `studio.widget-message`. Bodies of widget messages and models stay
 * opaque here. Only the renderer of the runtime's outputs reads them.
 *
 * The notebook's current operations determine whether controls can follow
 * the runtime and send requests. An exported view can limit sends to its
 * recorded controls.
 *
 * @module
 */
import type { NotebookEvent } from "@marimo-studio/protocol/Client";
import type * as S from "@marimo-team/host-protocol/Schemas";
import type { Cause, Scope } from "effect";
import type { SecureRandom } from "effect/crypto";
import type { HttpClient } from "effect/http";

import * as Overlay from "@marimo-studio/protocol/experimental/Widgets";
import * as Operations from "@marimo-studio/protocol/Operations";
import {
  Context,
  Data,
  Effect,
  Exit,
  Latch,
  Layer,
  Option,
  PubSub,
  Queue,
  Schedule,
  Schema,
  Semaphore,
  Stream,
} from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import * as Client from "./Client.ts";
import { hostClient } from "./internal/client.ts";
import * as Notebook from "./Notebook.ts";

/** A request to the runtime's controls and widgets, tagged on `kind`. */
export type Request = typeof Overlay.WidgetRequest.Type;

/** Every control value and open widget model of one runtime. */
export type State = typeof Overlay.WidgetState.Type;

/** Which controls can send, or null when writes are unavailable. */
export type Writes = { readonly controls: ReadonlySet<string> | null } | null;

export const allows = (writes: Writes, request: Request): boolean =>
  writes !== null &&
  (writes.controls === null ||
    request.kind === "set_controls" ||
    (request.kind === "set_values" &&
      Object.keys(request.values).every((id) => writes.controls?.has(id) === true)));

/** What the widget stream reports. */
export type Event = Data.TaggedEnum<{
  Access: { readonly writes: Writes };
  /** Drop the widget state and outstanding edits before following another read. */
  Reset: {};
  /**
   * The widget state as a read returned it. It replaces what a renderer
   * holds, and later messages apply on top of it. A `runtime_id` other than
   * the previous one means the runtime was replaced.
   */
  Synced: { readonly state: State };
  /**
   * One notification from the widgets of `runtimeId`. `requestId` is the key
   * of the `invoke` whose result this is, and null for every other message.
   */
  Message: {
    readonly runtimeId: typeof S.RuntimeId.Type;
    readonly requestId: string | null;
    readonly message: (typeof Overlay.WidgetMessage.Type)["message"];
  };
}>;
export const Event = Data.taggedEnum<Event>();

/** A request this page cannot make. */
export class WidgetsError extends Schema.TaggedError<WidgetsError>()("WidgetsError", {
  reason: Schema.Literals(["unavailable"]),
  message: Schema.String,
}) {}

/** A failure to hand a request to the runtime. */
export type RequestError = WidgetsError | Notebook.CommandError;

export interface Interface {
  /**
   * Hand `request` to the current runtime under the idempotency key `key`,
   * a new key for each request. A request waiting to send fails if the stream
   * disconnects or the runtime or its write permission changes. Pass the
   * `writes` from the `Access` event when the request depends on the access a renderer saw.
   * If omitted, `send` captures the current access. The result of an `invoke`
   * arrives as a message whose `requestId` is `key`. Other messages carry no
   * key. New control values show as the runs they cause.
   */
  readonly send: (
    request: Request,
    key: string,
    writes?: Writes,
  ) => Effect.Effect<void, RequestError>;
  /**
   * Set the controls that variables hold, once this page may send. Resolves
   * when the host accepted the values, then reads the state again, so the
   * controls on the page show them. The host decides which variables hold a
   * control the page shows.
   */
  readonly set: (
    controls: (typeof Overlay.SetControls.Type)["controls"],
  ) => Effect.Effect<void, RequestError>;
  /**
   * The widget state and its changes, until the scope that acquired the
   * service closes. Each run starts with `Access` and replays the latest
   * `Synced` and the messages that followed it, then delivers new events in order.
   * Once `REPLAY_LIMIT` messages followed the latest read, the state is read
   * again, so a new run replays a bounded number of messages.
   */
  readonly messages: Stream.Stream<Event>;
  /**
   * Read the widget state again, without waiting for the answer, which
   * `messages` delivers. The gateway lets a page follow a widget model once
   * something the page shows renders it, and a runtime opens a model before
   * that, so a renderer asks for a read when it mounts a model it holds no
   * state of. Requests made while a read waits to start share it.
   */
  readonly refresh: Effect.Effect<void>;
}

export class Service extends Context.Service<Service, Interface>()(
  "@marimo-studio/notebook/Widgets/Service",
) {}

const refused = Effect.fail(
  WidgetsError.make({
    reason: "unavailable",
    message: "Controls are not available on this page.",
  }),
);

/** Controls render but cannot reach a runtime. */
export const unavailable: Layer.Layer<Service> = Layer.succeed(
  Service,
  Service.of({
    send: () => refused,
    set: () => refused,
    messages: Stream.make(Event.Access({ writes: null })),
    refresh: Effect.void,
  }),
);

type Message = Extract<Event, { readonly _tag: "Message" }>;
type Runtime = typeof S.Runtime.Type;
type Record = typeof S.Notebook.Type;

interface Records {
  readonly notebook: Record | null;
  readonly runtime: Runtime | null;
}

const initial = { notebook: null, runtime: null } satisfies Records;

interface Writer {
  readonly notebookId: typeof S.NotebookId.Type;
  readonly access: NonNullable<Writes>;
  readonly ended: Latch.Latch;
}

const decodeMessage = Schema.decodeUnknownExit(Overlay.WidgetMessage);

/** The most messages that follow a read before the state is read again. */
export const REPLAY_LIMIT = 64;

const uncertain = (error: RequestError) =>
  !Client.isRejection(error) &&
  !Schema.is(Client.ClientError)(error) &&
  !Schema.is(WidgetsError)(error);

// A send retries a failure whose outcome is unknown. It keeps its key, so the
// host's receipt answers a retry of work it already accepted.
const retrySend = {
  while: uncertain,
  schedule: Schedule.exponential("250 millis"),
  times: 3,
} as const;

/**
 * One uninterrupted period of read access to the same runtime. `synced` is the latest
 * read of `runtime`'s widgets with the messages published after it. `held`
 * collects the messages that arrive while a read is outstanding, and is null
 * while none is.
 */
interface Tracked extends Records {
  readonly reader: Latch.Latch | null;
  readonly writer: Writer | null;
  readonly synced: { readonly state: State; readonly since: ReadonlyArray<Message> } | null;
  readonly held: ReadonlyArray<Message> | null;
}

/** A transition's result: the next state, what to publish in order, and whether to ask for a read. */
interface Step {
  readonly tracked: Tracked;
  readonly publish: ReadonlyArray<Event>;
  readonly request: boolean;
}

const step = (tracked: Tracked, publish: ReadonlyArray<Event> = [], request = false): Step => ({
  tracked,
  publish,
  request,
});

/** Every change to `Tracked`, with what each one publishes and whether it asks for a read. */
const transition = {
  received: (tracked: Tracked, message: Message): Step => {
    // An invoke's result answers a call the renderer is waiting on, and no
    // read recovers it.
    if (message.requestId !== null) {
      return step(tracked, [message]);
    }
    if (tracked.held !== null) {
      return step({ ...tracked, held: [...tracked.held, message] });
    }
    // A message before the first read is sent is part of what that read
    // returns, so only one after a read is kept.
    if (tracked.synced === null) {
      return step(tracked);
    }
    const since = [...tracked.synced.since, message];
    return step(
      { ...tracked, synced: { ...tracked.synced, since } },
      [message],
      since.length >= REPLAY_LIMIT,
    );
  },

  reading: (tracked: Tracked): Step => step({ ...tracked, held: [] }),

  read: (tracked: Tracked, reader: Latch.Latch, answer: State | null): Step => {
    if (tracked.reader !== reader) {
      return step(tracked);
    }
    const window = tracked.held ?? [];
    const settled = { ...tracked, held: null };
    if (answer !== null && answer.runtime_id === tracked.runtime?.id) {
      return step(
        { ...settled, synced: { state: answer, since: window } },
        [Event.Synced({ state: answer }), ...window],
        // A full replay needs a new read.
        window.length >= REPLAY_LIMIT,
      );
    }
    if (tracked.synced === null) {
      return step(settled);
    }
    const since = [...tracked.synced.since, ...window];
    // After a refusal, reading again at once would repeat it, so a page whose
    // replay is full forgets its read and waits for the stream's next
    // `ready`, runtime, or completed run to ask again.
    return since.length < REPLAY_LIMIT
      ? step({ ...settled, synced: { ...tracked.synced, since } }, window)
      : step({ ...settled, synced: null }, window);
  },
};

/**
 * The widgets of notebook `notebookId` over the Studio API that the
 * `HttpClient` in context reaches. Its reads and sends last until the scope
 * that runs `make` closes.
 *
 * The adapter follows the notebook stream of the `Notebook` in context for
 * runtimes, runs, and widget messages, so the page holds one connection to
 * the stream. It reads the widget state when it starts on a connected
 * notebook, after every `ready`, after the runtime changes, after each
 * run with origin `runtime` completes, once `REPLAY_LIMIT` messages
 * followed the latest read, and when `refresh` asks. A read whose outcome is
 * unknown is sent again, after 250 ms doubling up to 10 s, until it answers
 * or another read is wanted. A refused read leaves the page without a read
 * until the stream or `refresh` next asks for one. The first of the reads that
 * fail in a row goes to the console. While a read is
 * outstanding it holds back widget messages, then publishes the read as
 * `Synced` followed by the messages it held.
 */
const make = Effect.fnUntraced(function* (
  controls: ReadonlySet<string> | undefined,
): Effect.fn.Return<Interface, never, Requires | Scope.Scope> {
  const client = yield* hostClient;
  const notebook = yield* Notebook.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  const commands = yield* Client.commands();
  const scope = yield* Effect.scope;
  const sends = yield* Semaphore.make(1);
  // Requests for a read. Those made while one is waiting coalesce into it.
  const requests = yield* Queue.sliding<void>(1);
  const subscribers = new Set<Queue.Queue<Event, Cause.Done>>();
  let tracked: Tracked = { ...initial, reader: null, writer: null, synced: null, held: null };

  yield* Effect.addFinalizer(() =>
    Effect.sync(() => {
      for (const queue of subscribers) {
        Queue.endUnsafe(queue);
      }
      subscribers.clear();
    }),
  );

  const request = Effect.asVoid(Queue.offer(requests, undefined));
  const terminal = () => {
    if (scope.state._tag === "Closed") {
      return true;
    }
    const result = registry.get(notebook.state);
    return AsyncResult.isFailure(result) && !result.waiting;
  };

  const applyStep = (next: Step) => {
    const previous = tracked;
    tracked = next.tracked;
    if (previous.reader !== tracked.reader) {
      previous.reader?.openUnsafe();
    }
    if (previous.writer !== tracked.writer) {
      previous.writer?.ended.openUnsafe();
    }
    for (const event of next.publish) {
      for (const queue of subscribers) {
        Queue.offerUnsafe(queue, event);
      }
    }
  };

  const apply = (change: (tracked: Tracked) => Step) =>
    Effect.suspend(() => {
      const next = change(tracked);
      applyStep(next);
      return next.request ? request : Effect.void;
    });

  const writable = (notebookId: Writer["notebookId"], runtimeId: Runtime["id"]) => {
    if (scope.state._tag === "Closed") {
      return false;
    }
    const current = registry.get(notebook.state);
    if (!AsyncResult.isSuccess(current) || current.waiting) {
      return false;
    }
    const { notebook: record, runtime } = current.value;
    return (
      record?.id === notebookId &&
      runtime?.id === runtimeId &&
      runtime.notebook_id === notebookId &&
      runtime.state.status === "ready" &&
      record.operations.includes(Operations.WidgetRead) &&
      record.operations.includes(Operations.WidgetSend)
    );
  };

  const observe = (records: Records, ready: boolean, refresh = false) =>
    apply((tracked) => {
      const { notebook, runtime } = terminal() ? initial : records;
      const sameRuntime =
        notebook?.id === tracked.notebook?.id && runtime?.id === tracked.runtime?.id;
      const reader =
        notebook !== null &&
        runtime?.notebook_id === notebook.id &&
        runtime.state.status === "ready" &&
        notebook.operations.includes(Operations.WidgetRead)
          ? ((sameRuntime ? tracked.reader : null) ?? (ready ? Latch.makeUnsafe() : null))
          : null;
      const readingChanged = reader !== tracked.reader;
      const previous = readingChanged ? null : tracked.writer;
      const allowed = previous?.access.controls;
      let writer: Writer | null = null;
      if (
        ready &&
        reader !== null &&
        notebook !== null &&
        runtime !== null &&
        controls?.size !== 0 &&
        notebook.operations.includes(Operations.WidgetSend) &&
        writable(notebook.id, runtime.id)
      ) {
        const sameControls =
          controls === undefined ||
          (allowed?.size === controls.size && [...controls].every((id) => allowed.has(id)));
        writer =
          previous !== null && sameControls
            ? previous
            : {
                notebookId: notebook.id,
                access: { controls: controls === undefined ? null : new Set(controls) },
                ended: Latch.makeUnsafe(),
              };
      }
      const events: Array<Event> = [];
      if (readingChanged && tracked.reader !== null) {
        events.push(Event.Reset());
      }
      if (writer !== tracked.writer) {
        events.push(Event.Access({ writes: writer?.access ?? null }));
      }
      return step(
        {
          ...tracked,
          notebook,
          runtime,
          reader,
          writer,
          synced: readingChanged ? null : tracked.synced,
          held: readingChanged ? null : tracked.held,
        },
        events,
        reader !== null && (refresh || readingChanged || writer !== tracked.writer),
      );
    });

  let failing = false;
  // A conflict means the runtime went away, which the stream reports too.
  const report = (error: Notebook.CommandError) =>
    Effect.suspend(() => {
      if (failing || (Client.isRejection(error) && error.status === 409)) {
        return Effect.void;
      }
      failing = true;
      return Effect.logWarning(
        "Studio could not read the notebook's widgets. Controls and Lens may be missing.",
        error,
      );
    });

  const read = Effect.gen(function* () {
    const { reader, notebook } = tracked;
    if (reader === null || notebook === null) {
      return;
    }
    yield* apply(transition.reading);
    const exit = yield* Effect.exit(
      commands.owned(client.Notebook.readWidgets({ params: { notebookId: notebook.id } })).pipe(
        Effect.tapError(report),
        Effect.retry({
          while: (error) => uncertain(error) && Queue.sizeUnsafe(requests) === 0,
          schedule: Schedule.min([
            Schedule.exponential("250 millis"),
            Schedule.spaced("10 seconds"),
          ]),
        }),
        Effect.raceFirst(Effect.as(reader.await, null)),
      ),
    );
    failing &&= Exit.isFailure(exit);
    yield* apply((tracked) =>
      transition.read(tracked, reader, Exit.isSuccess(exit) ? exit.value : null),
    );
  });

  // Until `ready`, every widget message predates the read `ready` starts.
  const handle = (event: NotebookEvent, ready: boolean): Effect.Effect<void> => {
    if ("_tag" in event) {
      return Effect.void;
    }
    switch (event.event) {
      case "notebook":
        return observe({ ...tracked, notebook: event.data.notebook }, ready);
      case "runtime":
        return observe({ ...tracked, runtime: event.data.runtime }, ready);
      case "reset":
        return observe(initial, false);
      case "notebook.removed":
        return tracked.notebook?.id === event.data.id ? observe(initial, ready) : Effect.void;
      case "runtime.removed":
        return tracked.runtime?.id === event.data.id
          ? observe({ ...tracked, runtime: null }, ready)
          : Effect.void;
      case "run": {
        // Another client's control write reaches this page only as the
        // runtime run it causes, so each one that completes reads the
        // state again. The renderer keeps fields this page is editing.
        const run = event.data.run;
        return tracked.reader !== null &&
          ready &&
          run.origin.kind === "runtime" &&
          run.state.status === "completed"
          ? request
          : Effect.void;
      }
      case "custom": {
        const runtime = tracked.runtime;
        if (
          event.data.custom.type !== Overlay.MessageType ||
          runtime === null ||
          tracked.reader === null
        ) {
          return Effect.void;
        }
        const call = event.data.request_id ?? null;
        if (call !== null && tracked.writer === null) {
          return Effect.void;
        }
        const decoded = decodeMessage(event.data.custom.data);
        if (Exit.isFailure(decoded)) {
          return Effect.void;
        }
        const message = Event.Message({
          runtimeId: runtime.id,
          requestId: call,
          message: decoded.value.message,
        });
        return ready || message.requestId !== null
          ? apply((tracked) => transition.received(tracked, message))
          : Effect.void;
      }
      default:
        return Effect.void;
    }
  };
  // Subscribe before reading the notebook's state, so no event falls between them.
  const applied = yield* notebook.subscribe;
  yield* Effect.acquireRelease(
    Effect.sync(() =>
      registry.subscribe(notebook.state, (result) => {
        // The atom enters waiting before the widget subscriber can consume replay.
        if (result.waiting && tracked.writer !== null) {
          applyStep(step({ ...tracked, writer: null }, [Event.Access({ writes: null })]));
        }
      }),
    ),
    (unsubscribe) => Effect.sync(unsubscribe),
  );
  const observed = registry.get(notebook.state);
  if (AsyncResult.isSuccess(observed) && !observed.waiting) {
    yield* observe(observed.value, true);
  }
  yield* Effect.forkScoped(Stream.fromQueue(requests).pipe(Stream.runForEach(() => read)));
  yield* Effect.forkScoped(
    Effect.forever(
      Effect.flatMap(PubSub.take(applied), (taken) => {
        switch (taken.kind) {
          case "ready":
            return observe(taken.snapshot, true, true);
          case "event":
            return handle(taken.event, taken.ready);
          case "restarted":
          case "failed":
            return observe(initial, false);
        }
      }),
    ),
  );

  const send: Interface["send"] = (request, key, writes = tracked.writer?.access ?? null) => {
    const { writer, runtime } = tracked;
    if (
      writer === null ||
      runtime === null ||
      writer.access !== writes ||
      !writable(writer.notebookId, runtime.id) ||
      !allows(writes, request)
    ) {
      return refused;
    }
    const dispatch = commands.owned(
      Effect.suspend((): Effect.Effect<Runtime, RequestError> =>
        tracked.writer !== writer ||
        !writable(writer.notebookId, runtime.id) ||
        (controls !== undefined && !allows({ controls }, request))
          ? refused
          : client.Notebook.sendWidget({
              params: { notebookId: writer.notebookId },
              query: { runtimeId: runtime.id },
              headers: { idempotencyKey: key },
              payload: request,
            }),
      ),
    );
    return sends
      .withPermit(dispatch.pipe(Effect.retry(retrySend), Effect.asVoid))
      .pipe(Effect.raceFirst(Effect.andThen(writer.ended.await, refused)));
  };
  const messages = Stream.callback<Event>((queue) =>
    Effect.acquireRelease(
      Effect.sync(() => {
        if (scope.state._tag === "Closed") {
          return void Queue.endUnsafe(queue);
        }
        Queue.offerUnsafe(queue, Event.Access({ writes: tracked.writer?.access ?? null }));
        if (tracked.synced !== null) {
          Queue.offerUnsafe(queue, Event.Synced({ state: tracked.synced.state }));
          for (const message of tracked.synced.since) {
            Queue.offerUnsafe(queue, message);
          }
        }
        subscribers.add(queue);
      }),
      () => Effect.sync(() => subscribers.delete(queue)),
    ),
  );
  const writer = messages.pipe(
    Stream.filter((event) => event._tag === "Access" && event.writes !== null),
    Stream.runHead,
    // The stream ends only once this service has closed.
    Effect.flatMap(Option.match({ onNone: () => refused, onSome: () => Effect.void })),
  );

  return Service.of({
    send,
    set: (controls) =>
      writer.pipe(
        Effect.andThen(
          // Setting an earlier value again is a new request, so it draws a key of its own.
          commands.keyed(
            JSON.stringify(["set_controls", controls]),
            (key) => send({ kind: "set_controls", controls }, key),
            { fresh: true },
          ),
        ),
        Effect.andThen(request),
      ),
    messages,
    refresh: request,
  });
});

type Requires =
  | HttpClient.HttpClient
  | Notebook.Service
  | AtomRegistry.AtomRegistry
  | SecureRandom.SecureRandom;

/**
 * Follow widgets on a ready runtime whose notebook permits `studio.widget.read`.
 * Sends additionally require `studio.widget.send` and respect `controls`,
 * the recorded control ids for the currently shown state, when given.
 */
export const layer = (controls?: ReadonlySet<string>): Layer.Layer<Service, never, Requires> =>
  Layer.effect(Service, make(controls));
