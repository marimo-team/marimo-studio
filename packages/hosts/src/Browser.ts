import type * as Widgets from "@marimo-studio/protocol/experimental/Widgets";
import type { Scope } from "effect";
import type { HttpClientRequest } from "effect/http";

/**
 * The `browser` host: a view page's requests to the Studio API, answered in
 * the page by a worker that runs the notebook in Pyodide.
 *
 * The worker runs marimo's in-browser host, which serves the stable streams
 * and operations. This layer answers the rest as Studio's gateway does: it
 * narrows every `operations` list to the view's grant and refuses what the
 * grant leaves out, reads the values the grant names with the gateway's read
 * program through `runtime.execute`, applying each value's transform and the
 * view's rules, holds the bytes of value handles in the page, and
 * drives controls and widgets through the worker's kernel commands. Widget
 * notifications reach the notebook stream as `custom` widget messages.
 * Streams stay open with a heartbeat comment every 15 seconds.
 *
 * A fatal worker error makes subsequent requests return `no-runtime` with
 * the reason, so clients stop reconnecting.
 *
 * @module
 */
import * as Browser from "@marimo-studio/protocol/Browser";
import { parseAccept } from "@marimo-studio/protocol/experimental/ValueNames";
import { NotAcceptableProblem } from "@marimo-studio/protocol/experimental/Values";
import * as Operations from "@marimo-studio/protocol/Operations";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { DateTime, Deferred, Effect, Layer, Option, Result, Schema, Stream } from "effect";
import { Digest, SecureRandom } from "effect/crypto";
import { HttpClient, HttpServerResponse } from "effect/http";

import type * as Messages from "./internal/browser/messages.ts";

import * as Access from "./internal/browser/access.ts";
import * as Channel from "./internal/browser/channel.ts";
import { readFailure } from "./internal/browser/problems.ts";
import * as R from "./internal/browser/records.ts";
import * as Values from "./internal/browser/values.ts";
import { controlIn, unshown } from "./internal/controls.ts";
import * as Edge from "./internal/edge.ts";
import { match } from "./internal/routes.ts";
import { valueQuery } from "./internal/value-query.ts";
import { widgetSender } from "./internal/widget-sends.ts";

const BASE = "http://browser.invalid/";
const decoder = new TextDecoder();

/** The request's JSON body, or none when it has none. */
const bodyOf = (request: HttpClientRequest.HttpClientRequest): Option.Option<R.Json> => {
  const body = request.body;
  if (body._tag !== "Uint8Array" || body.body.byteLength === 0) {
    return Option.none();
  }
  return R.decodeBody(decoder.decode(body.body));
};

const decodeNotification = Schema.decodeUnknownOption(R.Notification);
const decodeMarimo = Schema.decodeUnknownOption(R.MarimoData);
const decodeRuntime = Schema.decodeUnknownOption(R.RuntimeData);

/** The kernel command that performs a widget request sent under `key`. */
const command = (
  request: Exclude<typeof Widgets.WidgetRequest.Type, typeof Widgets.SetControls.Type>,
  key: string,
): Messages.KernelCommand => {
  switch (request.kind) {
    case "set_values":
      return {
        type: "update-ui-element",
        objectIds: Object.keys(request.values),
        values: Object.values(request.values),
        token: key,
      };
    case "model":
      return {
        type: "model",
        modelId: request.model_id,
        message:
          request.message.kind === "update"
            ? {
                method: "update",
                state: request.message.state,
                bufferPaths: request.message.buffer_paths,
              }
            : { method: "custom", content: request.message.content },
        buffers: request.buffers,
      };
    case "invoke":
      // The call's result names the key of the request that caused it.
      return {
        type: "invoke-function",
        functionCallId: key,
        namespace: request.namespace,
        functionName: request.name,
        args: request.args,
      };
  }
};

