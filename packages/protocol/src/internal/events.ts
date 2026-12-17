/**
 * The event envelope the host protocol's streams use, for Studio's own
 * streams.
 *
 * The host protocol package keeps these helpers internal, so this module
 * repeats their schemas and descriptions.
 *
 * @module
 */

import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema, SchemaGetter } from "effect";

export const Cursor = Schema.String.check(Schema.isMinCodePoints(1)).annotateKey({
  description: "The resume cursor. Omitted on snapshot and reset events.",
});

/** The data of an event: `fields`, the request that caused it, and its time. */
export function message<const Fields extends Schema.Struct.Fields>(fields: Fields) {
  return Schema.Struct({
    request_id: Schema.optionalKey(
      Schema.String.annotateKey({
        description:
          "The `Idempotency-Key` of the request that caused this event. Omitted when no request did, and on snapshots.",
      }),
    ),
    time: Schema.optionalKey(
      S.Timestamp.annotateKey({
        description:
          "When the host published this event. Present on live events; omitted on snapshots.",
      }),
    ),
    ...fields,
  });
}

/** One server-sent event named `name` whose data is `data`. */
export function event<
  const Name extends string,
  Data extends Schema.Constraint,
  Id extends Schema.Constraint,
>(name: Name, data: Data, options: { readonly id: Id }) {
  return Schema.Struct({ event: Schema.Literal(name), id: options.id, data });
}

/** Decode a server-sent event's `data` as JSON before `events` reads it. */
export function sseEvents<E extends Schema.Constraint>(events: E) {
  // The frame is a transport detail, so it does not take the union's name.
  return Schema.Struct({
    event: Schema.String,
    id: Schema.optionalKey(Schema.String),
    data: Schema.fromJsonString(Schema.Json),
  }).pipe(Schema.decodeTo(events), Schema.annotate({ identifier: undefined }));
}

/**
 * An event whose name is not in `known`, decoded with `_tag: "UnknownEvent"`.
 *
 * A client ignores events it does not recognize and keeps their cursor, so a
 * client's stream union ends in this member. A strict union would fail the
 * stream.
 */
export function unknownEvent(known: ReadonlySet<string>) {
  return Schema.Struct({
    event: Schema.String.check(Schema.makeFilter((name) => !known.has(name))),
    id: Schema.optionalKey(Schema.String),
    data: Schema.Unknown,
  }).pipe(
    Schema.decodeTo(
      Schema.TaggedStruct("UnknownEvent", {
        event: Schema.String,
        id: Schema.optionalKey(Schema.String),
        data: Schema.Unknown,
      }),
      {
        decode: SchemaGetter.transform((event) => ({ ...event, _tag: "UnknownEvent" as const })),
        encode: SchemaGetter.transform(({ _tag, ...event }) => event),
      },
    ),
  );
}

/**
 * Any event of `union`, a union of `event` structs, or of a name a later
 * server adds, which decodes as `unknownEvent`.
 */
export function withUnknownEvents<
  const Members extends ReadonlyArray<
    Schema.Top & { readonly fields: { readonly event: { readonly literal: string } } }
  >,
>(union: Schema.Union<Members>) {
  const known = new Set(union.members.map((member) => member.fields.event.literal));
  return Schema.Union([union, unknownEvent(known)]);
}

/** The event that carries the record `schema` of `kind`, as it now is. */
export const changed = <const Kind extends string, S extends Schema.Constraint>(
  kind: Kind,
  identifier: string,
  schema: S,
) =>
  event(
    kind,
    // SAFETY: a computed key of type `Kind` holds exactly one member, `kind`.
    // oxlint-disable-next-line quality/no-known-value-widening, typescript/no-unsafe-type-assertion -- `Kind` is one literal, so the mapped type has one key.
    message({ [kind]: schema } as { readonly [K in Kind]: S }).annotate({
      description: `The data of the \`${kind}\` event. The ${kind} as it now is.`,
      identifier: `${identifier}Message`,
    }),
    { id: Schema.optionalKey(Cursor) },
  ).annotate({
    description: `The \`${kind}\` event.`,
    identifier: `${identifier}Event`,
  });

export const RemovedMessage = message({
  id: Schema.String.annotateKey({
    description: "The `name` of the view, or the `id` of the document or build, that was removed.",
  }),
}).annotate({
  description:
    "The data of an event ending in `.removed`. The event name says\nwhich kind of record to drop. Removing a view also removes its\ndocuments and its build, and clients drop those when the view's\nremoval arrives.\n",
  identifier: "RemovedMessage",
});

/** The event that removes a record of `kind` by its identity. */
export const removed = <const Kind extends string>(kind: Kind, identifier: string) =>
  event(`${kind}.removed`, RemovedMessage, { id: Schema.optionalKey(Cursor) }).annotate({
    description: `The \`${kind}.removed\` event.`,
    identifier: `${identifier}RemovedEvent`,
  });

const Empty = Schema.Record(Schema.String, Schema.Never);

export const ResetEvent = event("reset", Empty, { id: Schema.optionalKey(Cursor) }).annotate({
  description: "The `reset` event.",
  identifier: "ResetEvent",
});

export const ReadyEvent = event("ready", Empty, { id: Cursor }).annotate({
  description: "The `ready` event.",
  identifier: "ReadyEvent",
});
