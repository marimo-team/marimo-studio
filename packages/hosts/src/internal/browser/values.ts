import type * as Browser from "@marimo-studio/protocol/Browser";
/**
 * `studio.value.read` in a `browser` page: marimo-export's read program
 * through `runtime.execute`, as the gateway's host client runs it, with the
 * transform and rules the view declares.
 *
 * A `Tracker` follows the notebook stream from before any read starts. The
 * host runs one run at a time and reports its events in order, so the
 * variable record current when a read's own run starts names the value the
 * program saw, and its revision stamps the read. A variable removed by then
 * answers `not-found`.
 *
 * The program answers an explicit media type in base64 slices, one run each,
 * under marimo's output limit. Every slice rechecks the revision, the size,
 * and the digest of the whole value. A slice of another revision starts the
 * read over. A slice of the same revision whose type, size, or digest
 * differs answers `conflict`: the transform, the rules, or the
 * representation gave other bytes for one value. Every run carries a key
 * with the page host's private prefix, and the page's streams carry none of
 * their events.
 *
 * @module
 */
import type { MediaMetadata } from "@marimo-studio/protocol/experimental/Values";
import type {
  ReadProgramOptions,
  ReadProgramRequest,
} from "@marimo-team/marimo-export/internal/read-program";
import type { Scope } from "effect";

import * as Problems from "@marimo-team/host-protocol/Problems";
import { isTextMediaType } from "@marimo-team/marimo-export";
import { buildReadCode } from "@marimo-team/marimo-export/internal/read-program";
import { Data, Deferred, Duration, Effect, Option, Result, Schema, Stream } from "effect";
import { Digest, SecureRandom } from "effect/crypto";
import { Base64 } from "effect/encoding";

import type { Channel } from "./channel.ts";

import { mentions } from "../controls.ts";
import { Relayed } from "../edge.ts";
import { WorkerError } from "./channel.ts";
import { readFailure } from "./problems.ts";
import * as R from "./records.ts";

/** Byte limits of a read: the whole representation, one slice, and embedded media. */
export const LIMITS = {
  bytes: 64 * 1024 * 1024,
  // Base64 of a slice, in its envelope, stays below marimo's default
  // 8,000,000-byte output limit, past which the output is replaced.
  slice: 4 * 1024 * 1024,
  embed: 1_000_000,
};

/** How long a read may take, including runs queued ahead of it. */
export const DEADLINE = Duration.seconds(300);

/** How many times a read starts over when the value changes between slices. */
export const RESTARTS = 2;

/** The events of one of the page host's own runs, as the tracker saw them. */
interface Watch {
  readonly variableId: string;
  readonly started: Deferred.Deferred<R.Variable | undefined, WorkerError>;
  readonly completed: Deferred.Deferred<void, WorkerError>;
  readonly frames: Array<R.Frame>;
}

const decodeControl = Schema.decodeUnknownOption(
  Schema.Union([
    Schema.Struct({
      op: Schema.Literal("send-ui-element-message"),
      ui_element: Schema.String,
      message: Schema.Struct({
        type: Schema.Literal("marimo-ui-value-update"),
        value: Schema.Json,
      }),
    }),
    Schema.Struct({ op: Schema.Literal("remove-ui-elements"), cell_id: Schema.String }),
  ]),
);

const decodeNotebook = Schema.decodeUnknownOption(R.NotebookData);
const decodeRuntime = Schema.decodeUnknownOption(R.RuntimeData);
const decodeCell = Schema.decodeUnknownOption(R.CellData);
const decodeVariable = Schema.decodeUnknownOption(R.VariableData);
const decodeRemoved = Schema.decodeUnknownOption(R.Removed);
const decodeRun = Schema.decodeUnknownOption(R.RunData);
const decodeExecution = Schema.decodeUnknownOption(R.ExecutionData);
const decodeOutput = Schema.decodeUnknownOption(R.OutputData);
const decodeConsole = Schema.decodeUnknownOption(R.ConsoleData);
const decodeKeyed = Schema.decodeUnknownOption(R.Keyed);
const decodeAccepted = Schema.decodeUnknownOption(R.Accepted);