export interface Notebook {
  /** Where the worker finds Pyodide, marimo, and the notebook. */
  readonly start: Omit<Messages.Start, "kind">;
  readonly grant: Browser.Configuration["grant"];
  /** The cells whose results the page shows, or null for every cell. */
  readonly cells: ReadonlySet<string> | null;
}

/**
 * The Studio API of a page whose notebook runs behind `port`, under the
 * notebook's grant. Closing the scope stops the worker.
 */
export const make = Effect.fnUntraced(function* (
  port: Messages.Port,
  { start, grant, cells }: Notebook,
): Effect.fn.Return<
  HttpClient.HttpClient,
  never,
  Scope.Scope | SecureRandom.SecureRandom | Digest.Digest
> {
  const channel = yield* Channel.make(port);
  port.postMessage({ kind: "start", ...start });
  const tracker = yield* Values.Tracker.follow(channel);
  const random = yield* SecureRandom.SecureRandom;
  const prefix = `studio-${yield* random.uuidV4()}-`;
  const newKey = Effect.map(random.uuidV4(), (id) => `${prefix}${id}`);
  const own = (key: string) => key.startsWith(prefix);
  const reader = yield* Values.reader(channel, tracker, newKey);
  const media = new Values.MediaStore(tracker);
  const granted: Access.Grant = {
    operations: new Set(grant.operations),
    values: new Map(Object.entries(grant.values)),
    anyValue: grant.any_value,
  };

  const reached = Deferred.await(tracker.ready).pipe(
    Effect.andThen(channel.check),
    Effect.mapBoth({
      onFailure: (error) =>
        Problems.NoRuntimeProblem.make({
          detail: `The notebook worker is unavailable: ${error.message}`,
        }),
      onSuccess: () => Access.access(new Set(tracker.operations), granted),
    }),
  );

  const events = (
    request: HttpClientRequest.HttpClientRequest,
    url: URL,
    stream: Messages.Subscribe["stream"],
    access: Access.Access,
  ) =>
    Effect.gen(function* () {
      const cursor = request.headers["last-event-id"] ?? url.searchParams.get("cursor");
      const selected = yield* Edge.kindsOf(url);
      const kinds =
        selected !== null && access.followsWidgets && selected.has("custom")
          ? new Set([...selected, "marimo"])
          : selected;
      const runId = stream === "notebook" ? url.searchParams.get("run_id") : null;
      const relayed = channel
        .subscribe(stream, cursor, kinds === null ? null : [...kinds].join(","), runId)
        .pipe(
          Stream.mapEffect((item) =>
            item.kind === "frame"
              ? Effect.map(DateTime.nowAsDate, (now) => Access.decide(item.frame, access, own, now))
              : Effect.succeed(undefined),
          ),
          Stream.filter((decided) => decided !== undefined),
          Stream.map(Edge.frame),
          // A stream the worker closes ends, and the client resumes it by cursor.
          Stream.catch(() => Stream.empty),
        );
      return Edge.eventStream(request, relayed);
    });

  const forward = (
    request: HttpClientRequest.HttpClientRequest,
    operation: string,
    params: ReadonlyMap<string, string>,
  ) =>
    Effect.gen(function* () {
      const headers = new Map<string, string>();
      for (const name of ["idempotency-key", "if-match"]) {
        const value = request.headers[name];
        if (value !== undefined) {
          headers.set(name, value);
        }
      }
      const call: Messages.OperationCall = {
        operation,
        params: Object.fromEntries(params),
        headers: Object.fromEntries(headers),
      };
      const body = bodyOf(request);
      const reply = yield* channel
        .call(Option.isSome(body) ? { ...call, body: body.value } : call)
        .pipe(Effect.mapError((error) => Problems.InternalProblem.make({ detail: error.message })));
      return Edge.relay(request, reply.status, reply.body);
    });

  const readValue = (url: URL, access: Access.Access, name: string) =>
    Effect.gen(function* () {
      const query = yield* valueQuery(url.searchParams);
      const requested = parseAccept(query.accept ?? "");
      if ("invalid" in requested) {
        return yield* Problems.InvalidRequestProblem.make({ detail: requested.invalid });
      }
      const value = access.resolve(name);
      if (value === undefined) {
        return yield* Problems.ForbiddenProblem.make({
          detail: `This view does not declare the value ${name}`,
        });
      }
      let accept = value.accept;
      if (requested.types.length > 0 && value.fixed_accept) {
        accept = Access.sharedTypes(value, requested.types);
        if (accept.length === 0) {
          return yield* NotAcceptableProblem.make({
            detail: `${name} answers in ${value.accept.join(", ")}.`,
            available: value.accept,
          });
        }
      } else if (requested.types.length > 0) {
        accept = requested.types;
      }
      const parsed = Values.tokens(value.pointer);
      if (parsed === undefined) {
        return yield* Problems.InvalidRequestProblem.make({
          detail: `${name} has a pointer that is not an RFC 6901 pointer.`,
        });
      }
      const variable = tracker.variable(value.variable);
      if (variable === undefined) {
        return yield* Problems.NotFoundProblem.make({ detail: `No cell binds ${value.variable}` });
      }
      const { revision } = query;
      if (revision !== undefined && !Values.sameRevision(variable.revision, revision)) {
        return yield* Values.revisionConflict();
      }
      if (!tracker.live) {
        return yield* Problems.NoRuntimeProblem.make({ detail: "The notebook has no runtime" });
      }
      const pinned = revision !== undefined;
      const result = yield* reader
        .read(variable, parsed, accept, { transform: value.transform, rules: grant.rules }, pinned)
        .pipe(Effect.result);
      if (pinned && !tracker.holds(variable)) {
        return yield* Values.revisionConflict();
      }
      const read = yield* Effect.fromResult(result);
      const content = read.content;
      // A display size is a member only when the read program gave one.
      const shown = <A extends object>(item: A) =>
        content.metadata === undefined ? item : { ...item, metadata: content.metadata };
      const variableId = variable.id;
      if (content.kind === "media") {
        return {
          variable_id: variableId,
          revision: read.revision,
          accepted: read.accepted,
          value: shown({ kind: "media", media: content.media }),
        };
      }
      const mediaId = media.put({
        variableId,
        revision: read.revision,
        mimetype: content.mimetype,
        bytes: content.bytes,
      });
      if (mediaId === undefined) {
        return yield* readFailure(
          {
            code: "too-large",
            message: `The value has ${content.bytes.byteLength} bytes, more than the page holds`,
          },
          accept,
        );
      }
      return {
        variable_id: variableId,
        revision: read.revision,
        accepted: read.accepted,
        value: shown({
          kind: "handle",
          media_id: mediaId,
          mimetype: content.mimetype,
          size: content.bytes.byteLength,
        }),
      };
    });

  /** Whether a host of the page displays the variable `name` itself. */
  const displays = (name: string) =>
    Array.from(granted.values.values()).some(
      (value) => value.variable === name && value.pointer === "" && value.accept.includes("*/*"),
    );

  const controlOf = (name: string) =>
    Effect.gen(function* () {
      const variable = tracker.variable(name);
      if (variable === undefined) {
        return null;
      }
      const read = yield* reader.read(
        variable,
        [],
        ["text/html"],
        { transform: null, rules: [] },
        false,
      );
      const control = read.content.kind === "media" ? controlIn(read.content.media.data) : null;
      return control !== null && (displays(name) || tracker.shows(control.id, cells))
        ? control
        : null;
    }).pipe(
      // A variable without HTML holds no control.
      Effect.catchIf(Schema.is(NotAcceptableProblem), () => Effect.succeed(null)),
    );

  /** `controls` as the values of the controls its variables hold. */
  const byId = Effect.fnUntraced(function* (
    controls: (typeof Widgets.SetControls.Type)["controls"],
  ) {
    const found = yield* Effect.forEach(
      Object.entries(controls),
      ([name, value]) => Effect.map(controlOf(name), (control) => ({ name, value, control })),
      { concurrency: 1 },
    );
    const values: Record<string, Schema.Json> = {};
    for (const { control } of found) {
      if (control === null) {
        return yield* unshown(controls);
      }
    }
    for (const { name, value, control } of found) {
      const sent = control?.take(value);
      if (control === null || sent === undefined) {
        return yield* Problems.InvalidRequestProblem.make({
          detail: `The control ${name} does not take this value`,
        });
      }
      values[control.id] = sent;
    }
    return { kind: "set_values", values } as const;
  });

  const sendWidget = yield* widgetSender((sent, key, runtimeId) =>
    Effect.gen(function* () {
      const runtime = tracker.runtime;
      if (runtime === undefined || !tracker.live) {
        return yield* Problems.NoRuntimeProblem.make({
          detail: "The notebook has no live runtime",
        });
      }
      if (runtimeId !== undefined && runtime.id !== runtimeId) {
        return yield* Problems.ConflictProblem.make({ detail: "The notebook runtime changed." });
      }
      const payload = sent.kind === "set_controls" ? yield* byId(sent.controls) : sent;
      const reply = yield* channel
        .command(command(payload, key))
        .pipe(Effect.mapError((error) => Problems.InternalProblem.make({ detail: error.message })));
      if (reply.status >= 400) {
        return yield* Edge.Relayed.make(reply);
      }
      if (payload.kind === "set_values" && tracker.runtime?.id === runtime.id) {
        for (const id of Object.keys(payload.values)) {
          tracker.kernelValues.delete(id);
        }
      }
      return HttpServerResponse.jsonUnsafe(runtime.record, { status: 202 });
    }),
  );

  // A new subscription supplies client edits and the current open models.
  const readWidgets = Effect.gen(function* () {
    const { runtime, values, models } = yield* channel
      .subscribe("notebook", null, "runtime,marimo")
      .pipe(
        Stream.takeWhile((item) => item.kind === "frame"),
        Stream.runFold(
          (): Replay => ({ runtime: undefined, values: {}, models: new Map() }),
          (replay, item) => (item.kind === "frame" ? replayed(replay, item.frame) : replay),
        ),
        Effect.mapError((error) => Problems.InternalProblem.make({ detail: error.message })),
      );
    if (runtime === undefined || runtime.status === "ended") {
      return yield* Problems.NoRuntimeProblem.make({ detail: "The notebook has no live runtime" });
    }
    const updates = tracker.runtime?.id === runtime.id ? tracker.kernelValues : [];
    return {
      runtime_id: runtime.id,
      values: { ...values, ...Object.fromEntries(updates) },
      models: [...models.values()],
    };
  });

  const answer = Effect.fnUntraced(function* (
    request: HttpClientRequest.HttpClientRequest,
    url: URL,
    path: ReadonlyArray<string>,
  ) {
    const access = yield* reached;
    const matched = match(request.method, path);
    if (matched === undefined) {
      return yield* Problems.NotFoundProblem.make({ detail: `No route /${path.join("/")}` });
    }
    const { route, params } = matched;
    const refusal = access.check(route.operation);
    if (refusal === "unsupported-operation") {
      return yield* Problems.UnsupportedOperationProblem.make({
        detail: `Studio does not offer ${route.operation}`,
      });
    }
    if (refusal === "forbidden") {
      return yield* Problems.ForbiddenProblem.make({
        detail: `This client may not call ${route.operation}`,
      });
    }
    if (route.operation === "events") {
      return yield* events(request, url, "catalog", access);
    }
    if (params.get("notebook_id") !== tracker.notebookId) {
      return yield* Problems.NotFoundProblem.make({
        detail: `No notebook ${params.get("notebook_id")}`,
      });
    }
    const mediaId = params.get("media_id");
    if (mediaId !== undefined) {
      const held = media.get(mediaId);
      if (held === undefined) {
        return yield* Problems.NotFoundProblem.make({ detail: `No handle ${mediaId}` });
      }
      return Edge.bytes(request, held.bytes, held.mimetype);
    }
    switch (route.operation) {
      case "notebook.events":
        return yield* events(request, url, "notebook", access);
      case Operations.ValueRead:
        return Edge.json(request, yield* readValue(url, access, params.get("name") ?? ""));
      case Operations.WidgetSend:
        return yield* sendWidget(request, url);
      case Operations.WidgetRead:
        return Edge.json(request, yield* readWidgets);
      default:
        return yield* forward(request, route.operation, params);
    }
  });

  return Edge.client(BASE, answer);
});

