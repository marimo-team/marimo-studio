import * as Browser from "@marimo-studio/hosts/Browser";
import * as FakeWorker from "@marimo-studio/hosts/testing/Worker";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { isTextMediaType } from "@marimo-team/marimo-export";
import { Context, Effect, Layer, Option, Queue, Schema } from "effect";
import { Digest } from "effect/crypto";
import { HttpClient } from "effect/http";

import type { ValueReply } from "../src/testing/Contract.ts";
import type { WireEvent } from "../src/testing/Stream.ts";

import * as Notebook from "../src/Notebook.ts";
import { contract, notebook, Upstream } from "../src/testing/Contract.ts";

const encodeProblem = Schema.encodeSync(Problems.Problem);

// marimo's in-browser host advertises `runtime.execute`, which the browser
// host reads values through, where the suite's host advertises the read.
const advertised = (operations: ReadonlyArray<string>) =>
  operations.map((operation) =>
    operation === "studio.value.read" ? "runtime.execute" : operation,
  );

const decodeJson = Schema.decodeUnknownSync(Schema.Json);
const decodeNotebook = Schema.decodeUnknownOption(
  Schema.Struct({
    notebook: Schema.Struct({ operations: Schema.Array(Schema.String) }),
  }),
);
const decodeRecord = Schema.decodeUnknownSync(
  Schema.Struct({ notebook: Schema.Record(Schema.String, Schema.Json) }),
);

/** `event` as the fake worker writes it, a `notebook` record with its operations translated. */
const translated = (event: WireEvent): FakeWorker.WireEvent => {
  const data = decodeJson(event.data);
  const operations = decodeNotebook(data);
  if (event.event !== "notebook" || Option.isNone(operations)) {
    return { ...event, data };
  }
  const record = decodeRecord(data).notebook;
  return {
    ...event,
    data: {
      notebook: { ...record, operations: advertised(operations.value.notebook.operations) },
    },
  };
};

const ready = (id: string) => ({ event: "ready", id, data: {} });

const variable = (revision: { readonly execution_id: string; readonly update: number }) => ({
  event: "variable",
  data: { variable: { id: "v1", notebook_id: "nb-1", name: "v1", revision } },
});

const decodeCall = Schema.decodeUnknownSync(Schema.Struct({ code: Schema.String }));
const decodeLiteral = Schema.decodeUnknownSync(Schema.fromJsonString(Schema.String));
const decodeRequest = Schema.decodeUnknownSync(
  Schema.fromJsonString(
    Schema.Struct({
      nonce: Schema.String,
      name: Schema.String,
      tokens: Schema.Array(Schema.String),
      accept: Schema.Array(Schema.String),
    }),
  ),
);
const decodeCells = Schema.decodeUnknownOption(
  Schema.Struct({ cells: Schema.Array(Schema.Struct({ id: Schema.String })) }),
);

/** The request the read program decodes, from the scratch code a read sends. */
const requestOf = (body: FakeWorker.WireEvent["data"] | undefined) => {
  const last = decodeCall(body).code.trimEnd().split("\n").at(-1) ?? "";
  const literal = last.slice(last.indexOf(".loads(") + ".loads(".length, -2);
  return decodeRequest(decodeLiteral(literal));
};

/** The bytes of embedded media, which carries text or base64 as marimo embeds it. */
const bytesOf = (media: { readonly mimetype: string; readonly data: string }) =>
  isTextMediaType(media.mimetype)
    ? new TextEncoder().encode(media.data)
    : Uint8Array.from(atob(media.data), (char) => char.charCodeAt(0));

/** The selector that reads variable `name` at the steps `tokens` spell. */
const selectorOf = (name: string, tokens: ReadonlyArray<string>) =>
  name + tokens.map((token) => (/^[0-9]+$/.test(token) ? `[${token}]` : `.${token}`)).join("");

const hex = (bytes: Uint8Array) =>
  Effect.promise(() => crypto.subtle.digest("SHA-256", new Uint8Array(bytes))).pipe(
    Effect.map((digest) =>
      Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join(""),
    ),
  );