const notebookOf = (frame: R.Frame) => Option.getOrUndefined(decodeNotebook(frame.data));
const runtimeOf = (frame: R.Frame) => Option.getOrUndefined(decodeRuntime(frame.data));
const variableOf = (frame: R.Frame) => Option.getOrUndefined(decodeVariable(frame.data));
const removedOf = (frame: R.Frame) => Option.getOrUndefined(decodeRemoved(frame.data));
const runOf = (frame: R.Frame) => Option.getOrUndefined(decodeRun(frame.data));
const executionOf = (frame: R.Frame) => Option.getOrUndefined(decodeExecution(frame.data));
const outputOf = (frame: R.Frame) => Option.getOrUndefined(decodeOutput(frame.data));
const consoleOf = (frame: R.Frame) => Option.getOrUndefined(decodeConsole(frame.data));
const keyOf = (frame: R.Frame) => Option.getOrUndefined(decodeKeyed(frame.data));

/** Whether the tracker waits for the stream's snapshot, follows the stream, or saw it end. */
type Phase =
  | { readonly _tag: "Starting" }
  | { readonly _tag: "Following" }
  | { readonly _tag: "Ended"; readonly error: WorkerError };

/**
 * The notebook as one stream reports it: its record, runtime, and variables,
 * and the events of the page host's own runs. Once the stream ends, every
 * watch fails with the reason, as does every later one.
 */
export class Tracker {
  notebookId: string | undefined;
  operations: ReadonlyArray<string> = [];
  /** The `runtime` record as the host sent it, and its status. */
  runtime: { readonly id: string; readonly record: R.Json; readonly status: string } | undefined;
  // A fresh kernel-ready carries client edits. Retained kernel messages
  // replay after it even when they predate those edits. Track their order
  // on the subscription that starts before the page can send a command.
  readonly kernelValues = new Map<string, R.Json>();
  readonly variables = new Map<string, R.Variable>();
  // What the output of each cell execution shows, since a rerun can hold two
  // executions of a cell. The host forgets a scratch execution without saying
  // so, and its output would stay.
  private readonly outputs = new Map<string, string>();
  private readonly cells = new Map<string, string>();
  private readonly executions = new Map<string, string | null>();
  /** Done once the stream's snapshot is in, or failed when the worker never serves one. */
  readonly ready = Deferred.makeUnsafe<void, WorkerError>();
  private phase: Phase = { _tag: "Starting" };
  private readonly watches = new Map<string, Watch>();

  get live() {
    return this.runtime !== undefined && this.runtime.status !== "ended";
  }

  /** Whether the output of one of `cells`, or of any cell without it, shows the control `id`. */
  shows(id: string, cells: ReadonlySet<string> | null): boolean {
    return Array.from(this.outputs).some(([execution, text]) => {
      const cell = this.executions.get(execution) ?? null;
      return (
        cell !== null &&
        (cells === null || cells.has(this.cells.get(cell) ?? "")) &&
        mentions(text, id)
      );
    });
  }

  variable(name: string): R.Variable | undefined {
    for (const variable of this.variables.values()) {
      if (variable.name === name) {
        return variable;
      }
    }
    return undefined;
  }

  holds(variable: R.Variable): boolean {
    return (
      this.phase._tag === "Following" && this.live && this.variable(variable.name) === variable
    );
  }

