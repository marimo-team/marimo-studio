/**
 * The path and header parameters Studio's routes share with the stable ones.
 *
 * The host protocol package keeps its own copies internal, so these repeat
 * their schemas and descriptions.
 *
 * @module
 */

import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema } from "effect";

export const NotebookId = S.NotebookId.annotateKey({
  description: "The notebook's id.",
});

export const IdempotencyKey = Schema.NonEmptyString.annotateKey({
  description:
    "A key the client makes up for this request, such as a UUID. It\ndoes two jobs. If the client sends the same request again, for\nexample after a timeout, the host returns the original response\ninstead of doing the work twice. And the host puts the key on\nevery event about the object the request changed, as\n`request_id`, until that object reaches a final status, so the\nclient can tell which changes it caused. Sending the same key with\na different request is a `conflict`. Keys are scoped to the host,\nacross all mutation routes, for a host-documented retry window\nindependent of result and replay retention. Repeating a run request\nreturns its latest run record, even if its outputs have expired.\nOutside that window or after loss of host state, the key may execute\nagain. Error responses do not reserve a key. Clients use fresh keys\nfor new work and decision retries.\n",
});

export const LastEventId = Schema.String.annotateKey({
  description: "The `id` of the last event the client received, when reconnecting.",
});

/** The notebook a route names in its path. */
export const notebook = Schema.Struct({ notebookId: NotebookId }).pipe(
  Schema.encodeKeys({ notebookId: "notebook_id" }),
);

/** The key every mutation carries. */
export const idempotent = Schema.Struct({
  idempotencyKey: IdempotencyKey,
}).pipe(Schema.encodeKeys({ idempotencyKey: "idempotency-key" }));
