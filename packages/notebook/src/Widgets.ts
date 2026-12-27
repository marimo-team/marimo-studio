/**
 * Reach the runtime's controls and widgets: send control values, model
 * messages, and function calls, and follow the widget state a renderer shows.
 *
 * The shapes are Studio's widget overlay: `studio.widget.send`,
 * `studio.widget.read`, and `custom` events of type
 * `studio.widget-message`. Bodies of widget messages and models stay
 * opaque here. Only the renderer of the runtime's outputs reads them.
 *
 * `layer` serves a page whose notebook permits both widget operations, and
 * may limit its sends to some controls, as an exported view's recorded
 * controls. For a page that may only read the widget state, such as an
 * exported view of one state, controls show the runtime's values and send
 * nothing. `unavailable` serves a page that cannot reach controls: a view
 * without the `controls` capability, or a view of a host Studio did not
 * start.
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

/** What the widget stream reports. */
export type Event = Data.TaggedEnum<{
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
  /** Whether requests can reach a runtime. When false, every `send` fails with `unavailable`. */
  readonly enabled: boolean;
  /**
   * The ids of the controls `send` reaches, or null for every control and
   * widget. A request for any other fails with `unavailable`.
   */
  readonly controls: ReadonlySet<string> | null;
  /**
   * Hand `request` to the runtime under the idempotency key `key`, a new key
   * for each new request. The result of an `invoke` arrives as a message
   * whose `requestId` is `key`. Other messages carry no key, since the
   * runtime does not report which request caused them: new control values
   * show as the runs they cause.
   */
  readonly send: (request: Request, key: string) => Effect.Effect<void, RequestError>;
  /**
   * The widget state and its changes, until the scope that acquired the
   * service closes. Each run of the stream starts with the latest `Synced`
   * and the messages that followed it, then delivers new events in order.
   * Once `REPLAY_LIMIT` messages followed the latest read, the state is read
   * again, so a new run replays a bounded number of messages.
   */
  readonly messages: Stream.Stream<Event>;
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
  Service.of({ enabled: false, controls: null, send: () => refused, messages: Stream.empty }),
);

type Message = Extract<Event, { readonly _tag: "Message" }>;
type Runtime = typeof S.Runtime.Type;

const decodeMessage = Schema.decodeUnknownExit(Overlay.WidgetMessage);

/** The most messages that follow a read before the state is read again. */
export const REPLAY_LIMIT = 64;

const uncertain = (error: Notebook.CommandError) =>
  !Client.isRejection(error) && !Schema.is(Client.ClientError)(error);

// A send retries a failure whose outcome is unknown. It keeps its key, so the
// host's receipt answers a retry of work it already accepted.
const retrySend = {
  while: uncertain,
  schedule: Schedule.exponential("250 millis"),
  times: 3,
} as const;

type NotebookId = typeof S.NotebookId.Type;

/**
 * What the adapter knows of the runtime's widgets. `synced` is the latest
 * read of `runtime`'s widgets with the messages published after it. `held`
 * collects the messages that arrive while a read is outstanding, and is null
 * while none is.
 */