  /** Follow `channel`'s notebook stream until the scope closes. */
  static readonly follow = Effect.fnUntraced(function* (channel: Channel) {
    const tracker = new Tracker();
    yield* channel
      .subscribe(
        "notebook",
        null,
        "notebook,runtime,cell,variable,run,execution,output,console,marimo",
      )
      .pipe(
        Stream.runForEach((item) =>
          Effect.sync(() =>
            item.kind === "subscribed"
              ? tracker.enter({ _tag: "Following" })
              : tracker.apply(item.frame),
          ),
        ),
        Effect.andThen(
          Effect.fail(WorkerError.make({ message: "The worker closed the notebook's stream." })),
        ),
        Effect.catch((cause) => Effect.sync(() => tracker.enter({ _tag: "Ended", error: cause }))),
        Effect.forkScoped,
      );
    return tracker;
  });

  apply(frame: R.Frame) {
    switch (frame.event) {
      case "notebook": {
        const notebook = notebookOf(frame)?.notebook;
        if (notebook !== undefined) {
          this.notebookId = notebook.id;
          this.operations = notebook.operations;
        }
        break;
      }
      case "runtime": {
        const runtime = runtimeOf(frame)?.runtime;
        const record = frame.data["runtime"];
        if (runtime !== undefined && record !== undefined) {
          if (this.runtime?.id !== runtime.id || runtime.state.status === "ended") {
            this.kernelValues.clear();
          }
          this.runtime = { id: runtime.id, record, status: runtime.state.status };
        }
        break;
      }
      case "runtime.removed":
        this.kernelValues.clear();
        this.runtime = undefined;
        break;
      case "marimo": {
        const control = Option.getOrUndefined(decodeControl(frame.data["marimo"]));
        if (control?.op === "send-ui-element-message") {
          this.kernelValues.set(control.ui_element, control.message.value);
        } else if (control?.op === "remove-ui-elements") {
          for (const id of this.kernelValues.keys()) {
            if (id.startsWith(`${control.cell_id}-`)) {
              this.kernelValues.delete(id);
            }
          }
        }
        break;
      }
      case "cell": {
        const cell = Option.getOrUndefined(decodeCell(frame.data))?.cell;
        if (cell !== undefined) {
          this.cells.set(cell.id, cell.name);
        }
        break;
      }
      case "cell.removed": {
        const removed = removedOf(frame)?.id ?? "";
        this.cells.delete(removed);
        break;
      }
      case "execution": {
        const execution = executionOf(frame)?.execution;
        if (execution !== undefined) {
          this.executions.set(execution.id, execution.cell_id);
          if (execution.cell_id === null) {
            this.outputs.delete(execution.id);
          }
        }
        break;
      }
      case "execution.removed": {
        const removed = removedOf(frame)?.id ?? "";
        this.executions.delete(removed);
        this.outputs.delete(removed);
        break;
      }
      case "output": {
        const output = outputOf(frame)?.output;
        if (output !== undefined && this.executions.get(output.execution_id) !== null) {
          this.outputs.set(output.execution_id, output.media?.data ?? "");
        }
        break;
      }
      case "variable": {
        const variable = variableOf(frame)?.variable;
        const previous = variable === undefined ? undefined : this.variables.get(variable.id);
        if (
          variable !== undefined &&
          (previous?.name !== variable.name || !sameRevision(previous.revision, variable.revision))
        ) {
          this.variables.set(variable.id, variable);
        }
        break;
      }
      case "variable.removed": {
        const removed = removedOf(frame);
        if (removed !== undefined) {
          this.variables.delete(removed.id);
        }
        break;
      }
    }
    const key = keyOf(frame)?.request_id;
    const watch = key === undefined || key === null ? undefined : this.watches.get(key);
    if (watch === undefined) {
      return;
    }
    watch.frames.push(frame);
    const status = frame.event === "run" ? runOf(frame)?.run.state.status : undefined;
    if (status !== undefined && status !== "queued") {
      Deferred.doneUnsafe(watch.started, Effect.succeed(this.variables.get(watch.variableId)));
    }
    if (status === "completed") {
      Deferred.doneUnsafe(watch.completed, Effect.void);
    }
  }

