import { layer } from "@effect/vitest";
import { Effect, Exit, Fiber, Layer, Schema, Scope, Stream } from "effect";
import { Digest, SecureRandom } from "effect/crypto";
import { HttpBody, HttpClient, HttpClientRequest } from "effect/http";
import { TestClock } from "effect/testing";
import { JSDOM } from "jsdom";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { expect, vi } from "vite-plus/test";

import * as Browser from "../src/Browser.ts";
import * as FakeWorker from "../src/testing/Worker.ts";
import { filtered, retries } from "./transport-contract.ts";

const MARIMO_OPERATIONS = [
  "notebook.edit",
  "notebook.save",
  "runtime.run",
  "input.reply",
  "runtime.execute",
  "runtime.interrupt",
  "runtime.cancel",
];
const API = "notebooks/nb-1";
const start = {
  pyodide: "https://cdn.test/pyodide/",
  wheel: "https://view.test/wheels/marimo.whl",
  filename: "report.py",
  source: "import marimo",
};

const notebook = {
  event: "notebook",
  data: {
    notebook: {
      id: "nb-1",
      project_id: "p1",
      path: null,
      name: "report.py",
      operations: MARIMO_OPERATIONS,
      modified_at: null,
    },
  },
};
const runtime = {
  event: "runtime",
  data: {
    runtime: {
      id: "rt-1",
      notebook_id: "nb-1",
      marimo_version: "0.0.0",
      created_at: "2026-11-24T12:00:00Z",
      state: { status: "ready" },
    },
  },
};
const variable = {
  event: "variable",
  data: {
    variable: {
      id: "v1",
      notebook_id: "nb-1",
      name: "metrics",
      revision: { execution_id: "e1", update: 0 },
    },
  },
};

interface Grant {
  readonly operations?: ReadonlyArray<string>;
  readonly values?: Browser.Notebook["grant"]["values"];
  readonly rules?: Browser.Notebook["grant"]["rules"];
  readonly cells?: Browser.Notebook["cells"];
}

/**
 * The browser host over a fake worker whose notebook stream reports the
 * notebook, its runtime, and variable `v1`, until the scope closes.
 */
const started = Effect.fnUntraced(function* (grant: Grant = {}, offered = MARIMO_OPERATIONS) {
  const worker = yield* FakeWorker.make;
  const client = yield* Browser.make(worker.port, {
    start,
    grant: {
      // Every view's grant names the two streams.
      operations: [
        "events",
        "notebook.events",
        ...(grant.operations ?? [...MARIMO_OPERATIONS, "studio.value.read"]),
      ],
      values: grant.values ?? {},
      rules: grant.rules ?? [],
      any_value: grant.values === undefined,
    },
    cells: grant.cells ?? null,
  });
  const tracking = yield* worker.subscribed;
  yield* worker.emit(
    tracking.id,
    { ...notebook, data: { notebook: { ...notebook.data.notebook, operations: offered } } },
    runtime,
    variable,
    {
      event: "ready",
      id: "c-1",
      data: {},
    },
  );
  yield* worker.ready(tracking.id);
  const http = client.pipe(HttpClient.mapRequestInput(HttpClientRequest.prependUrl("/")));
  return { worker, http, tracker: tracking.id };
});

const text = <E>(stream: Stream.Stream<Uint8Array, E>, until: string) =>
  stream.pipe(
    Stream.decodeText,
    Stream.scan(
      () => "",
      (all, chunk) => all + chunk,
    ),
    Stream.takeUntil((all) => all.includes(until)),
    Stream.runLast,
    Effect.map((all) => (all._tag === "Some" ? all.value : "")),
  );

const json = <E>(response: { readonly json: Effect.Effect<unknown, E> }) => response.json;

const send = (http: HttpClient.HttpClient, key: string, values: Record<string, number>) =>
  http.post(`${API}/runtime/studio/widgets/send`, {
    headers: { "idempotency-key": key },
    body: HttpBody.jsonUnsafe({ kind: "set_values", values }),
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
      start: Schema.Number,
      transform: Schema.NullOr(
        Schema.Struct({ source: Schema.String, call: Schema.NullOr(Schema.String) }),
      ),
      rules: Schema.Array(Schema.Struct({ source: Schema.String, filename: Schema.String })),
    }),
  ),
);
const decodeHandle = Schema.decodeUnknownEffect(
  Schema.Struct({
    value: Schema.Struct({
      kind: Schema.Literal("handle"),
      media_id: Schema.String,
      mimetype: Schema.String,
      size: Schema.Number,
    }),
  }),
);

/** The scratch code a read sends, and the request its read program decodes. */
const requestOf = (body: FakeWorker.WireEvent["data"] | undefined) => {
  const code = decodeCall(body).code;
  const last = code.trimEnd().split("\n").at(-1) ?? "";
  const literal = last.slice(last.indexOf(".loads(") + ".loads(".length, -2);
  return { code, request: decodeRequest(decodeLiteral(literal)) };
};

const digestOf = (bytes: Uint8Array) => createHash("sha256").update(bytes).digest("hex");

const base64 = (bytes: Uint8Array) => Buffer.from(bytes).toString("base64");

interface Placement {
  readonly start?: number;
  readonly slice?: number;
  readonly width?: number | null;
  readonly height?: number | null;
}

