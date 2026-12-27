import type * as Overlay from "@marimo-studio/protocol/experimental/Widgets";
import type {
  Event as RecordedEvent,
  MediaValue,
  ReadInfo,
  Recording,
  State as RecordedState,
  StateDescriptor,
  StateReadOptions,
} from "@marimo-team/marimo-export";
import type { HttpClientRequest } from "effect/http";

/**
 * The `snapshot` host: an exported view's requests to the Studio API,
 * answered from the marimo-export recording `marimo-studio export`
 * wrote beside it.
 *
 * Nothing runs behind it. `open` reads the recording with marimo-export's
 * browser reader, which checks each file's size and SHA-256 as it reads it.
 * The recorder held the recording to the byte budgets of the view's plan, so
 * the page reads it without budgets of its own.
 * The page shows one recorded state at a time, first the recording's
 * default. The catalog and notebook streams deliver their recorded
 * snapshots up to `ready`, then stay open with a heartbeat comment every 15
 * seconds. A stream a client resumes with a cursor starts with `reset`, then
 * the snapshot again. A value read names a recorded read, and marimo-export's
 * `state.read(name, { accept })` answers it from the state the page showed
 * when the request arrived: the recorded answer with a media handle, the
 * recorded problem, or `not-acceptable` with the type the recording holds. A
 * value the view declares that the shown state holds no read of, because no
 * variable bound it there, answers `not-found`, as the gateway answers a
 * value whose variable the notebook does not bind. The recording's `VALUES`
 * extension names the declared values. Any other name answers `forbidden`,
 * as the gateway answers a value the view does not declare. The media route answers the handles
 * those reads name, one for each recorded read of each loaded state. The files a
 * state's outputs reference, such as `./@file/1024-chart.png`, sit at their
 * paths beside the entry document, where marimo's renderer trusts them. A
 * recording that cannot be read answers `not-found` with the reason, so a
 * client does not retry it.
 *
 * The catalog's host and notebook records list the operations the page
 * plays back: `studio.value.read`,
 * `studio.widget.read` when it holds widget state, and `studio.widget.send`
 * when an input is a control. A `set_values`
 * request for the shown state's controls answers `202` with the runtime,
 * and the page switches to the state whose inputs match every value sent so
 * far: the host reads the state, then `swap`
 * commits it, and every notebook stream sends `reset` and the new state's
 * snapshot. Values that match no state keep the page on the state it shows
 * and mark it `missing`. Every other mutation answers
 * `unsupported-operation`.
 *
 * @module
 */
import * as Client from "@marimo-studio/protocol/Client";
import { parseAccept } from "@marimo-studio/protocol/experimental/ValueNames";
import * as ValueProblems from "@marimo-studio/protocol/experimental/Values";
import * as Operations from "@marimo-studio/protocol/Operations";
import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { openRecording, RecordingError, valueKey } from "@marimo-team/marimo-export";
import { Effect, Layer, Option, Queue, Schema, Stream } from "effect";
import { HttpClient, HttpServerResponse } from "effect/http";

import { chosen, mentions, unshown } from "./internal/controls.ts";
import * as Edge from "./internal/edge.ts";
import { match } from "./internal/routes.ts";
import { valueQuery } from "./internal/value-query.ts";
import { widgetSender } from "./internal/widget-sends.ts";

/** A failure to read the recording or a file it names. */
export class SnapshotError extends Schema.TaggedError<SnapshotError>()("SnapshotError", {
  message: Schema.String,
}) {}

/**
 * The recording extension that names the values the view declares:
 * `{"names": [...]}`, each a name a page reads a value by.
 */
export const VALUES = "org.marimo.studio.values";

/** A value read as the page sent it. */
export interface Read {
  readonly name: string;
  /** The media types the page accepts, in order, or undefined for the recorded answer. */
  readonly accept: ReadonlyArray<string> | undefined;
  readonly revision?: typeof S.Revision.Encoded | undefined;
}

/** One stream event, as the host sends it. */
export interface Event {
  readonly event: string;
  readonly id?: string | undefined;
  readonly data: unknown;
}