  /** Move to `next`, settling `ready` and, once the stream ends, every watch. */
  private enter(next: Phase) {
    if (this.phase._tag === "Ended") {
      return;
    }
    this.phase = next;
    if (next._tag === "Following") {
      Deferred.doneUnsafe(this.ready, Effect.void);
      return;
    }
    if (next._tag === "Ended") {
      Deferred.doneUnsafe(this.ready, Effect.fail(next.error));
      for (const watch of this.watches.values()) {
        Deferred.doneUnsafe(watch.started, Effect.fail(next.error));
        Deferred.doneUnsafe(watch.completed, Effect.fail(next.error));
      }
    }
  }

  /**
   * Collect the events of the run that `key` submits, until the scope
   * closes. Fails when the stream has ended.
   */
  watch(key: string, variableId: string): Effect.Effect<Watch, WorkerError, Scope.Scope> {
    return Effect.acquireRelease(
      Effect.suspend(() => {
        if (this.phase._tag === "Ended") {
          return Effect.fail(this.phase.error);
        }
        const watch: Watch = {
          variableId,
          started: Deferred.makeUnsafe(),
          completed: Deferred.makeUnsafe(),
          frames: [],
        };
        this.watches.set(key, watch);
        return Effect.succeed(watch);
      }),
      () => Effect.sync(() => this.watches.delete(key)),
    );
  }
}

/** The reference tokens of an RFC 6901 pointer, or undefined when it is not one. */
export const tokens = (pointer: string): ReadonlyArray<string> | undefined => {
  if (pointer === "") {
    return [];
  }
  if (!pointer.startsWith("/")) {
    return undefined;
  }
  const parsed: Array<string> = [];
  for (const token of pointer.slice(1).split("/")) {
    if (/~(?![01])/.test(token)) {
      return undefined;
    }
    parsed.push(token.replaceAll("~1", "/").replaceAll("~0", "~"));
  }
  return parsed;
};

/** What a read answers: embedded media, or bytes for a handle. */
export type Content =
  | { readonly kind: "media"; readonly media: R.Media; readonly metadata?: Shown | undefined }
  | {
      readonly kind: "bytes";
      readonly mimetype: string;
      readonly bytes: Uint8Array<ArrayBuffer>;
      readonly metadata?: Shown | undefined;
    };

/** The size to display an image at, when the read program gives one. */
type Shown = typeof MediaMetadata.Type;

export interface Read {
  readonly revision: R.Revision;
  /** The accept entry that produced the value: its media type, or `*\/*` for the runtime's rendering. */
  readonly accepted: string;
  readonly content: Content;
}

/** The transform a value applies and the rules every read applies, as the grant holds them. */
export interface Sources {
  readonly transform: typeof Browser.Transform.Type | null;
  readonly rules: ReadonlyArray<typeof Browser.Source.Type>;
}

interface Answer {
  readonly revision: R.Revision;
  readonly envelope: R.Envelope | undefined;
  readonly media: R.Media;
}

type Slice = Extract<R.Envelope, { readonly kind: "bytes" }>;

/** A slice of another revision, so the read starts over. */
class Changed extends Data.TaggedError("Changed") {}

export const sameRevision = (a: R.Revision, b: R.Revision) =>
  a.execution_id === b.execution_id && a.update === b.update;

export const revisionConflict = () =>
  Problems.ConflictProblem.make({ detail: "The value is no longer at the requested revision." });

const utf8 = new TextDecoder("utf-8", { fatal: true });

/** The value as text to embed, as the gateway embeds it, or undefined for bytes behind a handle. */
const embedded = (mimetype: string, bytes: Uint8Array) => {
  if (!isTextMediaType(mimetype) || bytes.byteLength > LIMITS.embed) {
    return undefined;
  }
  try {
    return utf8.decode(bytes);
  } catch {
    return undefined;
  }
};

const shown = (slice: Slice): Shown | undefined =>
  slice.width === null || slice.height === null
    ? undefined
    : { width: slice.width, height: slice.height };