/** What a widget state read keeps from a fresh subscription's replay. */
interface Replay {
  readonly runtime: { readonly id: string; readonly status: string } | undefined;
  readonly values: Readonly<Record<string, R.Json>>;
  readonly models: ReadonlyMap<string, R.Json>;
}

/** `replay` after `frame`: its runtime, its `kernel-ready` control values, and its open models. */
const replayed = (replay: Replay, frame: R.Frame): Replay => {
  const decoded = Option.getOrUndefined(decodeRuntime(frame.data))?.runtime;
  const runtime =
    decoded === undefined ? replay.runtime : { id: decoded.id, status: decoded.state.status };
  const body = Option.getOrUndefined(decodeMarimo(frame.data))?.marimo;
  const notification = Option.getOrUndefined(decodeNotification(body));
  if (body === undefined || notification === undefined) {
    return { ...replay, runtime };
  }
  const values =
    notification.op === "kernel-ready" ? (notification.ui_values ?? {}) : replay.values;
  const model = notification.model_id;
  const method = notification.message?.method;
  if (notification.op !== "model-lifecycle" || model === undefined) {
    return { runtime, values, models: replay.models };
  }
  const models = new Map(replay.models);
  if (method === "open") {
    models.set(model, body);
  }
  if (method === "close") {
    models.delete(model);
  }
  return { runtime, values, models };
};