/** A problem a value read answers with, as the host sends it. */
export type Problem = {
  readonly type: string;
  readonly title: string;
  readonly status: number;
  readonly detail?: string;
  /** The types a `not-acceptable` read answers in. */
  readonly available?: ReadonlyArray<string>;
};

/** The answer to a value read: the `ValueAnswer` record, or a problem. */
export type Answer =
  | { readonly kind: "value"; readonly value: unknown }
  | { readonly kind: "problem"; readonly problem: Problem };

/** Media bytes and their type. */
export interface Media {
  readonly mimetype: string;
  readonly bytes: Uint8Array;
}

type WidgetState = typeof Overlay.WidgetState.Encoded;

/** A control whose values select recorded states. */
interface RecordedControl {
  readonly id: string;
  /** Whether it sends the one option it holds in a list, as marimo's dropdown does. */
  readonly dropdown: boolean;
  /** Whether the page shows it, in the output of a cell or as a value it displays. */
  readonly shown: boolean;
}

/** One recorded state, as the page shows it. */
export interface State {
  /** The notebook stream's snapshot, ending at `ready`. */
  readonly notebook: ReadonlyArray<Event>;
  /** The recorded widget state, or null. */
  readonly widgets: WidgetState | null;
  /** Each recorded control, by the input name that selects states. */
  readonly controls: ReadonlyMap<string, RecordedControl>;
  /** The recorded state, which answers its reads. */
  readonly recorded: RecordedState;
  /** The handle the media route answers each recorded read's bytes by, by read name. */
  readonly handles: ReadonlyMap<string, string>;
}

/** The state a page shows. */
export interface Shown {
  /** The name of the recorded state. */
  readonly id: string;
  readonly state: State;
  /** Whether the values sent last select no recorded state, so the page keeps this one. */
  readonly missing: boolean;
}

/** What the page shows, and the switch it waits on while that switch's state loads and commits. */
type Phase =
  | { readonly _tag: "Showing"; readonly shown: Shown }
  | { readonly _tag: "Switching"; readonly shown: Shown; readonly to: string };

/** A recording, the state its page shows, and the switches between states. */
export interface Recorded {
  /** The catalog stream's recorded snapshot. */
  readonly catalog: ReadonlyArray<Event>;
  /** The current state's control IDs, updated in place when a switch commits. */
  readonly controls: ReadonlySet<string>;
  readonly shown: () => Shown;
  /** The recorded widget state, with the values the page sent last. */
  readonly widgets: () => WidgetState | null;
  /** Hear each change to what the page shows. Returns the unsubscribe. */
  readonly subscribe: (listener: (shown: Shown) => void) => () => void;
  /** Give recorded controls `values`, by control id, and switch to the state they select. */
  readonly set: (values: Values) => Promise<void>;
  /**
   * Answer `read` from the state the page shows when it arrives. Rejects
   * with `SnapshotError` when the recording cannot be read.
   */
  readonly read: (read: Read, signal?: AbortSignal) => Promise<Answer>;
  /** The recorded bytes of handle `mediaId`, or undefined. */
  readonly media: (mediaId: string) => Promise<Media | undefined>;
}

/** Control values by control id, as `set_values` sends them. */
export type Values = (typeof Overlay.SetValues.Type)["values"];

type Runtime = typeof S.Runtime.Type;

/** Where the host finds what the page reads: `fromRecorded` of a recording. */
export interface Source {
  /** The catalog stream's recorded snapshot, ending at `ready`. */
  readonly catalog: Effect.Effect<ReadonlyArray<Event>, SnapshotError>;
  /**
   * The notebook stream's snapshot of the state the page shows, then the
   * snapshot of each state the page switches to. Each stream a client opens
   * runs it once.
   */
  readonly notebook: Stream.Stream<ReadonlyArray<Event>, SnapshotError>;
  /** The recorded answer to `read`. */
  readonly read: (read: Read) => Effect.Effect<Answer, SnapshotError>;
  /** The recorded bytes of handle `mediaId`, or undefined. */
  readonly media: (mediaId: string) => Effect.Effect<Media | undefined, SnapshotError>;
  /** The recorded widget state, or null when the recording has none. */
  readonly widgets: Effect.Effect<WidgetState | null, SnapshotError>;
  /**
   * Take control values by control id, and answer the runtime record, or
   * null when the page may not send them.
   */
  readonly send: (values: Values) => Effect.Effect<Runtime | null, SnapshotError>;
  /** The recorded controls of the state the page shows, by variable. */
  readonly controls: Effect.Effect<ReadonlyMap<string, RecordedControl>, SnapshotError>;
}