const consoleText = (content: typeof R.ConsoleContent.Type): string => {
  if ("text" in content) {
    return content.text;
  }
  if (content.media.mimetype !== "application/vnd.marimo+traceback") {
    return content.media.data;
  }
  // marimo renders a traceback as HTML.
  return (
    new DOMParser().parseFromString(content.media.data, "text/html").documentElement.textContent ??
    ""
  );
};

// A 5xx problem tells a client the outcome is unknown, so it keeps its
// request key and may retry.
const internal = (detail: string) => Problems.InternalProblem.make({ detail });

/** What a read fails with. */
export type ReadProblem =
  | ReturnType<typeof readFailure>
  | Problems.InternalProblem
  | Problems.NotFoundProblem
  | Problems.ConflictProblem
  | Relayed;

export interface Reader {
  readonly read: (
    variable: R.Variable,
    parsed: ReadonlyArray<string>,
    accept: ReadonlyArray<string>,
    sources: Sources,
    pinned: boolean,
  ) => Effect.Effect<Read, ReadProblem>;
}

const programOptions = ({ transform, rules }: Sources): ReadProgramOptions => ({
  transform,
  rules: rules.map(({ language, source, filename }) => ({ language, source, filename })),
});

/** Read values through `runtime.execute` on `channel`, with `newKey` minting each run's key. */
export const reader = Effect.fnUntraced(function* (
  channel: Channel,
  tracker: Tracker,
  newKey: Effect.Effect<string>,
): Effect.fn.Return<Reader, never, Digest.Digest | SecureRandom.SecureRandom> {
  const digest = yield* Digest.Digest;
  const random = yield* SecureRandom.SecureRandom;
  const notebookId = () => tracker.notebookId ?? "";

  const results = (frames: ReadonlyArray<R.Frame>, runId: string) => {
    // Cells that the read's code made run, such as through a state setter,
    // have executions of their own in the same run.
    const scratch = frames
      .map((frame) => executionOf(frame)?.execution)
      .find((execution) => execution?.run_id === runId && execution.cell_id === null)?.id;
    if (scratch === undefined) {
      return undefined;
    }
    let media: R.Media | null = null;
    for (const frame of frames) {
      const output = outputOf(frame)?.output;
      if (output?.execution_id === scratch) {
        media = output.media;
      }
    }
    const console = frames
      .flatMap((frame) => {
        const item = consoleOf(frame)?.console;
        return item?.execution_id === scratch ? [item] : [];
      })
      .sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0))
      .map((item) => consoleText(item.content))
      .join("");
    return { media, console };
  };

  const cancel = (runId: string) =>
    Effect.flatMap(newKey, (key) =>
      channel.notify({
        operation: "runtime.cancel",
        params: { notebook_id: notebookId(), run_id: runId },
        headers: { "idempotency-key": key },
      }),
    );

  const answer = (
    variable: R.Variable,
    request: Pick<ReadProgramRequest, "tokens" | "accept" | "start">,
    revision: R.Revision | undefined,
    pinned: boolean,
    options: ReadProgramOptions,
  ): Effect.Effect<Answer, ReadProblem | Changed> =>
    Effect.scoped(
      Effect.gen(function* () {
        const nonce = (yield* random.uuidV4()).replaceAll("-", "");
        const key = yield* newKey;
        const watch = yield* tracker
          .watch(key, variable.id)
          .pipe(Effect.mapError((error) => internal(error.message)));
        if (pinned && !tracker.holds(variable)) {
          return yield* revisionConflict();
        }
        const code = buildReadCode(
          {
            ...request,
            nonce,
            name: variable.name,
            size: null,
            limit: LIMITS.bytes,
            slice: LIMITS.slice,
          },
          options,
        );
        const reply = yield* channel
          .call({
            operation: "runtime.execute",
            params: { notebook_id: notebookId() },
            headers: { "idempotency-key": key },
            body: { code },
          })
          .pipe(Effect.mapError((error) => internal(error.message)));
        if (reply.status >= 400) {
          return yield* Relayed.make(reply);
        }
        const run = Option.getOrUndefined(decodeAccepted(reply.body));
        if (run === undefined) {
          return yield* internal("The host answered no run");
        }
        const current = yield* Deferred.await(watch.started).pipe(
          Effect.mapError((error) => internal(error.message)),
          Effect.onInterrupt(() => cancel(run.id)),
        );
        if (pinned && (current !== variable || !tracker.holds(variable))) {
          yield* cancel(run.id);
          return yield* revisionConflict();
        }
        if (current === undefined) {
          return yield* Problems.NotFoundProblem.make({
            detail: `Variable ${variable.id} was removed when its cell ran again`,
          });
        }
        if (revision !== undefined && !sameRevision(current.revision, revision)) {
          yield* cancel(run.id);
          return yield* new Changed();
        }
        yield* Deferred.await(watch.completed).pipe(
          Effect.mapError((error) => internal(error.message)),
          Effect.onInterrupt(() => cancel(run.id)),
        );
        if (pinned && !tracker.holds(variable)) {
          return yield* revisionConflict();
        }
        const found = results(watch.frames, run.id);
        if (found === undefined) {
          return yield* internal(`The host retains no execution of run ${run.id}`);
        }
        const envelope =
          found.media?.mimetype === "application/json"
            ? Option.getOrUndefined(R.decodeEnvelope(found.media.data))
            : undefined;
        const own = envelope?.read === nonce ? envelope : undefined;
        if (own === undefined && found.media === null && found.console !== "") {
          return yield* readFailure(
            { code: "read-failed", message: `Reading the value raised:\n${found.console}` },
            request.accept,
          );
        }
        if (own?.kind === "error") {
          return yield* readFailure(own, request.accept);
        }
        // The runtime renders some values, such as None, as nothing.
        const media = found.media ?? { mimetype: "text/plain", data: "" };
        return { revision: current.revision, envelope: own, media };
      }),
    );

  const value = (
    variable: R.Variable,
    tokens: ReadonlyArray<string>,
    accept: ReadonlyArray<string>,
    options: ReadProgramOptions,
    pinned: boolean,
  ): Effect.Effect<Read, ReadProblem | Changed> =>
    Effect.gen(function* () {
      const first = yield* answer(
        variable,
        { tokens, accept, start: 0 },
        undefined,
        pinned,
        options,
      );
      const envelope = first.envelope;
      if (envelope === undefined) {
        // marimo replaces an output past its size limit, which a notebook
        // can lower below a slice's size.
        if (accept.length > 0 && !accept.includes("*/*")) {
          return yield* internal("The host replaced the requested representation");
        }
        return {
          revision: first.revision,
          accepted: "*/*",
          content: { kind: "media", media: first.media },
        };
      }
      if (envelope.kind !== "bytes" || !accept.includes(envelope.mimetype)) {
        return yield* internal("The read program answered another representation");
      }
      const bytes = new Uint8Array(envelope.size);
      let received = 0;
      for (let slice: Slice = envelope; ;) {
        const decoded = Base64.decode(slice.data);
        const chunk = Result.isSuccess(decoded) ? decoded.success : undefined;
        if (
          chunk === undefined ||
          slice.start !== received ||
          chunk.byteLength !== Math.min(envelope.size - received, LIMITS.slice)
        ) {
          return yield* internal("The read program returned a malformed slice");
        }
        bytes.set(chunk, received);
        received += chunk.byteLength;
        if (received === envelope.size) {
          break;
        }
        const later = yield* answer(
          variable,
          { tokens, accept: [envelope.mimetype], start: received },
          first.revision,
          pinned,
          options,
        );
        const following = later.envelope;
        if (following === undefined) {
          return yield* internal("The host replaced a slice of the value");
        }
        if (
          following.kind !== "bytes" ||
          following.mimetype !== envelope.mimetype ||
          following.size !== envelope.size ||
          following.sha256 !== envelope.sha256
        ) {
          // `answer` held the revision, so the same value gave other bytes.
          const source =
            (options.transform ?? null) !== null || (options.rules ?? []).length > 0
              ? "Its transform or rules are nondeterministic"
              : "Its representation is nondeterministic";
          return yield* readFailure(
            {
              code: "nondeterministic",
              message:
                `Reading ${variable.name} returned different bytes for the same value revision. ` +
                `${source}, or the value changed in place.`,
            },
            accept,
          );
        }
        slice = following;
      }
      if ((yield* digest.digestHex(Digest.sha256, bytes)) !== envelope.sha256) {
        return yield* internal("The value's digest disagrees with its bytes");
      }
      const metadata = shown(envelope);
      const mimetype = envelope.mimetype;
      const text = embedded(mimetype, bytes);
      const content: Content =
        text === undefined
          ? { kind: "bytes", mimetype, bytes, metadata }
          : { kind: "media", media: { mimetype, data: text }, metadata };
      return { revision: first.revision, accepted: mimetype, content };
    });

  const read: Reader["read"] = (variable, parsed, accept, sources, pinned) =>
    value(variable, parsed, accept, programOptions(sources), pinned).pipe(
      Effect.retry({ times: RESTARTS, while: (error) => error._tag === "Changed" }),
      Effect.catchTag("Changed", () =>
        Effect.fail(
          Problems.ConflictProblem.make({
            detail: "The value changed during every attempt to read it",
          }),
        ),
      ),
      Effect.timeoutOrElse({
        duration: DEADLINE,
        orElse: () =>
          Effect.fail(
            internal(`The read did not finish within ${Duration.toSeconds(DEADLINE)} seconds`),
          ),
      }),
    );
  return { read };
});