/** An API that answers every request `no-runtime` with `detail`. */
const failed = (detail: string): HttpClient.HttpClient =>
  Edge.client(BASE, () => Effect.fail(Problems.NoRuntimeProblem.make({ detail })));

export interface Options {
  /** The configuration's URL, such as `https://example.com/report/_marimo-studio/browser/configuration.json`. */
  readonly configuration: URL;
  /** The cells whose results the page shows, or null for every cell. */
  readonly cells: ReadonlySet<string> | null;
}

const decodeConfiguration = Schema.decodeUnknownEffect(Browser.Configuration);

/**
 * The Studio API of a page whose notebook runs in its browser, from the
 * configuration at `options.configuration`. A configuration that cannot be
 * read answers every request `no-runtime` with the reason. Keys come from the
 * `SecureRandom` the page provides.
 */
export const layer = (
  options: Options,
): Layer.Layer<HttpClient.HttpClient, never, SecureRandom.SecureRandom> =>
  Layer.effect(
    HttpClient.HttpClient,
    Effect.gen(function* () {
      const http = (yield* HttpClient.HttpClient).pipe(HttpClient.filterStatusOk);
      const configuration = yield* http.get(options.configuration.href).pipe(
        Effect.flatMap((response) => response.json),
        Effect.flatMap(decodeConfiguration),
        Effect.result,
      );
      if (Result.isFailure(configuration)) {
        return failed(
          `The configuration at ${options.configuration.href} could not be read: ${String(configuration.failure)}`,
        );
      }
      const value = configuration.success;
      const port: Messages.Port = new Worker(
        new URL("./internal/browser/worker.ts", import.meta.url),
        { type: "module", name: "marimo-studio-browser" },
      );
      return yield* make(port, {
        start: {
          pyodide: value.pyodide,
          wheel: new URL(value.wheel, options.configuration).href,
          filename: value.notebook.filename,
          source: value.notebook.source,
        },
        grant: value.grant,
        cells: options.cells,
      });
    }),
  ).pipe(Layer.provide(Layer.merge(Edge.fetchLayer, Digest.layerWebCrypto)));