const BASE = "http://snapshot.invalid/";

const RESET = Edge.frame({ event: "reset", data: {} });

/** The members of `problem` a value read answers with. */
const answered = (problem: {
  readonly type: string;
  readonly title: string;
  readonly status: number;
  readonly detail?: string | undefined;
}): Problem => {
  const { type, title, status, detail } = problem;
  return detail === undefined ? { type, title, status } : { type, title, status, detail };
};

const isObject = Schema.is(Schema.Record(Schema.String, Schema.Unknown));

const frames = (
  events: ReadonlyArray<Event>,
  kinds: ReadonlySet<string> | null,
  runId: string | null,
) => {
  // A snapshot may name an item before its execution.
  const executions = new Set(
    events.flatMap(({ event, data }) => {
      const record = event === "execution" && isObject(data) ? data[event] : undefined;
      return isObject(record) && record["run_id"] === runId ? [record["id"]] : [];
    }),
  );
  return events
    .values()
    .filter(({ event, data }) => {
      if (event === "ready" || event === "reset") {
        return true;
      }
      const selected = kinds === null || kinds.has(event.replace(/\.removed$/, ""));
      if (runId === null) {
        return selected;
      }
      const record = isObject(data) ? data[event] : undefined;
      if (!isObject(record)) {
        return false;
      }
      if (event === "run") {
        return selected && record["id"] === runId;
      }
      if (event === "execution") {
        return selected && executions.has(record["id"]);
      }
      return selected && executions.has(record["execution_id"]);
    })
    .map(Edge.frame)
    .toArray()
    .join("");
};

/**
 * The stream of `snapshots`: the first as it is, or after `reset` for a
 * client that resumes, then `reset` and each later one. It stays open once
 * `snapshots` ends.
 */
const stream = Effect.fnUntraced(function* (
  request: HttpClientRequest.HttpClientRequest,
  url: URL,
  snapshots: Stream.Stream<ReadonlyArray<Event>, SnapshotError>,
  runId: string | null,
) {
  const kinds = yield* Edge.kindsOf(url);
  const resumed = request.headers["last-event-id"] !== undefined || url.searchParams.has("cursor");
  const events = snapshots.pipe(
    Stream.zipWithIndex,
    Stream.map(
      ([snapshot, index]) => (index > 0 || resumed ? RESET : "") + frames(snapshot, kinds, runId),
    ),
    Stream.concat(Stream.never),
  );
  return Edge.eventStream(request, events);
});

const decodeCatalogEvent = Schema.decodeUnknownOption(Client.CatalogEvent);

/** The notebook the recorded catalog lists. */
const notebookOf = (catalog: ReadonlyArray<Event>): string | undefined => {
  for (const recorded of catalog) {
    const event = Option.getOrUndefined(decodeCatalogEvent(recorded));
    if (event !== undefined && !("_tag" in event) && event.event === "notebook") {
      return event.data.notebook.id;
    }
  }
  return undefined;
};

const decodeRuntime = Schema.decodeUnknownOption(Schema.Struct({ runtime: S.Runtime }));
const encodeRuntime = Schema.encodeSync(S.Runtime);

/** The runtime record a recorded notebook stream carries, or null. */
const runtimeOf = (events: ReadonlyArray<Event>): Runtime | null => {
  for (const event of events) {
    if (event.event !== "runtime") {
      continue;
    }
    const decoded = decodeRuntime(event.data);
    if (Option.isSome(decoded)) {
      return decoded.value.runtime;
    }
  }
  return null;
};