interface Tracked {
  readonly notebookId: NotebookId;
  readonly runtime: Runtime | null;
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

// Drop the read and what followed it. A read on its way starts its window over.
const discarded = (tracked: Tracked): Tracked => ({
  ...tracked,
  synced: null,
  held: tracked.held === null ? null : [],
});

/** Every change to `Tracked`, with what each one publishes and whether it asks for a read. */
const transition = {
  noted: (tracked: Tracked, notebookId: NotebookId): Step => step({ ...tracked, notebookId }),

  // Forget the runtime and what was read of it. When the records start
  // over, the snapshot that follows lists the runtime again while it runs.
  forgot: (tracked: Tracked): Step => step({ ...discarded(tracked), runtime: null }),

  runtime: (tracked: Tracked, next: Runtime, ready: boolean): Step => {
    const previous = tracked.runtime;
    const replaced = previous?.id !== next.id || next.state.status === "ended";
    const became = previous?.state.status !== "ready" && next.state.status === "ready";
    return step(
      { ...(replaced ? discarded(tracked) : tracked), runtime: next },
      [],
      ready && next.state.status === "ready" && (replaced || became),
    );
  },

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

  /** A read of `asked` ended with `answer`, or with null when it failed. */
  read: (tracked: Tracked, asked: Runtime, answer: State | null): Step => {
    const window = tracked.held ?? [];
    const settled = { ...tracked, held: null };
    // A runtime that changed during the read asked for another read.
    const runtime = tracked.runtime;
    if (runtime?.id !== asked.id || runtime.notebook_id !== asked.notebook_id) {
      return step(settled);
    }
    if (answer !== null && answer.runtime_id === asked.id) {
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
 * run with origin `runtime` completes, and once `REPLAY_LIMIT` messages
 * followed the latest read. A read whose outcome is unknown is sent again,
 * after 250 ms doubling up to 10 s, until it answers or another read is
 * wanted. A refused read leaves the page without a read until the stream
 * next asks for one. While a read is outstanding it holds back widget
 * messages, then publishes the read as `Synced` followed by the messages it
 * held.
 */
const make = Effect.fnUntraced(function* (
  notebookId: NotebookId,
  options: { readonly sends: boolean; readonly controls: ReadonlySet<string> | null },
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
  let tracked: Tracked = { notebookId, runtime: null, synced: null, held: null };

  yield* Effect.addFinalizer(() =>
    Effect.sync(() => {
      for (const queue of subscribers) {
        Queue.endUnsafe(queue);
      }
      subscribers.clear();
    }),
  );

  const request = Effect.asVoid(Queue.offer(requests, undefined));

  const apply = (change: (tracked: Tracked) => Step) =>
    Effect.suspend(() => {
      const next = change(tracked);
      tracked = next.tracked;
      for (const event of next.publish) {
        for (const queue of subscribers) {
          Queue.offerUnsafe(queue, event);
        }
      }
      return next.request ? request : Effect.void;
    });

  const read = Effect.gen(function* () {
    const asked = tracked.runtime;
    if (asked === null || asked.state.status !== "ready") {
      return;
    }
    yield* apply(transition.reading);
    const exit = yield* Effect.exit(
      commands
        .owned(client.Notebook.readWidgets({ params: { notebookId: asked.notebook_id } }))
        .pipe(
          Effect.retry({
            while: (error) => uncertain(error) && Queue.sizeUnsafe(requests) === 0,
            schedule: Schedule.min([
              Schedule.exponential("250 millis"),
              Schedule.spaced("10 seconds"),
            ]),
          }),
        ),
    );
    yield* apply((tracked) =>
      transition.read(tracked, asked, Exit.isSuccess(exit) ? exit.value : null),
    );
  });

  // Until `ready`, every widget message predates the read `ready` starts.
  const handle = (event: NotebookEvent, ready: boolean): Effect.Effect<void> => {
    if ("_tag" in event) {
      return Effect.void;
    }
    switch (event.event) {
      case "notebook":
        return apply((tracked) => transition.noted(tracked, event.data.notebook.id));
      case "ready":
        return request;
      case "runtime":
        return apply((tracked) => transition.runtime(tracked, event.data.runtime, ready));
      case "reset":
      case "runtime.removed":
        return apply(transition.forgot);
      case "run": {
        // Another client's control write reaches this page only as the
        // runtime run it causes, so each one that completes reads the
        // state again. The renderer keeps fields this page is editing.
        const run = event.data.run;
        return ready && run.origin.kind === "runtime" && run.state.status === "completed"
          ? request
          : Effect.void;
      }
      case "custom": {
        const runtime = tracked.runtime;
        if (event.data.custom.type !== Overlay.MessageType || runtime === null) {
          return Effect.void;
        }
        const decoded = decodeMessage(event.data.custom.data);
        if (Exit.isFailure(decoded)) {
          return Effect.void;
        }
        const message = Event.Message({
          runtimeId: runtime.id,
          requestId: event.data.request_id ?? null,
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
  const current = Option.getOrUndefined(AsyncResult.value(registry.get(notebook.state)));
  if (current !== undefined && current.notebook !== null) {
    tracked = { ...tracked, notebookId: current.notebook.id, runtime: current.runtime };
    yield* request;
  }
  yield* Effect.forkScoped(Stream.fromQueue(requests).pipe(Stream.runForEach(() => read)));
  yield* Effect.forkScoped(
    Effect.forever(
      Effect.flatMap(PubSub.take(applied), (taken) =>
        taken.kind === "restarted" ? apply(transition.forgot) : handle(taken.event, taken.ready),
      ),
    ),
  );

  const { controls } = options;
  const reaches = (request: Request) =>
    controls === null ||
    (request.kind === "set_values" && Object.keys(request.values).every((id) => controls.has(id)));
  return Service.of({
    enabled: options.sends,
    controls,
    send: (request, key) =>
      options.sends && reaches(request)
        ? sends.withPermit(
            commands
              .owned(
                client.Notebook.sendWidget({
                  params: { notebookId: tracked.notebookId },
                  headers: { idempotencyKey: key },
                  payload: request,
                }),
              )
              .pipe(Effect.retry(retrySend), Effect.asVoid),
          )
        : refused,
    messages: Stream.callback<Event>((queue) =>
      Effect.acquireRelease(
        Effect.sync(() => {
          if (scope.state._tag === "Closed") {
            return void Queue.endUnsafe(queue);
          }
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
    ),
  });
});

type Requires =
  | HttpClient.HttpClient
  | Notebook.Service
  | AtomRegistry.AtomRegistry
  | SecureRandom.SecureRandom;

/**
 * The widgets of `notebook`. When its `operations` include both
 * `studio.widget.send` and `studio.widget.read`, `send` reaches the runtime,
 * limited to `controls` when given. When they include only
 * `studio.widget.read`, the page follows the widget state and sends nothing.
 * Otherwise controls are `unavailable`.
 */
export const layer = (
  notebook: Pick<typeof S.Notebook.Type, "id" | "operations">,
  controls?: ReadonlySet<string>,
): Layer.Layer<Service, never, Requires> => {
  if (!notebook.operations.includes(Operations.WidgetRead)) {
    return unavailable;
  }
  return notebook.operations.includes(Operations.WidgetSend)
    ? Layer.effect(Service, make(notebook.id, { sends: true, controls: controls ?? null }))
    : Layer.effect(Service, make(notebook.id, { sends: false, controls: null }));
};