// The suite's host is marimo's in-browser host behind a fake worker: its
// notebook stream reaches the page's stream and the browser host's own, and
// the suite's value reads are runs of the read program.
const browser = Layer.effectContext(
  Effect.gen(function* () {
    const worker = yield* FakeWorker.make;
    const client = yield* Browser.make(worker.port, {
      start: {
        pyodide: "https://cdn.test/",
        wheel: "https://page.test/marimo.whl",
        filename: "report.py",
        source: "",
      },
      grant: {
        operations: ["events", "notebook.events", ...notebook.operations],
        values: {},
        rules: [],
        any_value: true,
      },
      cells: null,
    });
    const tracker = (yield* worker.subscribed).id;
    yield* worker.emit(
      tracker,
      translated({ event: "notebook", data: { notebook } }),
      variable({ execution_id: "e1", update: 0 }),
      ready("c-0"),
    );
    yield* worker.ready(tracker);
    const connections = yield* Queue.unbounded<string | null>();
    let newest: string | undefined;
    yield* Effect.forkScoped(
      Effect.forever(
        Effect.gen(function* () {
          const subscription = yield* worker.subscribed;
          if (subscription.stream === "catalog") {
            yield* worker.emit(
              subscription.id,
              translated({ event: "notebook", data: { notebook } }),
              ready("catalog-1"),
            );
            return;
          }
          newest = subscription.id;
          yield* Queue.offer(connections, subscription.cursor);
        }),
      ),
    );
    const page = Effect.suspend(() =>
      newest === undefined
        ? Effect.die(new Error("The page has not opened a notebook stream."))
        : Effect.succeed(newest),
    );
    const read = (reply: ValueReply) =>
      Effect.gen(function* () {
        const call = yield* worker.call;
        const key = call.request.headers["idempotency-key"] ?? "";
        const request = requestOf(call.request.body);
        const sent = {
          name: selectorOf(request.name, request.tokens),
          accept: request.accept.length === 0 ? undefined : request.accept.join(","),
        };
        if (reply.kind === "reject") {
          yield* call.reply(reply.problem.status, encodeProblem(reply.problem));
          return sent;
        }
        yield* call.reply(202, { id: "run-9" });
        // The program answers a read without an explicit type with the
        // runtime's own rendering, and an explicit type with its bytes.
        const native =
          reply.kind === "media" && (request.accept.length === 0 || request.accept.includes("*/*"));
        const [mimetype, bytes] =
          reply.kind === "media"
            ? [reply.media.mimetype, bytesOf(reply.media)]
            : [reply.mimetype, reply.bytes];
        const envelope = {
          kind: "bytes",
          mimetype,
          size: bytes.byteLength,
          sha256: yield* hex(bytes),
          start: 0,
          data: btoa(String.fromCharCode(...bytes)),
          width: null,
          height: null,
        };
        const output =
          native && reply.kind === "media"
            ? reply.media
            : {
                mimetype: "application/json",
                data: JSON.stringify({ read: request.nonce, ...envelope }),
              };
        const run = (status: string) => ({
          event: "run",
          data: { run: { id: "run-9", state: { status } }, request_id: key },
        });
        yield* worker.emit(
          tracker,
          variable(reply.revision),
          run("running"),
          {
            event: "execution",
            data: { execution: { id: "x9", run_id: "run-9", cell_id: null }, request_id: key },
          },
          {
            event: "output",
            data: {
              output: {
                id: "x9:output",
                execution_id: "x9",
                media: output,
              },
              request_id: key,
            },
          },
          run("completed"),
        );
        return sent;
      });
    const upstream: typeof Upstream.Service = {
      connected: Queue.take(connections),
      send: (...events) =>
        Effect.gen(function* () {
          const wire = events.map(translated);
          yield* worker.emit(yield* page, ...wire);
          yield* worker.emit(tracker, ...wire);
        }),
      drop: Effect.flatMap(page, (id) => worker.close(id, "The stream ended.")),
      answer: (reply) =>
        Effect.gen(function* () {
          const call = yield* worker.call;
          if (reply.kind === "reject") {
            yield* call.reply(reply.problem.status, encodeProblem(reply.problem));
          } else {
            const cells = Option.match(decodeCells(call.request.body), {
              onNone: () => [],
              onSome: (body) => body.cells.map((cell) => cell.id),
            });
            yield* call.reply(202, {
              id: `run-${call.request.headers["idempotency-key"]}`,
              notebook_id: "nb-1",
              runtime_id: "rt-1",
              origin: { kind: "cells", cell_ids: cells },
              created_at: "2026-11-24T12:00:00Z",
              state: { status: "queued" },
            });
          }
          return {
            operation: call.request.operation,
            idempotencyKey: call.request.headers["idempotency-key"] ?? "",
          };
        }),
      read,
    };
    return Context.make(HttpClient.HttpClient, client).pipe(Context.add(Upstream, upstream));
  }),
).pipe(Layer.provide(Digest.layerWebCrypto));

const answered = "A worker answers every call it receives, so no reply is lost.";
const sized =
  "The browser host issues each handle for bytes it holds, so a handle's size is their length.";

contract("Notebook.layer over the browser host", Notebook.layer.pipe(Layer.provideMerge(browser)), {
  except: {
    "retries an uncertain command with the same key": answered,
    "fails a handle whose body has another length than its size": sized,
  },
});
