import type * as S from "@marimo-team/host-protocol/Schemas";
import type { Schema } from "effect";

import * as Fake from "@marimo-studio/hosts/testing/Fake";
import * as Notebook from "@marimo-studio/notebook/Notebook";
import * as Widgets from "@marimo-studio/notebook/Widgets";
import * as Static from "@marimo-studio/outputs/Static";
import { Context, Effect, Layer } from "effect";
import { SecureRandom } from "effect/crypto";
import { AtomRegistry } from "effect/reactivity";
import { TestClock } from "effect/testing";

import type { Lease } from "../src/Connection.ts";
import type { Grant } from "../src/Grant.ts";
import type { Source, Sources } from "../src/Sources.ts";
import type { Declared } from "../src/values/Target.ts";

import { Connection } from "../src/Connection.ts";
import { Claims } from "../src/outputs/Claims.ts";
import { Readiness } from "../src/Readiness.ts";

/** The notebook the fake host's catalog lists. */
export const notebook = {
  id: "nb-1",
  project_id: "p1",
  path: "report.py",
  name: "report",
  operations: ["runtime.start", "runtime.run", "runtime.interrupt", "runtime.cancel"],
  modified_at: null,
};

/** The adapters a page connects through, as `composition.ts` names them, over a fake host. */
export const pageLayer = Layer.mergeAll(Widgets.layer(), Static.layer).pipe(
  Layer.provideMerge(Notebook.layer),
  Layer.provideMerge(Fake.layer(notebook)),
  Layer.provide(SecureRandom.layerWebCrypto),
  Layer.provideMerge(AtomRegistry.layer),
);

type Steering = ReturnType<typeof steer>;

const steer = (host: Fake.Interface) => ({
  connected: () => Effect.runPromise(host.connected),
  send: (...events: ReadonlyArray<Fake.WireEvent>) => Effect.runPromise(host.send(...events)),
  drop: () => Effect.runPromise(host.drop),
  unavailable: (down: boolean) => Effect.runPromise(host.unavailable(down)),
  answer: (reply: Fake.Reply) => Effect.runPromise(host.answer(reply)),
  read: (reply: Fake.ValueReply) => Effect.runPromise(host.read(reply)),
  valueRead: async () => {
    const read = await Effect.runPromise(host.valueRead);
    return { ...read, reply: (reply: Fake.ValueReply) => Effect.runPromise(read.reply(reply)) };
  },
  /** Answer the next widget state read the client sends. */
  widgets: (reply: Fake.WidgetReply) =>
    Effect.runPromise(Effect.flatMap(host.widgetRead, (read) => read.reply(reply))),
});

/** The fake host of each connection, by the connection's registry. */
const hosts = new WeakMap<AtomRegistry.AtomRegistry, Steering>();

/** The page's adapters, each build over a new fake host that `fakeHost` finds. */
const steered = pageLayer.pipe(
  Layer.tap((context) =>
    Effect.sync(() =>
      hosts.set(
        Context.get(context, AtomRegistry.AtomRegistry),
        steer(Context.get(context, Fake.Service)),
      ),
    ),
  ),
);

/**
 * A page connection over a fake host, a new one each time it opens. Its
 * state goes to `readiness`, and its Lens dock mounts in the document's body.
 */
export const fakeConnection = (
  readiness = new Readiness(document.createElement("html")),
  source: string | null = null,
  grant: Grant = { cells: null, code: true },
): Connection =>
  new Connection({ adapters: () => steered, readiness, grant, source, dock: document.body });

/**
 * A connection to source `source` of a page over a fake host on a notebook
 * host the page does not control, whose deadlines and reconnects follow a
 * test clock that `lease.runtime.runPromise(TestClock.adjust(...))` moves.
 */
export const clockedConnection = (readiness: Readiness, source: string): Connection =>
  new Connection({
    adapters: () => steered.pipe(Layer.provideMerge(TestClock.layer())),
    readiness,
    grant: { cells: null, code: true },
    source,
    hosted: true,
    dock: null,
  });

export const fakeSource = (
  connection = fakeConnection(),
  declared: Declared = new Map(),
  name: string | null = null,
): Source => ({
  name,
  connection,
  declared,
  outputClaims: new Claims(),
});

/** The notebooks of a page that reads `sources`. */
export const pageOf = (...sources: ReadonlyArray<Source>): Sources =>
  new Map(sources.map((source) => [source.name, source]));

/** The fake host behind `lease`. */
export const fakeHost = (lease: Lease): Steering => {
  const host = hosts.get(lease.runtime.runSync(AtomRegistry.AtomRegistry));
  if (host === undefined) {
    throw new Error("The lease does not belong to a fake connection.");
  }
  return host;
};

export const cell = (id: string, name: string, version = 1) => ({
  event: "cell",
  data: {
    cell: {
      id,
      notebook_id: "nb-1",
      code: `${name} = 1`,
      name,
      config: { column: null, disabled: false, hide_code: false, expand_output: false },
      etag: version === 1 ? `etag-${id}` : `etag-${id}-${version}`,
      code_fingerprint: version === 1 ? `fp-${id}` : `fp-${id}-${version}`,
      version,
    },
  },
});