/** The read program's answer for `slice` bytes of `bytes` from `start`, digested as `sha256`. */
const sliceOf = (
  mimetype: string,
  bytes: Uint8Array,
  { start = 0, slice = bytes.byteLength, width = null, height = null }: Placement = {},
  sha256 = digestOf(bytes),
) => ({
  kind: "bytes",
  mimetype,
  size: bytes.byteLength,
  sha256,
  start,
  data: base64(bytes.subarray(start, start + slice)),
  width,
  height,
});

/**
 * Answer the next value read: the worker accepts the scratch run, starts it,
 * and reports its execution's output, an envelope of the read program. With
 * `rerun`, the variable's cell runs again just before the read's run starts.
 */
const answerRead = (
  worker: FakeWorker.Interface,
  tracker: string,
  envelope: (request: { readonly start: number }) => Record<string, Schema.Json>,
  rerun?: { readonly execution: string; readonly afterStart?: boolean },
) =>
  Effect.gen(function* () {
    const call = yield* worker.call;
    const key = call.request.headers["idempotency-key"] ?? "";
    const { code, request } = requestOf(call.request.body);
    yield* call.reply(202, { id: "run-9" });
    const runEvent = (status: string) => ({
      event: "run",
      data: { run: { id: "run-9", state: { status } }, request_id: key },
    });
    const changed =
      rerun === undefined
        ? []
        : [
            {
              event: "variable",
              data: {
                variable: {
                  ...variable.data.variable,
                  revision: { execution_id: rerun.execution, update: 0 },
                },
              },
            },
          ];
    yield* worker.emit(
      tracker,
      ...(rerun?.afterStart ? [] : changed),
      runEvent("running"),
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
            media: {
              mimetype: "application/json",
              data: JSON.stringify({ read: request.nonce, ...envelope(request) }),
            },
          },
          request_id: key,
        },
      },
      ...(rerun?.afterStart ? changed : []),
      runEvent("completed"),
    );
    return { call: call.request, code, request };
  });

/** The bytes behind the handle a read answered. */
const held = (http: HttpClient.HttpClient, answer: unknown) =>
  Effect.gen(function* () {
    const value = yield* decodeHandle(answer);
    const media = yield* http.get(`${API}/studio/media/${value.value.media_id}`);
    return { value, status: media.status, bytes: new Uint8Array(yield* media.arrayBuffer) };
  });

// Slices of the read program are 4 MiB.
const SLICE = 4 * 1024 * 1024;

const pattern = (length: number, period: number) => {
  const bytes = new Uint8Array(length);
  for (let at = 0; at < length; at++) {
    bytes[at] = at % period;
  }
  return bytes;
};

const ARROW = "application/vnd.apache.arrow.stream";

const READ_PROBLEMS: {
  readonly cases: ReadonlyArray<{
    readonly name: string;
    readonly failure: Record<string, Schema.Json>;
    readonly accept: ReadonlyArray<string>;
    readonly problem: { readonly status: number };
  }>;
} = JSON.parse(
  readFileSync(
    new URL(
      "../../../protocols/studio/values/conformance/cases/read-problems.json",
      import.meta.url,
    ),
    "utf8",
  ),
);

const declared = (
  accept: ReadonlyArray<string> = [],
  fixed = false,
): Browser.Notebook["grant"]["values"][string] => ({
  variable: "metrics",
  pointer: "/rows",
  transform: {
    language: "python",
    source: "def count(rows):\n    return len(rows)\n",
    filename: "transforms.py",
    call: "count",
  },
  accept,
  fixed_accept: fixed,
});

const rules = [
  {
    language: "python",
    source: "def register(rules):\n    rules.data('fractions:Fraction', float)\n",
    filename: "rules.py",
  },
];

/** The status and body a read of `name` with `accept` answers, through `grant`. */
const refusal = (name: string, accept: string | undefined, grant: Grant) =>
  Effect.gen(function* () {
    const { http } = yield* started(grant);
    const response = yield* http.get(`${API}/studio/values/${encodeURIComponent(name)}`, {
      urlParams: accept === undefined ? {} : { accept },
    });
    return { status: response.status, body: yield* json(response) };
  });

