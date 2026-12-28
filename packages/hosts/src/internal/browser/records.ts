/**
 * The parts of the worker's events and replies the page host reads, as
 * schemas. Each decodes only the members the host acts on, and the host
 * relays every event with the members it does not read intact.
 *
 * @module
 */
import { Schema } from "effect";

export const Json = Schema.Json;
export type Json = Schema.Json;

/** One event as marimo's host writes it. */
export const Frame = Schema.Struct({
  event: Schema.String,
  id: Schema.optionalKey(Schema.String),
  data: Schema.Record(Schema.String, Schema.Json),
});
export type Frame = typeof Frame.Type;

export const decodeFrame = Schema.decodeUnknownOption(Schema.fromJsonString(Frame));

/** The key of the request that caused an event. */
export const Keyed = Schema.Struct({
  request_id: Schema.optionalKey(Schema.NullOr(Schema.String)),
});

const State = Schema.Struct({ status: Schema.String });

export const NotebookData = Schema.Struct({
  notebook: Schema.Struct({ id: Schema.String, operations: Schema.Array(Schema.String) }),
});

export const RuntimeData = Schema.Struct({
  runtime: Schema.Struct({ id: Schema.String, state: State }),
});

export const CellData = Schema.Struct({
  cell: Schema.Struct({ id: Schema.String, name: Schema.String }),
});

export const Revision = Schema.Struct({ execution_id: Schema.String, update: Schema.Number });
export type Revision = typeof Revision.Type;

export const Variable = Schema.Struct({
  id: Schema.String,
  name: Schema.String,
  revision: Revision,
});
export type Variable = typeof Variable.Type;

export const VariableData = Schema.Struct({ variable: Variable });

export const Removed = Schema.Struct({ id: Schema.String });

export const RunData = Schema.Struct({ run: Schema.Struct({ id: Schema.String, state: State }) });

export const ExecutionData = Schema.Struct({
  execution: Schema.Struct({
    id: Schema.String,
    run_id: Schema.String,
    cell_id: Schema.NullOr(Schema.String),
  }),
});

export const Media = Schema.Struct({ mimetype: Schema.String, data: Schema.String });
export type Media = typeof Media.Type;

export const OutputData = Schema.Struct({
  output: Schema.Struct({ execution_id: Schema.String, media: Schema.NullOr(Media) }),
});

export const ConsoleContent = Schema.Union([
  Schema.Struct({ text: Schema.String }),
  Schema.Struct({ media: Media }),
]);

export const ConsoleData = Schema.Struct({
  console: Schema.Struct({
    execution_id: Schema.String,
    seq: Schema.Number,
    content: ConsoleContent,
  }),
});

/** A `marimo` event: one of marimo's own notifications. */
export const MarimoData = Schema.Struct({ marimo: Schema.Json });

export const Notification = Schema.Struct({
  op: Schema.String,
  function_call_id: Schema.optionalKey(Schema.NullOr(Schema.String)),
  model_id: Schema.optionalKey(Schema.String),
  message: Schema.optionalKey(Schema.Struct({ method: Schema.optionalKey(Schema.String) })),
  ui_values: Schema.optionalKey(Schema.NullOr(Schema.Record(Schema.String, Schema.Json))),
});

/** A record whose `operations` the host narrows, kept whole. */
export const Narrowed = Schema.Record(Schema.String, Schema.Json);

/** A run's id, from the record `runtime.execute` answers with. */
export const Accepted = Schema.Struct({ id: Schema.String });

/** What marimo-export's read program answers, tagged on `kind`, with the read's nonce. */
export const Envelope = Schema.Union([
  Schema.Struct({
    read: Schema.String,
    kind: Schema.Literal("bytes"),
    mimetype: Schema.String,
    size: Schema.Number,
    sha256: Schema.String,
    start: Schema.Number,
    data: Schema.String,
    width: Schema.NullOr(Schema.Number),
    height: Schema.NullOr(Schema.Number),
  }),
  Schema.Struct({
    read: Schema.String,
    kind: Schema.Literal("error"),
    code: Schema.String,
    message: Schema.String,
    path: Schema.optionalKey(Schema.String),
    value_type: Schema.optionalKey(Schema.NullOr(Schema.String)),
    available: Schema.optionalKey(Schema.Array(Schema.String)),
    fix: Schema.optionalKey(Schema.NullOr(Schema.String)),
  }),
]);
export type Envelope = typeof Envelope.Type;

export const decodeEnvelope = Schema.decodeUnknownOption(Schema.fromJsonString(Envelope));

/** A request body as JSON. */
export const decodeBody = Schema.decodeUnknownOption(Schema.fromJsonString(Schema.Json));