/** `controls` as the values of the recorded controls their variables hold. */
const byId = Effect.fnUntraced(function* (
  source: Source,
  controls: (typeof Overlay.SetControls.Type)["controls"],
) {
  const recorded = yield* source.controls;
  const values: Record<string, Json> = {};
  for (const [name, value] of Object.entries(controls)) {
    const control = recorded.get(name);
    if (control === undefined) {
      return null;
    }
    if (!control.shown) {
      return yield* unshown(controls);
    }
    values[control.id] = control.dropdown ? chosen(value) : value;
  }
  return values;
});

const widgetSends = (source: Source) =>
  widgetSender((payload, _key, runtimeId) =>
    Effect.gen(function* () {
      if (runtimeId !== undefined && (yield* source.widgets)?.runtime_id !== runtimeId) {
        return yield* Problems.ConflictProblem.make({ detail: "The notebook runtime changed." });
      }
      let values: Values | null = null;
      if (payload.kind === "set_values") {
        ({ values } = payload);
      } else if (payload.kind === "set_controls") {
        values = yield* byId(source, payload.controls);
      }
      const runtime = values === null ? null : yield* source.send(values);
      if (runtime === null) {
        return yield* Problems.UnsupportedOperationProblem.make({
          detail: "The export recorded no states for these controls.",
        });
      }
      return HttpServerResponse.jsonUnsafe(encodeRuntime(runtime), { status: 202 });
    }),
  );

/** The Studio API answered from `source`. */
export const make = Effect.fnUntraced(function* (source: Source) {
  const send = yield* widgetSends(source);
  const answer = Effect.fnUntraced(function* (
    request: HttpClientRequest.HttpClientRequest,
    url: URL,
    path: ReadonlyArray<string>,
  ) {
    const matched = match(request.method, path);
    if (request.method !== "GET") {
      if (
        matched?.route.operation === Operations.WidgetSend &&
        matched.params.get("notebook_id") === notebookOf(yield* source.catalog)
      ) {
        return yield* send(request, url);
      }
      return yield* Problems.UnsupportedOperationProblem.make({
        detail: "An exported view shows its recorded results and changes nothing.",
      });
    }
    if (matched === undefined) {
      return yield* Problems.NotFoundProblem.make({ detail: `No route /${path.join("/")}` });
    }
    const { route, params } = matched;
    const catalog = yield* source.catalog;
    if (route.operation === "events") {
      return yield* stream(request, url, Stream.make(catalog), null);
    }
    const notebookId = params.get("notebook_id");
    if (notebookId !== notebookOf(catalog)) {
      return yield* Problems.NotFoundProblem.make({ detail: `No notebook ${notebookId}` });
    }
    const mediaId = params.get("media_id");
    if (mediaId !== undefined) {
      const media = yield* source.media(mediaId);
      if (media === undefined) {
        return yield* Problems.NotFoundProblem.make({ detail: `No handle ${mediaId}` });
      }
      return Edge.bytes(request, media.bytes, media.mimetype);
    }
    switch (route.operation) {
      case "notebook.events":
        return yield* stream(request, url, source.notebook, url.searchParams.get("run_id"));
      case Operations.WidgetRead: {
        const state = yield* source.widgets;
        if (state === null) {
          return yield* Problems.UnsupportedOperationProblem.make({
            detail: "The recording holds no widget state.",
          });
        }
        return Edge.json(request, state);
      }
      case Operations.ValueRead: {
        const query = yield* valueQuery(url.searchParams);
        const accept = parseAccept(query.accept ?? "");
        if ("invalid" in accept) {
          return yield* Problems.InvalidRequestProblem.make({ detail: accept.invalid });
        }
        const found = yield* source.read({
          name: params.get("name") ?? "",
          accept: accept.types.length === 0 ? undefined : accept.types,
          revision: query.revision,
        });
        if (found.kind === "problem") {
          return yield* Edge.Relayed.make({ status: found.problem.status, body: found.problem });
        }
        return Edge.json(request, found.value);
      }
      default:
        return yield* Problems.NotFoundProblem.make({ detail: `No route /${path.join("/")}` });
    }
  });
  return Edge.client(BASE, (request, url, path) =>
    answer(request, url, path).pipe(
      Effect.catchTag("SnapshotError", (error) =>
        Effect.fail(Problems.NotFoundProblem.make({ detail: error.message })),
      ),
    ),
  );
});