/** Bytes the page holds across every handle. */
export const BUDGET = 256 * 1024 * 1024;

/** Handles the page holds at once. */
export const COUNT = 1024;

export interface Held {
  readonly variableId: string;
  readonly revision: R.Revision;
  readonly mimetype: string;
  readonly bytes: Uint8Array<ArrayBuffer>;
}

/**
 * The bytes behind the handles the page host issues. A handle is released
 * when a later read of its variable holds another revision, unless the
 * tracker's variable record names the handle's revision, so a read that
 * finishes out of order keeps the current revision's handle. The oldest
 * handles go first once the budget or the count is reached.
 */
export class MediaStore {
  private readonly held = new Map<string, Held>();
  private size = 0;
  private issued = 0;
  private readonly tracker: Tracker;

  constructor(tracker: Tracker) {
    this.tracker = tracker;
  }

  /** Hold `held` behind a new handle, or undefined when it exceeds the budget alone. */
  put(held: Held): string | undefined {
    if (held.bytes.byteLength > BUDGET) {
      return undefined;
    }
    const current = this.tracker.variables.get(held.variableId)?.revision;
    for (const [id, other] of this.held) {
      if (
        other.variableId === held.variableId &&
        !sameRevision(other.revision, held.revision) &&
        (current === undefined || !sameRevision(other.revision, current))
      ) {
        this.release(id);
      }
    }
    for (const oldest of this.held.keys()) {
      if (this.size + held.bytes.byteLength <= BUDGET && this.held.size < COUNT) {
        break;
      }
      this.release(oldest);
    }
    const id = `m-${++this.issued}`;
    this.held.set(id, held);
    this.size += held.bytes.byteLength;
    return id;
  }

  get(id: string): Held | undefined {
    return this.held.get(id);
  }

  private release(id: string) {
    const held = this.held.get(id);
    if (held === undefined) {
      return;
    }
    this.held.delete(id);
    this.size -= held.bytes.byteLength;
  }
}