layer(Layer.merge(SecureRandom.layerWebCrypto, Digest.layerWebCrypto))("Browser.make", (it) => {
  it.effect("starts the worker with the notebook's source and the runtime's locations", () =>
    Effect.gen(function* () {
      const { worker } = yield* started();
      expect(yield* worker.started).toEqual({ kind: "start", ...start });
    }),
  );

  it.effect(
    "lists the operations the grant allows and the page host serves, in the host's order",
    () =>
      Effect.gen(function* () {
        const { worker, http } = yield* started({
          operations: ["runtime.run", "notebook.edit", "studio.value.read", "studio.widget.send"],
        });
        const response = yield* http.get("events");
        // The stream subscribes once its body is read.
        const body = yield* Effect.forkChild(text(response.stream, "event: ready"));
        const catalog = yield* worker.subscribed;
        yield* worker.emit(catalog.id, notebook, { event: "ready", id: "c-2", data: {} });
        expect(yield* Fiber.join(body)).toContain(
          '"operations":["notebook.edit","runtime.run","runtime.interrupt","runtime.cancel","studio.value.read","studio.widget.send"]',
        );
      }),
  );

  it.effect("refuses an operation outside the grant with forbidden", () =>
    Effect.gen(function* () {
      const { http } = yield* started({ operations: ["runtime.run"] });
      const response = yield* http.post(`${API}/runtime/execute`, {
        headers: { "idempotency-key": "k1" },
        body: HttpBody.jsonUnsafe({ code: "1" }),
      });
      expect({ status: response.status, body: yield* json(response) }).toMatchObject({
        status: 403,
        body: { type: "urn:marimo:problem:forbidden" },
      });
    }),
  );

  it.effect("forwards a granted operation to the worker and answers with its reply", () =>
    Effect.gen(function* () {
      const { worker, http } = yield* started();
      const response = yield* Effect.forkChild(
        http.post(`${API}/runtime/runs`, {
          headers: { "idempotency-key": "k1" },
          body: HttpBody.jsonUnsafe({ cells: [{ id: "c1" }] }),
        }),
      );
      const call = yield* worker.call;
      yield* call.reply(202, { id: "run-1" });
      const reply = yield* Fiber.join(response);
      expect({ call: call.request, status: reply.status, body: yield* json(reply) }).toEqual({
        call: {
          operation: "runtime.run",
          params: { notebook_id: "nb-1" },
          headers: { "idempotency-key": "k1" },
          body: { cells: [{ id: "c1" }] },
        },
        status: 202,
        body: { id: "run-1" },
      });
    }),
  );

  it.effect("relays a worker's refusal with its own status and body", () =>
    Effect.gen(function* () {
      const { worker, http } = yield* started();
      const response = yield* Effect.forkChild(
        http.post(`${API}/runtime/runs`, {
          headers: { "idempotency-key": "k1" },
          body: HttpBody.jsonUnsafe({ cells: [{ id: "c1" }] }),
        }),
      );
      const problem = { type: "urn:example:problem:busy", title: "Busy", status: 429 };
      yield* (yield* worker.call).reply(429, problem);
      const reply = yield* Fiber.join(response);
      expect({
        status: reply.status,
        type: reply.headers["content-type"],
        body: yield* json(reply),
      }).toEqual({ status: 429, type: "application/problem+json", body: problem });
    }),
  );

  it.effect(
    "relays a widget notification as a widget message and drops marimo's other events",
    () =>
      Effect.gen(function* () {
        const { worker, http } = yield* started({ operations: ["studio.widget.read"] });
        const response = yield* http.get(`${API}/events?kinds=custom`);
        const events = yield* Effect.forkChild(text(response.stream, "id: c-4"));
        const stream = yield* worker.subscribed;
        expect(stream.kinds).toBe("custom,marimo");
        const lifecycle = { op: "model-lifecycle", model_id: "m1", message: { method: "open" } };
        yield* worker.emit(
          stream.id,
          { event: "ready", id: "c-2", data: {} },
          { event: "marimo", data: { marimo: { op: "completed-run" } } },
          { event: "marimo", id: "c-3", data: { marimo: lifecycle } },
          { event: "ready", id: "c-4", data: {} },
        );
        const body = yield* Fiber.join(events);
        expect(body.match(/^event: .*/gm)).toEqual([
          "event: ready",
          "event: custom",
          "event: ready",
        ]);
        expect(body).toContain(
          'id: c-3\nevent: custom\ndata: {"custom":{"type":"studio.widget-message","data":{"message":{"op":"model-lifecycle","model_id":"m1","message":{"method":"open"}}}},"time":"1970-01-01T00:00:00.000Z"}',
        );
      }),
  );

  it.effect("refuses a control edit for a different runtime before dispatch", () =>
    Effect.gen(function* () {
      const { http } = yield* started({ operations: ["studio.widget.send"] });
      const response = yield* http.post(`${API}/runtime/studio/widgets/send`, {
        urlParams: { runtime_id: "previous" },
        headers: { "idempotency-key": "edit" },
        body: HttpBody.jsonUnsafe({ kind: "set_values", values: { "Xref-0": 12 } }),
      });
      expect(response.status).toBe(409);
    }),
  );

  it.effect("sets a shown control by its variable, also while its cell runs again", () =>
    Effect.gen(function* () {
      // The page parses what marimo renders. These tests run in Node.js.
      vi.stubGlobal("DOMParser", new JSDOM().window.DOMParser);
      const operations = ["studio.widget.send", "studio.widget.read"];
      const cells = new Set(["held"]);
      const { worker, http, tracker } = yield* started({ operations, cells });
      const slider = (id: string) =>
        `<marimo-ui-element object-id='${id}'><marimo-slider data-initial-value='1'
          data-start='0' data-stop='10'></marimo-slider></marimo-ui-element>`;
      const cell = (id: string, name: string) => ({ event: "cell", data: { cell: { id, name } } });
      const ran = (id: string, cellId: string, control: string) => [
        {
          event: "execution",
          data: { execution: { id, run_id: "r", cell_id: cellId } },
        },
        {
          event: "output",
          data: {
            output: {
              execution_id: id,
              media: { mimetype: "text/html", data: slider(control) },
            },
          },
        },
      ];
      yield* worker.emit(
        tracker,
        cell("c", "held"),
        cell("h", "hidden"),
        // A host may name an output before its execution.
        ...ran("e-c", "c", "c-0").toReversed(),
        ...ran("e-h", "h", "h-0"),
        {
          event: "execution",
          data: { execution: { id: "e-next", run_id: "r", cell_id: "c" } },
        },
      );
      const set = (value: number, holds: string) =>
        Effect.gen(function* () {
          const sent = yield* Effect.forkChild(
            http.post(`${API}/runtime/studio/widgets/send`, {
              headers: { "idempotency-key": `set-${value}-${holds}` },
              body: HttpBody.jsonUnsafe({ kind: "set_controls", controls: { metrics: value } }),
            }),
          );
          yield* answerRead(worker, tracker, () =>
            sliceOf("text/html", new TextEncoder().encode(slider(holds))),
          );
          return sent;
        });

      const accepted = yield* set(5, "c-0");
      const command = yield* worker.command;
      yield* command.reply(202, null);
      expect((yield* Fiber.join(accepted)).status).toBe(202);
      expect(command.request).toMatchObject({ objectIds: ["c-0"], values: [5] });
      expect((yield* Fiber.join(yield* set(11, "c-0"))).status).toBe(400);
      expect((yield* Fiber.join(yield* set(5, "h-0"))).status).toBe(403);
      yield* worker.emit(tracker, { event: "execution.removed", data: { id: "e-c" } });
      expect((yield* Fiber.join(yield* set(6, "c-0"))).status).toBe(403);
    }),
  );

  it.effect("sends control values as one kernel command and answers a retry from its receipt", () =>
    Effect.gen(function* () {
      const { worker, http } = yield* started({ operations: ["studio.widget.send"] });
      const first = yield* Effect.forkChild(send(http, "k1", { "Xref-0": 55 }));
      const command = yield* worker.command;
      yield* command.reply(202, null);
      const accepted = yield* Fiber.join(first);
      const retried = yield* send(http, "k1", { "Xref-0": 55 });
      const reused = yield* send(http, "k1", { "Xref-0": 56 });
      const next = yield* Effect.forkChild(send(http, "k2", { "Xref-0": 57 }));
      const following = yield* worker.command;
      yield* following.reply(202, null);
      yield* Fiber.join(next);
      expect({
        command: command.request,
        statuses: [accepted.status, retried.status, reused.status],
        runtime: yield* json(retried),
        following: following.request,
      }).toMatchObject({
        command: { type: "update-ui-element", objectIds: ["Xref-0"], values: [55], token: "k1" },
        statuses: [202, 202, 409],
        runtime: { id: "rt-1" },
        following: { token: "k2" },
      });
    }),
  );

  it.effect("orders kernel updates and later client edits across widget reads", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started({
        operations: ["studio.widget.read", "studio.widget.send"],
      });
      const update = {
        event: "marimo",
        data: {
          marimo: {
            op: "send-ui-element-message",
            ui_element: "Xref-0",
            message: { type: "marimo-ui-value-update", value: 65 },
          },
        },
      };
      const read = Effect.fnUntraced(function* (clientValue: number) {
        const response = yield* Effect.forkChild(http.get(`${API}/runtime/studio/widgets`));
        const replay = yield* worker.subscribed;
        yield* worker.emit(
          replay.id,
          runtime,
          { event: "ready", id: "c-2", data: {} },
          {
            event: "marimo",
            data: {
              marimo: {
                op: "kernel-ready",
                ui_values: { "Xref-0": clientValue },
              },
            },
          },
          update,
        );
        yield* worker.ready(replay.id);
        return yield* json(yield* Fiber.join(response));
      });
      yield* worker.emit(tracker, update);
      expect(yield* read(55)).toMatchObject({ values: { "Xref-0": 65 } });
      const edit = yield* Effect.forkChild(send(http, "k1", { "Xref-0": 75 }));
      yield* (yield* worker.command).reply(202, null);
      yield* Fiber.join(edit);
      expect(yield* read(75)).toMatchObject({ values: { "Xref-0": 75 } });
    }),
  );

  it.effect("reads widget state from a fresh subscription's replay", () =>
    Effect.gen(function* () {
      const { worker, http } = yield* started({ operations: ["studio.widget.read"] });
      const response = yield* Effect.forkChild(http.get(`${API}/runtime/studio/widgets`));
      const replay = yield* worker.subscribed;
      const model = (id: string, method: string) => ({
        op: "model-lifecycle",
        model_id: id,
        message: { method },
      });
      yield* worker.emit(
        replay.id,
        runtime,
        { event: "ready", id: "c-2", data: {} },
        {
          event: "marimo",
          data: { marimo: { op: "kernel-ready", ui_values: { "Xref-0": 55 } } },
        },
        { event: "marimo", data: { marimo: model("m1", "open") } },
        { event: "marimo", data: { marimo: model("m2", "open") } },
        { event: "marimo", data: { marimo: model("m2", "close") } },
      );
      yield* worker.ready(replay.id);
      const reply = yield* Fiber.join(response);
      expect({
        kinds: replay.kinds,
        body: yield* json(reply),
        closed: (yield* worker.unsubscribed) === replay.id,
      }).toEqual({
        kinds: "runtime,marimo",
        body: { runtime_id: "rt-1", values: { "Xref-0": 55 }, models: [model("m1", "open")] },
        closed: true,
      });
    }),
  );

  it.effect("reads a value with marimo-export's read program through runtime.execute", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started();
      const one = new TextEncoder().encode("1");
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/${encodeURIComponent("metrics.rows[0]")}`, {
          urlParams: { accept: "application/json", execution_id: "e1", update: "0" },
        }),
      );
      const read = yield* answerRead(worker, tracker, () => sliceOf("application/json", one));
      const body = yield* json(yield* Fiber.join(response));
      expect(read.call.operation).toBe("runtime.execute");
      expect(read.call.headers["idempotency-key"]).toMatch(/^studio-/);
      expect(read.code).toContain("def read_value(namespace");
      expect(read.request).toMatchObject({
        name: "metrics",
        tokens: ["rows", "0"],
        accept: ["application/json"],
        start: 0,
      });
      expect(body).toEqual({
        variable_id: "v1",
        revision: { execution_id: "e1", update: 0 },
        accepted: "application/json",
        value: { kind: "media", media: { mimetype: "application/json", data: "1" } },
      });
    }),
  );

  it.effect("rejects malformed and stale revision queries before executing a read", () =>
    Effect.gen(function* () {
      const { http } = yield* started();
      for (const query of [
        "execution_id=e1",
        "update=0",
        "execution_id=e1&update=01",
        "execution_id=e1&update=0&update=0",
      ]) {
        const reply = yield* http.get(`${API}/studio/values/metrics?${query}`);
        expect(reply.status).toBe(400);
        expect(yield* json(reply)).toMatchObject({ type: "urn:marimo:problem:invalid-request" });
      }
      const stale = yield* http.get(`${API}/studio/values/metrics?execution_id=e1&update=1`);
      expect(stale.status).toBe(409);
      expect(yield* json(stale)).toMatchObject({ type: "urn:marimo:problem:conflict" });
    }),
  );

  it.effect("rejects a pinned read when its revision changes during the scratch run", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started();
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/metrics`, {
          urlParams: { accept: ARROW, execution_id: "e1", update: "0" },
        }),
      );
      yield* answerRead(worker, tracker, () => sliceOf(ARROW, Uint8Array.of(1)), {
        execution: "e2",
        afterStart: true,
      });
      const reply = yield* Fiber.join(response);
      expect(reply.status).toBe(409);
      expect(yield* json(reply)).toMatchObject({ type: "urn:marimo:problem:conflict" });
    }),
  );

  it.effect("answers an image read with the display size the read program gives", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started();
      const png = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/metrics@image%2Fpng`, {
          urlParams: { accept: "image/png" },
        }),
      );
      yield* answerRead(worker, tracker, () =>
        sliceOf("image/png", png, { width: 272, height: 198 }),
      );
      expect(yield* json(yield* Fiber.join(response))).toMatchObject({
        accepted: "image/png",
        value: {
          kind: "handle",
          mimetype: "image/png",
          size: 8,
          metadata: { width: 272, height: 198 },
        },
      });
    }),
  );

  it.effect("holds an Arrow value's bytes behind a handle", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started();
      const bytes = new Uint8Array([1, 2, 3, 4]);
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/metrics`, { urlParams: { accept: ARROW } }),
      );
      yield* answerRead(worker, tracker, () => sliceOf(ARROW, bytes));
      const answer = yield* held(http, yield* json(yield* Fiber.join(response)));
      expect(answer.value).toMatchObject({ value: { kind: "handle", mimetype: ARROW, size: 4 } });
      expect(answer.bytes).toEqual(bytes);
    }),
  );

  it.effect(
    "keeps the handle of the newer revision when a read of an older one finishes last",
    () =>
      Effect.gen(function* () {
        const { worker, http, tracker } = yield* started();
        const older = new Uint8Array([1, 2, 3, 4]);
        const newer = new Uint8Array([5, 6, 7, 8]);
        const read = () =>
          Effect.forkChild(
            http.get(`${API}/studio/values/metrics`, { urlParams: { accept: ARROW } }),
          );
        /** Accept the next read's run as `run` and start it. */
        const begin = (run: string) =>
          Effect.gen(function* () {
            const call = yield* worker.call;
            const key = call.request.headers["idempotency-key"] ?? "";
            yield* call.reply(202, { id: run });
            yield* worker.emit(tracker, {
              event: "run",
              data: { run: { id: run, state: { status: "running" } }, request_id: key },
            });
            return { run, key, nonce: requestOf(call.request.body).request.nonce };
          });
        /** Report the started read's output and complete its run. */
        const finish = (
          begun: { readonly run: string; readonly key: string; readonly nonce: string },
          envelope: Record<string, Schema.Json>,
        ) =>
          worker.emit(
            tracker,
            {
              event: "execution",
              data: {
                execution: { id: `${begun.run}:x`, run_id: begun.run, cell_id: null },
                request_id: begun.key,
              },
            },
            {
              event: "output",
              data: {
                output: {
                  id: `${begun.run}:output`,
                  execution_id: `${begun.run}:x`,
                  media: {
                    mimetype: "application/json",
                    data: JSON.stringify({ read: begun.nonce, ...envelope }),
                  },
                },
                request_id: begun.key,
              },
            },
            {
              event: "run",
              data: {
                run: { id: begun.run, state: { status: "completed" } },
                request_id: begun.key,
              },
            },
          );

        const first = yield* read();
        const slow = yield* begin("run-1");
        const rerun = { ...variable.data.variable, revision: { execution_id: "e2", update: 0 } };
        yield* worker.emit(tracker, { event: "variable", data: { variable: rerun } });
        const second = yield* read();
        const fast = yield* begin("run-2");
        yield* finish(fast, sliceOf(ARROW, newer));
        const current = yield* json(yield* Fiber.join(second));
        yield* finish(slow, sliceOf(ARROW, older));
        yield* Fiber.join(first);
        const answer = yield* held(http, current);
        expect({ status: answer.status, bytes: answer.bytes }).toEqual({
          status: 200,
          bytes: newer,
        });
      }),
  );

  it.effect("joins a value read in slices and checks its digest", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started();
      const bytes = pattern(SLICE + 3, 251);
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/metrics`, { urlParams: { accept: ARROW } }),
      );
      const reads = [];
      for (let slice = 0; slice < 2; slice++) {
        const answered = yield* answerRead(worker, tracker, ({ start }) =>
          sliceOf(ARROW, bytes, { start, slice: SLICE }),
        );
        reads.push(answered.request);
      }
      const answer = yield* held(http, yield* json(yield* Fiber.join(response)));
      expect(reads.map((request) => [request.start, request.accept])).toEqual([
        [0, [ARROW]],
        [SLICE, [ARROW]],
      ]);
      expect(digestOf(answer.bytes)).toBe(digestOf(bytes));
    }),
  );

  it.effect("answers internal when the read program returns a slice that is not base64", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started();
      const bytes = new Uint8Array([1, 2, 3, 4]);
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/metrics`, { urlParams: { accept: ARROW } }),
      );
      yield* answerRead(worker, tracker, () => ({ ...sliceOf(ARROW, bytes), data: "AQID%" }));
      const reply = yield* Fiber.join(response);
      expect({ status: reply.status, body: yield* json(reply) }).toEqual({
        status: 500,
        body: expect.objectContaining({
          type: "urn:marimo:problem:internal",
          detail: "The read program returned a malformed slice",
        }),
      });
    }),
  );

  it.effect("answers nondeterministic when a slice of the same revision has other bytes", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started();
      const before = pattern(SLICE + 3, 251);
      const after = pattern(SLICE + 3, 241);
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/metrics`, { urlParams: { accept: ARROW } }),
      );
      const starts = [];
      for (const bytes of [before, after]) {
        const answered = yield* answerRead(worker, tracker, ({ start }) =>
          sliceOf(ARROW, bytes, { start, slice: SLICE }),
        );
        starts.push(answered.request.start);
      }
      const answer = yield* Fiber.join(response);
      const body = yield* json(answer);
      expect(starts).toEqual([0, SLICE]);
      expect(answer.status).toBe(409);
      expect(body).toMatchObject({ type: "urn:marimo-studio:problem:nondeterministic" });
      expect(JSON.stringify(body)).toContain("representation is nondeterministic");
    }),
  );

  it.effect("reads a value again from its start when its variable changes between slices", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started();
      const before = pattern(SLICE + 3, 251);
      const after = pattern(SLICE + 3, 241);
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/metrics`, { urlParams: { accept: ARROW } }),
      );
      const starts = [];
      const first = yield* answerRead(worker, tracker, ({ start }) =>
        sliceOf(ARROW, before, { start, slice: SLICE }),
      );
      starts.push(first.request.start);
      const stale = yield* answerRead(
        worker,
        tracker,
        ({ start }) => sliceOf(ARROW, after, { start, slice: SLICE }),
        { execution: "e2" },
      );
      starts.push(stale.request.start);
      const cancel = yield* worker.call;
      yield* cancel.reply(202, {});
      for (let slice = 0; slice < 2; slice++) {
        const answered = yield* answerRead(worker, tracker, ({ start }) =>
          sliceOf(ARROW, after, { start, slice: SLICE }),
        );
        starts.push(answered.request.start);
      }
      const answer = yield* held(http, yield* json(yield* Fiber.join(response)));
      expect(starts).toEqual([0, SLICE, 0, SLICE]);
      expect(cancel.request.operation).toBe("runtime.cancel");
      expect(digestOf(answer.bytes)).toBe(digestOf(after));
    }),
  );

  it.effect("rejects a pinned read when its revision changes before a later slice starts", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started();
      const bytes = pattern(SLICE + 3, 251);
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/metrics`, {
          urlParams: { accept: ARROW, execution_id: "e1", update: "0" },
        }),
      );
      yield* answerRead(worker, tracker, ({ start }) =>
        sliceOf(ARROW, bytes, { start, slice: SLICE }),
      );
      yield* answerRead(
        worker,
        tracker,
        ({ start }) => sliceOf(ARROW, bytes, { start, slice: SLICE }),
        { execution: "e2" },
      );
      const cancel = yield* worker.call;
      expect(cancel.request.operation).toBe("runtime.cancel");
      yield* cancel.reply(202, {});
      const reply = yield* Fiber.join(response);
      expect(reply.status).toBe(409);
      expect(yield* json(reply)).toMatchObject({ type: "urn:marimo:problem:conflict" });
    }),
  );

  it.effect(
    "answers a read promptly once the worker closes the notebook stream the page host follows",
    () =>
      Effect.gen(function* () {
        const { worker, http, tracker } = yield* started();
        const read = () =>
          http.get(`${API}/studio/values/metrics`, { urlParams: { accept: "application/json" } });
        const pending = yield* Effect.forkChild(read());
        const call = yield* worker.call;
        yield* call.reply(202, { id: "run-9" });
        yield* worker.close(tracker, "The notebook's stream ended.");
        const answers = [];
        for (const response of [yield* Fiber.join(pending), yield* read()]) {
          answers.push({ status: response.status, body: yield* json(response) });
        }
        expect(answers).toEqual(
          Array.from({ length: 2 }, () => ({
            status: 500,
            body: expect.objectContaining({
              type: "urn:marimo:problem:internal",
              detail: "The notebook's stream ended.",
            }),
          })),
        );
      }),
  );

  it.effect.each(READ_PROBLEMS.cases)(
    "answers $name with the problem the values protocol lists",
    ({ failure, accept, problem }) =>
      Effect.gen(function* () {
        const { worker, http, tracker } = yield* started();
        const response = yield* Effect.forkChild(
          http.get(`${API}/studio/values/metrics`, { urlParams: { accept: accept.join(",") } }),
        );
        yield* answerRead(worker, tracker, () => ({ kind: "error", ...failure }));
        const reply = yield* Fiber.join(response);
        expect({ status: reply.status, body: yield* json(reply) }).toEqual({
          status: problem.status,
          body: problem,
        });
      }),
  );

  it.effect("answers read-failed with the console when the read raises before it answers", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started();
      const traceback = "Traceback (most recent call last):\nZeroDivisionError: division by zero\n";
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/metrics`, { urlParams: { accept: "application/json" } }),
      );
      const call = yield* worker.call;
      const key = call.request.headers["idempotency-key"] ?? "";
      yield* call.reply(202, { id: "run-9" });
      const runEvent = (status: string) => ({
        event: "run",
        data: { run: { id: "run-9", state: { status } }, request_id: key },
      });
      yield* worker.emit(
        tracker,
        runEvent("running"),
        {
          event: "execution",
          data: { execution: { id: "x9", run_id: "run-9", cell_id: null }, request_id: key },
        },
        {
          event: "console",
          data: {
            console: { execution_id: "x9", seq: 0, content: { text: traceback } },
            request_id: key,
          },
        },
        runEvent("completed"),
      );
      const reply = yield* Fiber.join(response);
      expect({ status: reply.status, body: yield* json(reply) }).toEqual({
        status: 500,
        body: {
          type: "urn:marimo-studio:problem:read-failed",
          title: "Read failed",
          status: 500,
          detail: `Reading the value raised:\n${traceback}`,
        },
      });
    }),
  );

  it.effect("reads a declared value with its transform and the view's rules", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started({
        values: { "order-counts": declared(["application/json"]) },
        rules,
      });
      const one = new TextEncoder().encode("3");
      const response = yield* Effect.forkChild(http.get(`${API}/studio/values/order-counts`));
      const read = yield* answerRead(worker, tracker, () => sliceOf("application/json", one));
      expect(read.request).toMatchObject({
        name: "metrics",
        tokens: ["rows"],
        accept: ["application/json"],
        transform: { source: "def count(rows):\n    return len(rows)\n", call: "count" },
        rules: [{ source: rules[0]?.source, filename: "rules.py" }],
      });
      expect(yield* json(yield* Fiber.join(response))).toMatchObject({
        variable_id: "v1",
        accepted: "application/json",
      });
    }),
  );

  it.effect("reads a host's name of a declared value in the host's types", () =>
    Effect.gen(function* () {
      const { worker, http, tracker } = yield* started({
        values: { "order-counts": declared() },
        rules,
      });
      const response = yield* Effect.forkChild(
        http.get(`${API}/studio/values/order-counts@display`, { urlParams: { accept: "*/*" } }),
      );
      const read = yield* answerRead(worker, tracker, () => ({
        kind: "error",
        code: "not-acceptable",
        message: "builtins:int has no representation as */*.",
      }));
      expect(read.request).toMatchObject({ name: "metrics", accept: ["*/*"] });
      expect(read.request.transform).toMatchObject({ call: "count" });
      expect((yield* Fiber.join(response)).status).toBe(406);
    }),
  );

  it.effect("refuses a value the view does not declare with forbidden", () =>
    Effect.gen(function* () {
      const answer = yield* refusal("metrics.secret", undefined, {
        values: { "metrics.total": declared() },
      });
      expect(answer).toMatchObject({ status: 403, body: { type: "urn:marimo:problem:forbidden" } });
    }),
  );

  it.effect("answers not-acceptable with the types a value that fixes its types answers in", () =>
    Effect.gen(function* () {
      const answer = yield* refusal("order-counts", "image/png", {
        values: { "order-counts": declared(["application/json"], true) },
      });
      expect(answer).toMatchObject({
        status: 406,
        body: { type: "urn:marimo-studio:problem:not-acceptable", available: ["application/json"] },
      });
    }),
  );

  it.effect("refuses an accept list that names no media type", () =>
    Effect.gen(function* () {
      const answer = yield* refusal("metrics", "not a type", {});
      expect(answer).toMatchObject({
        status: 400,
        body: { type: "urn:marimo:problem:invalid-request" },
      });
    }),
  );

  it.effect("answers no-runtime with the reason when the worker cannot start", () =>
    Effect.gen(function* () {
      const worker = yield* FakeWorker.make;
      const client = yield* Browser.make(worker.port, {
        start,
        grant: { operations: [], values: {}, rules: [], any_value: false },
        cells: null,
      });
      yield* worker.fail("pyodide.mjs could not be fetched");
      const response = yield* client.get("http://page.test/events");
      expect({ status: response.status, body: yield* json(response) }).toMatchObject({
        status: 409,
        body: {
          type: "urn:marimo:problem:no-runtime",
          detail: expect.stringContaining("pyodide.mjs could not be fetched"),
        },
      });
    }),
  );

  it.effect("reports a fatal worker failure when a ready page reconnects", () =>
    Effect.gen(function* () {
      const { worker, http } = yield* started();
      expect((yield* http.get(`${API}/events`)).status).toBe(200);
      yield* worker.fail("Kernel worker stopped");
      for (const path of [`${API}/events`, "events"]) {
        const response = yield* http.get(path);
        expect(response.status).toBe(409);
        expect(yield* json(response)).toMatchObject({
          type: "urn:marimo:problem:no-runtime",
          detail: expect.stringContaining("Kernel worker stopped"),
        });
      }
    }),
  );

  it.effect("finishes a timed out read even when the worker never acknowledges cancellation", () =>
    Effect.gen(function* () {
      const { worker, http } = yield* started();
      const request = yield* Effect.forkChild(http.get(`${API}/studio/values/metrics`));
      const run = yield* worker.call;
      yield* run.reply(202, { id: "run-9" });
      yield* TestClock.adjust("5 minutes");
      const cancel = yield* worker.call;
      expect(cancel.request).toMatchObject({
        operation: "runtime.cancel",
        params: { notebook_id: "nb-1", run_id: "run-9" },
      });
      const response = yield* Fiber.join(request);
      expect(response.status).toBe(500);
      expect(yield* json(response)).toMatchObject({
        detail: expect.stringContaining("300 seconds"),
      });
    }),
  );

  it.effect("retries a detached widget send against the original dispatch", () =>
    Effect.gen(function* () {
      const { worker, http } = yield* started({ operations: ["studio.widget.send"] });
      const post = send(http, "click", { slider: 42 });
      const first = yield* Effect.forkChild(post);
      const command = yield* worker.command;
      yield* Fiber.interrupt(first);
      const retry = yield* Effect.forkChild(post);
      yield* command.reply(202, null);
      expect((yield* Fiber.join(retry)).status).toBe(202);
    }),
  );

  it.effect("terminates a worker with an unanswered widget command", () =>
    Effect.gen(function* () {
      const scope = yield* Scope.make();
      const { worker, http } = yield* started({ operations: ["studio.widget.send"] }).pipe(
        Scope.provide(scope),
      );
      const pending = yield* Effect.forkChild(send(http, "click", { slider: 42 }));
      yield* worker.command;
      yield* Scope.close(scope, Exit.void);
      expect(yield* worker.terminated).toBe(true);
      expect(Exit.isFailure(yield* Fiber.await(pending))).toBe(true);
    }),
  );

  it.effect("terminates the worker when its scope closes", () =>
    Effect.gen(function* () {
      const worker = yield* FakeWorker.make;
      yield* Effect.scoped(
        Browser.make(worker.port, {
          start,
          grant: { operations: [], values: {}, rules: [], any_value: false },
          cells: null,
        }),
      );
      expect(yield* worker.terminated).toBe(true);
    }),
  );

  it.effect("shares a pending widget send and its accepted response", () =>
    Effect.gen(function* () {
      const { worker, http } = yield* started({ operations: ["studio.widget.send"] });
      const runtime = yield* retries(
        http,
        "nb-1",
        Effect.map(
          worker.command,
          (command) => (accept) => command.reply(accept ? 202 : 501, null),
        ),
      );
      expect(runtime).toMatchObject({ id: "rt-1" });
    }),
  );

  it.effect("refuses a stream that explicitly requests marimo events", () =>
    Effect.gen(function* () {
      const { http } = yield* started({ operations: ["studio.widget.read"] });
      const reply = yield* http.get(`${API}/events?kinds=custom,marimo`);
      expect(reply.status).toBe(400);
    }),
  );

  it.effect("subscribes to one run's variable records", () =>
    Effect.gen(function* () {
      const { worker, http } = yield* started();
      const checked = yield* Effect.forkChild(filtered(http, "nb-1"));
      const sub = yield* worker.subscribed;
      expect(sub).toMatchObject({ kinds: "variable", runId: "run-e1" });
      yield* worker.emit(
        sub.id,
        { event: "variable", data: { variable: { name: "days" } } },
        { event: "ready", data: {} },
      );
      yield* Fiber.join(checked);
    }),
  );

  it.effect.each([
    ["runtime.run", 403],
    ["notebook.edit", 501],
  ] as const)("checks interrupt and cancel against a host offering %s", ([operation, status]) =>
    Effect.gen(function* () {
      const { http } = yield* started({ operations: ["runtime.execute"] }, [operation]);
      expect((yield* http.post(`${API}/runtime/interrupt`)).status).toBe(status);
      expect((yield* http.del(`${API}/runtime/runs/run-1`)).status).toBe(status);
    }),
  );
});