const failure = (cause: unknown) =>
  Schema.is(SnapshotError)(cause) ? cause : SnapshotError.make({ message: String(cause) });

/** The source of the recording `recorded` loads, for the page's notebook. */
export const fromRecorded = (recorded: Promise<Recorded>): Source => {
  const loaded = Effect.tryPromise({ try: () => recorded, catch: failure });
  return {
    catalog: Effect.map(loaded, (page) => page.catalog),
    notebook: Stream.unwrap(
      Effect.map(loaded, (page) =>
        Stream.callback<ReadonlyArray<Event>>((queue) =>
          Effect.acquireRelease(
            // Read what the page shows and subscribe in one step, so no
            // switch falls between them.
            Effect.sync(() => {
              let id = page.shown().id;
              Queue.offerUnsafe(queue, page.shown().state.notebook);
              return page.subscribe((shown) => {
                if (shown.id === id) {
                  return;
                }
                id = shown.id;
                Queue.offerUnsafe(queue, shown.state.notebook);
              });
            }),
            (unsubscribe) => Effect.sync(unsubscribe),
          ),
        ),
      ),
    ),
    read: (read) =>
      Effect.flatMap(loaded, (page) =>
        Effect.tryPromise({ try: (signal) => page.read(read, signal), catch: failure }),
      ),
    media: (mediaId) =>
      Effect.flatMap(loaded, (page) =>
        Effect.tryPromise({ try: () => page.media(mediaId), catch: failure }),
      ),
    widgets: Effect.map(loaded, (page) => page.widgets()),
    controls: Effect.map(loaded, (page) => page.shown().state.controls),
    send: (values) =>
      Effect.map(loaded, (page) => {
        const ids = Object.keys(values);
        if (page.controls.size === 0 || !ids.every((id) => page.controls.has(id))) {
          return null;
        }
        void page.set(values);
        return runtimeOf(page.shown().state.notebook);
      }),
  };
};

type Json = Schema.Json;

const isNumber = Schema.is(Schema.Number);
/** Whether a recorded control's domain lists its options, each in a list of its own. */
const isListed = Schema.is(
  Schema.Struct({
    kind: Schema.Literal("options"),
    values: Schema.NonEmptyArray(Schema.Array(Schema.Json)),
  }),
);
const isRecord = Schema.is(Schema.Record(Schema.String, Schema.Json));

const rounded = (value: Json): Json => {
  if (isNumber(value)) {
    return Number(value.toPrecision(15));
  }
  if (Array.isArray(value)) {
    return value.map(rounded);
  }
  if (!isRecord(value)) {
    return value;
  }
  const keys = Object.keys(value).sort();
  return Object.fromEntries(keys.map((key) => [key, rounded(value[key] ?? null)]));
};

/** `value` as JSON with sorted keys and numbers rounded to 15 significant digits, as a float step leaves them. */
const roundedKey = (value: Json): string => JSON.stringify(rounded(value));

/**
 * The name of the state each input vector selects: the state recorded with
 * exactly those inputs, else the one state whose inputs round to theirs.
 * Inputs that round to several recorded states select none of them.
 */
const selector = (states: ReadonlyArray<StateDescriptor>) => {
  const exact = new Map<string, string>();
  const near = new Map<string, string | null>();
  for (const entry of states) {
    const name = entry.names[0];
    if (name === undefined) {
      continue;
    }
    const inputs = decodeValues(entry.inputs);
    exact.set(valueKey(entry.inputs), name);
    const key = roundedKey(inputs);
    near.set(key, near.has(key) ? null : name);
  }
  return (inputs: Readonly<Record<string, Json>>): string | undefined =>
    exact.get(valueKey(inputs)) ?? near.get(roundedKey(inputs)) ?? undefined;
};