/** The document of cells `c1` and `c2` at `version`. */
const documentAt = (version = 1) => ({
  event: "document",
  data: {
    document: {
      notebook_id: "nb-1",
      order: ["c1", "c2"],
      app_config: {},
      etag: `doc-${version}`,
      saved_etag: null,
      order_etag: "order-1",
      app_config_etag: "config",
      version,
    },
  },
});

/** An edit to the code of cell `summary` (c1), which nothing runs. */
export const edited: ReadonlyArray<Fake.WireEvent> = [
  { ...cell("c1", "summary", 2), id: "edit-cell" },
  { ...documentAt(2), id: "edit-document" },
];

/** An execution's `state` as a host writes it. */
export type WireState = typeof S.ExecutionState.Encoded;

/** The state of an execution that raised `message`, with the traceback a host renders. */
export const failed = (message: string): WireState => ({
  status: "completed",
  started_at: "2026-11-23T12:00:00Z",
  completed_at: "2026-11-23T12:00:01Z",
  outcome: {
    kind: "failed",
    error: {
      kind: "exception",
      message,
      name: "ValueError",
      traceback: { mimetype: "text/html", data: "<pre>line 3</pre>" },
      source: "marimo",
      severity: "error",
      range: null,
      related: [],
    },
  },
  depends_on: {},
});

export const execution = (
  id: string,
  cellId: string,
  state: WireState = {
    status: "completed",
    started_at: "2026-11-23T12:00:00Z",
    completed_at: "2026-11-23T12:00:01Z",
    outcome: { kind: "succeeded" },
    depends_on: {},
  },
) => ({
  event: "execution",
  data: {
    execution: {
      id,
      run_id: "run-1",
      runtime_id: "rt-1",
      caused_by_id: null,
      cell_id: cellId,
      code_fingerprint: `fp-${cellId}`,
      created_at: `2026-11-23T12:00:0${id.length}Z`,
      state,
    },
  },
});

export const output = (executionId: string, data: string) => ({
  event: "output",
  data: {
    output: {
      id: `${executionId}:output`,
      execution_id: executionId,
      media: { mimetype: "text/html", data },
    },
  },
});

/** The `variable` record of `name`, bound by `executionId`, at `update`. */
export const variable = (id: string, executionId: string, name: string, update = 0) => ({
  event: "variable",
  data: {
    variable: {
      id,
      execution_id: executionId,
      name,
      revision: { execution_id: executionId, update },
      type: null,
      preview: null,
    },
  },
});

/** A run of cell `c1` in `state`, as an event with cursor `id`. */
export const run = (id: string, state: typeof S.RunState.Encoded) => ({
  event: "run",
  id,
  data: {
    run: {
      id: "run-2",
      notebook_id: "nb-1",
      runtime_id: "rt-1",
      origin: { kind: "cells", cell_ids: ["c1"] },
      created_at: "2026-11-23T12:01:00Z",
      state,
    },
  },
});

export const completed: typeof S.RunState.Encoded = {
  status: "completed",
  started_at: "2026-11-23T12:01:00Z",
  completed_at: "2026-11-23T12:01:01Z",
  outcome: { kind: "succeeded" },
};

/** The `runtime` record of ready runtime `id`. */
export const runtime = (id: string) => ({
  event: "runtime",
  data: {
    runtime: {
      id,
      notebook_id: "nb-1",
      marimo_version: "0.26.0",
      created_at: "2026-11-23T12:00:00Z",
      state: { status: "ready" },
    },
  },
});

/** The state of a Lens 0.3 model, which announces its display. */
export const lens = { _display: { schema: "marimo-lens.display/1", lens: "1f2e" }, _state: {} };

/** The state of a Lens 0.2 model, which announces nothing. */
export const lens02 = { _lens_id: "1f2e", _state: {} };

/** marimo's notification that model `id` opened with `state`. */
export const opened = (id: string, state: Readonly<Record<string, Schema.Json>>) => ({
  op: "model-lifecycle",
  model_id: id,
  message: { method: "open", state, buffer_paths: [], buffers: [] },
});

/** marimo's notification that model `id` closed. */
export const closed = (id: string) => ({
  op: "model-lifecycle",
  model_id: id,
  message: { method: "close" },
});

/** The operations of a view that may read values. */
export const reading = [...notebook.operations, "studio.value.read"];

/** A snapshot of cells `summary` (c1) and `chart` (c2), with `summary` run, ending in `ready`. */
interface SnapshotOptions {
  readonly operations?: ReadonlyArray<string>;
  /** Records after `summary`'s output, such as its variables. */
  readonly records?: ReadonlyArray<Fake.WireEvent>;
}

export const snapshot = (options: SnapshotOptions = {}): ReadonlyArray<Fake.WireEvent> => [
  {
    event: "notebook",
    data: { notebook: { ...notebook, operations: options.operations ?? notebook.operations } },
  },
  cell("c1", "summary"),
  cell("c2", "chart"),
  documentAt(),
  execution("e1", "c1"),
  output("e1", "<p id='summary'>20</p>"),
  ...(options.records ?? []),
  { event: "ready", id: "c-1", data: {} },
];