/** The options of a recorded read in `accept`, or of the recorded answer. */
const readOptions = (
  accept: ReadonlyArray<string> | undefined,
  signal: AbortSignal | undefined,
): StateReadOptions => {
  if (accept === undefined) {
    return signal === undefined ? {} : { signal };
  }
  return signal === undefined ? { accept } : { accept, signal };
};

const revisionConflict = (): Answer => ({
  kind: "problem",
  problem: answered(
    Problems.ConflictProblem.make({ detail: "The value is no longer at the requested revision." }),
  ),
});

/**
 * Answer `read` from `state`: the recorded read's revision and the handle of
 * its bytes, the recorded problem, or `not-acceptable` with the type the
 * recording holds. A value of `declared` that `state` holds nothing for is
 * `not-found`, and any other name `forbidden`. `bytes` holds what each
 * handle's bytes are, once read.
 */
const answerFrom = async (
  state: State,
  declared: ReadonlySet<string>,
  read: Read,
  bytes: Map<string, Promise<MediaValue>>,
  signal: AbortSignal | undefined,
  isCurrent: () => boolean,
): Promise<Answer> => {
  const { recorded, handles } = state;
  const info = recorded.readMeta(read.name);
  const metadata = info ?? recorded.readProblem(read.name);
  const handle = handles.get(read.name);
  if (metadata === undefined) {
    const problem = declared.has(read.name)
      ? Problems.NotFoundProblem.make({
          detail: `No variable binds the value ${read.name} in this recorded state.`,
        })
      : Problems.ForbiddenProblem.make({
          detail: `This view does not declare the value ${read.name}.`,
        });
    return { kind: "problem", problem: answered(problem) };
  }
  const { revision } = read;
  if (
    revision !== undefined &&
    (revision.execution_id !== metadata.revision.executionId ||
      revision.update !== metadata.revision.update)
  ) {
    return revisionConflict();
  }
  let media: MediaValue;
  try {
    media = await recorded.read(read.name, readOptions(read.accept, signal));
  } catch (cause) {
    signal?.throwIfAborted();
    if (!isCurrent()) {
      return revisionConflict();
    }
    if (cause instanceof RecordingError && cause.problem !== undefined) {
      if (cause.code === "read-problem") {
        return { kind: "problem", problem: cause.problem };
      }
      if (cause.code === "not-acceptable") {
        const { detail } = cause.problem;
        const available = cause.available ?? [];
        return {
          kind: "problem",
          problem: {
            ...answered(
              ValueProblems.NotAcceptableProblem.make(
                detail === undefined ? { available } : { detail, available },
              ),
            ),
            available,
          },
        };
      }
    }
    throw cause;
  }
  signal?.throwIfAborted();
  if (!isCurrent()) {
    return revisionConflict();
  }
  if (info === undefined || handle === undefined) {
    throw SnapshotError.make({ message: `The read ${read.name} has no recorded media.` });
  }
  bytes.set(handle, Promise.resolve(media));
  return valueOf(info, handle);
};

/** The `ValueAnswer` record of recorded read `info`, whose bytes `handle` names. */
const valueOf = (info: ReadInfo, handle: string): Answer => {
  const value = {
    kind: "handle",
    media_id: handle,
    mimetype: info.media.mimetype,
    size: info.media.size,
  } as const;
  const { width, height } = info.media;
  return {
    kind: "value",
    value: {
      variable_id: info.variableId,
      revision: { execution_id: info.revision.executionId, update: info.revision.update },
      accepted: info.accepted,
      value:
        width !== undefined && height !== undefined
          ? { ...value, metadata: { width, height } }
          : value,
    },
  };
};

/** A recorded event as the host sends it. */
const eventOf = (event: RecordedEvent): Event =>
  event.id === null
    ? { event: event.kind, data: event.data }
    : { event: event.kind, id: event.id, data: event.data };

/**
 * A recorded catalog event whose host or notebook record lists the
 * operations the page plays back. The recording lists none.
 */
const listing =
  (operations: ReadonlyArray<string>) =>
  (event: RecordedEvent): Event => {
    if (event.kind !== "host" && event.kind !== "notebook") {
      return eventOf(event);
    }
    return Option.match(decodeRecord(event.data[event.kind]), {
      onNone: () => eventOf(event),
      onSome: (record) => ({
        ...eventOf(event),
        data: { [event.kind]: { ...record, operations } },
      }),
    });
  };

const decodeRecord = Schema.decodeUnknownOption(Schema.Record(Schema.String, Schema.Json));

const decodeValues = Schema.decodeUnknownSync(Schema.Record(Schema.String, Schema.Json));

const decodeNames = Schema.decodeUnknownSync(Schema.Struct({ names: Schema.Array(Schema.String) }));

const UNBOUNDED = {
  manifestBytes: Number.MAX_SAFE_INTEGER,
  memberBytes: Number.MAX_SAFE_INTEGER,
  totalBytes: Number.MAX_SAFE_INTEGER,
};

export interface Options {
  /** The URL of the recording's directory, such as `https://example.com/report/`. */
  readonly recording: URL;
  /** The `fetch` the reader reads the recording's files with. */
  readonly fetch?: typeof globalThis.fetch | undefined;
  /**
   * Call `apply` once to commit a switch. It returns false if a newer
   * selection took precedence. Defaults to calling `apply` at once.
   */
  readonly swap?: ((apply: () => boolean) => Promise<void>) | undefined;
}

/**
 * The recording at `options.recording`, each file read once and checked
 * against its digest, with the page on the recording's default state.
 */
export const open = async (options: Options): Promise<Recorded> => {
  const swap = options.swap ?? (async (apply: () => boolean) => void apply());
  let recording: Recording;
  try {
    recording = await openRecording(options.recording, {
      limits: UNBOUNDED,
      fetch:
        options.fetch ??
        ((input, init) => globalThis.fetch(input, { ...init, ...Edge.REQUEST_INIT })),
    });
  } catch (cause) {
    throw SnapshotError.make({
      message: `The recording at ${options.recording.href} could not be read: ${String(cause)}`,
    });
  }
  // Each loaded state's reads get handles in load order, so a handle names
  // one read of one state.
  const media = new Map<string, { readonly state: RecordedState; readonly name: string }>();
  const bytes = new Map<string, Promise<MediaValue>>();
  let loads = 0;
  const hasControls = Object.values(recording.inputs).includes("control");
  const declared = new Set(decodeNames(recording.extension(VALUES)?.data ?? { names: [] }).names);
  const operationsFor = (widgets: WidgetState | null): ReadonlyArray<string> => [
    Operations.ValueRead,
    ...(widgets === null ? [] : [Operations.WidgetRead]),
    ...(widgets !== null && hasControls ? [Operations.WidgetSend] : []),
  ];
  const shown = (recorded: RecordedState): State => {
    const load = loads++;
    const handles = new Map(
      recorded.readNames.map((name, index) => {
        const handle = `${load}-${index}`;
        media.set(handle, { state: recorded, name });
        return [name, handle] as const;
      }),
    );
    const snapshot = recorded.snapshot();
    // The variables a host of the page displays itself, such as a control.
    const displayed = new Set(
      recorded.readNames.flatMap((name) => {
        const read = recorded.readMeta(name);
        return read?.pointer === "" && read.accept.includes("*/*") ? [read.variable] : [];
      }),
    );
    const widgets: WidgetState | null =
      snapshot.widgets === null
        ? null
        : {
            runtime_id: snapshot.widgets.runtimeId,
            values: snapshot.widgets.values,
            models: snapshot.widgets.models,
          };
    return {
      notebook: snapshot.events.map(listing(operationsFor(widgets))),
      widgets,
      recorded,
      handles,
      controls: new Map(
        Object.entries(snapshot.controls).map(([name, { objectId, domain }]) => [
          name,
          {
            id: objectId,
            dropdown: isListed(domain),
            shown:
              displayed.has(name) ||
              snapshot.events.some(
                ({ kind, data }) =>
                  kind === "output" && mentions(JSON.stringify(data["output"]), objectId),
              ),
          },
        ]),
      ),
    } satisfies State;
  };
  const states = new Map<string, Promise<State>>();
  const stateOf = (name: string) => {
    let state = states.get(name);
    if (state === undefined) {
      state = recording
        .state(name)
        .then(shown)
        .catch((cause: unknown) => {
          throw SnapshotError.make({
            message: `State ${name} could not be read: ${String(cause)}`,
          });
        });
      states.set(name, state);
      state.catch(() => states.delete(name));
    }
    return state;
  };
  // A state goes by its first name, whichever alias selects it.
  const defaultEntry = recording.states.find((entry) =>
    entry.names.includes(recording.defaultState),
  );
  const first = defaultEntry?.names[0] ?? recording.defaultState;
  const initial = await stateOf(first);
  const select = selector(recording.states);
  // The one field whose phase crosses the awaits of a switch: the state the
  // page shows, and the switch it waits on. A switch commits only while it
  // is still the phase, so a later choice supersedes it.
  let phase: Phase = { _tag: "Showing", shown: { id: first, state: initial, missing: false } };
  let generation = 0;
  const controls = new Set(Array.from(initial.controls.values(), ({ id }) => id));
  let requested = decodeValues(defaultEntry?.inputs ?? {});
  const listeners = new Set<(shown: Shown) => void>();
  const show = (next: Shown) => {
    if (next.state !== phase.shown.state) {
      generation += 1;
      controls.clear();
      for (const { id } of next.state.controls.values()) {
        controls.add(id);
      }
    }
    phase = { _tag: "Showing", shown: next };
    for (const listener of Array.from(listeners)) {
      listener(next);
    }
  };
  return {
    catalog: recording.catalog.map(listing(operationsFor(initial.widgets))),
    controls,
    shown: () => phase.shown,
    widgets: () => {
      const { widgets, controls } = phase.shown.state;
      if (widgets === null) {
        return null;
      }
      const sent = Array.from(controls, ([name, { id }]) => [id, requested[name]] as const).filter(
        ([, value]) => value !== undefined,
      );
      return { ...widgets, values: { ...widgets.values, ...Object.fromEntries(sent) } };
    },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    set: async (values) => {
      const { shown } = phase;
      // The shown state's bindings name each control the page sends to.
      const names = new Map(Array.from(shown.state.controls, ([name, { id }]) => [id, name]));
      requested = {
        ...requested,
        ...Object.fromEntries(
          Object.entries(values).flatMap(([objectId, value]) => {
            const name = names.get(objectId);
            return name === undefined ? [] : [[name, value] as const];
          }),
        ),
      };
      const name = select(requested);
      if (name === undefined || name === shown.id) {
        const missing = name === undefined;
        if (shown.missing !== missing) {
          show({ ...shown, missing });
        } else {
          phase = { _tag: "Showing", shown };
        }
        return;
      }
      if (phase._tag === "Switching" && phase.to === name) {
        return;
      }
      const switching: Phase = { _tag: "Switching", shown, to: name };
      phase = switching;
      try {
        const state = await stateOf(name);
        if (phase !== switching) {
          return;
        }
        await swap(() => {
          if (phase !== switching) {
            return false;
          }
          show({ id: name, state, missing: false });
          return true;
        });
      } catch {
        // A state the page cannot read keeps the one it shows.
        if (phase === switching) {
          show({ ...switching.shown, missing: true });
        }
      }
    },
    read: (read, signal) => {
      const started = generation;
      return answerFrom(
        phase.shown.state,
        declared,
        read,
        bytes,
        signal,
        () => read.revision === undefined || generation === started,
      );
    },
    media: async (mediaId) => {
      const handle = media.get(mediaId);
      if (handle === undefined) {
        return undefined;
      }
      let held = bytes.get(mediaId);
      if (held === undefined) {
        held = handle.state.read(handle.name);
        bytes.set(mediaId, held);
        held.catch(() => bytes.delete(mediaId));
      }
      const value = await held;
      return { mimetype: value.mimetype, bytes: value.bytes };
    },
  } satisfies Recorded;
};

/** The Studio API of an exported view, answered from the recording `recorded` loads. */
export const layer = (recorded: Promise<Recorded>): Layer.Layer<HttpClient.HttpClient> =>
  Layer.effect(HttpClient.HttpClient, make(fromRecorded(recorded)));
