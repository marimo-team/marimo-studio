/**
 * Read a value the client's view declares, by name, as rendered media or as
 * a handle to its bytes.
 *
 * @module
 */

import { defineFeature } from "@marimo-team/host-protocol/experimental";
import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema, SchemaTransformation } from "effect";
import { HttpApiEndpoint, HttpApiError, HttpApiSchema, OpenApi } from "effect/http-api";

import * as P from "../internal/parameters.ts";
import { Integer } from "../internal/schema.ts";
import * as Operations from "../Operations.ts";

export const MediaId = Schema.String.check(Schema.isMinCodePoints(1))
  .annotate({
    description:
      "Identifies the bytes of one value read. It is opaque to clients, who receive it in a handle and send it back to the media route.",
  })
  .pipe(Schema.brand("MediaId"))
  .annotate({ identifier: "MediaId" });

const CssPixels = Integer.check(Schema.isGreaterThanOrEqualTo(0));

export const MediaMetadata = Schema.Struct({
  width: CssPixels.annotateKey({ description: "The width to display the media at." }),
  height: CssPixels.annotateKey({ description: "The height to display the media at." }),
}).annotate({
  description:
    "The size to display an image at, in CSS pixels, as marimo's\nmimebundle metadata gives it. A host sends it for an image whose\npixels differ from its display size, such as a PNG of a figure drawn\nwith twice the pixels for high-density screens. Without it, a client\ndisplays the image at its natural size.\n",
  identifier: "MediaMetadata",
});

const metadata = Schema.optionalKey(
  MediaMetadata.annotateKey({
    description:
      "The size to display the image at. Omitted for media that shows at its natural size.",
  }),
);

export const ValueMedia = Schema.Struct({
  kind: Schema.Literal("media"),
  media: S.Media.annotateKey({
    description: "The value, rendered in the media type `accepted` names.",
  }),
  metadata,
}).annotate({ identifier: "ValueMedia" });

export const ValueHandle = Schema.Struct({
  kind: Schema.Literal("handle"),
  media_id: MediaId,
  mimetype: Schema.String.annotateKey({
    description: "The format of the bytes, such as `application/vnd.apache.arrow.stream`.",
    examples: ["application/vnd.apache.arrow.stream"],
  }),
  size: Integer.check(Schema.isGreaterThanOrEqualTo(0)).annotateKey({
    description: "The number of bytes the media route answers with.",
  }),
  metadata,
}).annotate({ identifier: "ValueHandle" });

export const ValueContent = Schema.Union([ValueMedia, ValueHandle]).annotate({
  description:
    "The value, tagged on `kind`. A `media` value is embedded in the\nresponse. A `handle` names bytes the client fetches from\n`/notebooks/{notebook_id}/studio/media/{media_id}`, which a host\nanswers with when the value is too large to embed or has no text\nencoding.\n",
  identifier: "ValueContent",
});

export const ValueName = Schema.String.check(Schema.isMinCodePoints(1)).annotate({
  description:
    "A value the client's view declares: the name of a `[values.NAME]`\nentry in its `view.toml`, or a selector such as `summary.total`\nthat one of its page's elements shows.\n",
  examples: ["order-counts", "summary.total"],
  identifier: "ValueName",
});

export const ValueAnswer = Schema.Struct({
  variable_id: S.ItemId.annotateKey({
    description: "The `variable` item the value was read from.",
  }),
  revision: S.Revision.annotateKey({
    description:
      "The revision of the variable that was read. A client compares it with the revision of the `variable` record to tell whether the value is still current.",
  }),
  accepted: Schema.String.annotateKey({
    description:
      "The entry of the read's accept list that produced the value: a\nconcrete media type for data, or `*/*` for the runtime's own\nrendering.\n",
    examples: ["application/json", "*/*"],
  }),
  value: ValueContent,
}).annotate({
  description:
    "A declared value as the host read it. The revision says which value\nof the variable that was, so a client can drop a result that a later\nupdate has replaced.\n",
  identifier: "ValueAnswer",
});

const failure = {
  path: Schema.optionalKey(
    Schema.String.annotateKey({
      description:
        "The RFC 6901 pointer, into the transformed value, of the item the read could not represent.",
    }),
  ),
  value_type: Schema.optionalKey(
    Schema.String.annotateKey({
      description: "The type of that item, as `module:QualName`.",
      examples: ["datetime:date"],
    }),
  ),
  accept: Schema.optionalKey(
    Schema.Array(Schema.String).annotateKey({
      description: "The media types the read asked for, in order.",
    }),
  ),
  fix: Schema.optionalKey(
    Schema.String.annotateKey({
      description: "The rule or transform that represents the item.",
    }),
  ),
};

export class NotAcceptableProblem extends HttpApiError.Problem<NotAcceptableProblem>()(
  "NotAcceptableProblem",
  { type: "urn:marimo-studio:problem:not-acceptable", status: 406, title: "Not acceptable" },
  {
    available: Schema.Array(Schema.String).annotateKey({
      description: "The media types the value answers in.",
    }),
    ...failure,
  },
  {
    description:
      "No representation in a requested type. A failed conversion names `path`, `value_type`, and `fix`.",
  },
) {}

export class TooLargeProblem extends HttpApiError.Problem<TooLargeProblem>()(
  "TooLargeProblem",
  { type: "urn:marimo-studio:problem:too-large", status: 413, title: "Content too large" },
  {
    available: Schema.optionalKey(
      Schema.Array(Schema.String).annotateKey({
        description: "The media types the value has, each beyond the read limit.",
      }),
    ),
    ...failure,
  },
  { description: "Every acceptable representation of the value exceeds the read limit." },
) {}

export class NondeterministicProblem extends HttpApiError.Problem<NondeterministicProblem>()(
  "NondeterministicProblem",
  { type: "urn:marimo-studio:problem:nondeterministic", status: 409, title: "Nondeterministic" },
  {},
  {
    description: "The transform, rules, or representation gave other bytes for one revision.",
  },
) {}

export class ReadFailedProblem extends HttpApiError.Problem<ReadFailedProblem>()(
  "ReadFailedProblem",
  { type: "urn:marimo-studio:problem:read-failed", status: 500, title: "Read failed" },
  {},
  {
    description:
      "The transform, a rule, or the value's own code raised. `detail` names the file and line.",
  },
) {}

export const ReadQuery = Schema.Struct({
  accept: Schema.optionalKey(
    Schema.String.annotateKey({
      description:
        "The media types the client can use, as a comma-separated list in\norder of preference, such as `application/json,image/png`. `*/*`\naccepts the runtime's own rendering at its place in the list.\nOmitted means the types the value declares.\n",
    }),
  ),
  executionId: Schema.optionalKey(
    Schema.String.check(Schema.isMinCodePoints(1)).annotateKey({
      description: "The revision's opaque execution ID. Send together with `update`.",
    }),
  ),
  update: Schema.optionalKey(
    Schema.String.check(Schema.isPattern(/^(0|[1-9][0-9]*)$/))
      .pipe(
        Schema.decodeTo(
          Schema.Int.check(Schema.isGreaterThanOrEqualTo(0)),
          SchemaTransformation.numberFromString,
        ),
      )
      .annotateKey({
        description:
          "The revision's update as a canonical decimal integer between 0 and 9007199254740991. Send together with `execution_id`.",
      }),
  ),
})
  .check(
    Schema.makeFilter(({ executionId, update }) =>
      (executionId === undefined) === (update === undefined)
        ? undefined
        : "Send both execution_id and update, or omit both.",
    ),
  )
  .pipe(Schema.encodeKeys({ accept: "accept", executionId: "execution_id", update: "update" }));

export const Read = HttpApiEndpoint.get(
  "readValue",
  "/notebooks/:notebook_id/studio/values/:name",
  {
    params: Schema.Struct({
      notebookId: P.NotebookId,
      name: ValueName.annotateKey({ description: "The declared value to read." }),
    }).pipe(Schema.encodeKeys({ notebookId: "notebook_id", name: "name" })),
    query: ReadQuery,
    success: [
      ValueAnswer.pipe(HttpApiSchema.status(200)).annotateKey({
        description:
          "The value, the revision it was read at, and the accept entry that produced it.",
      }),
    ],
    error: [
      ...Problems.Common.members,
      NotAcceptableProblem,
      TooLargeProblem,
      NondeterministicProblem,
      Problems.ConflictProblem,
      Problems.NoRuntimeProblem,
      ReadFailedProblem,
      Problems.UnsupportedOperationProblem,
    ],
  },
)
  .annotate(OpenApi.Identifier, Operations.ValueRead)
  .annotate(OpenApi.Summary, "Read a declared value")
  .annotate(
    OpenApi.Description,
    "Returns the value `name` declares, rendered as `accept` asks. The\nhost resolves the name to the variable, pointer, and transform the\nview declares, and represents the result with the view's rules. The\nread changes no notebook state that the host owns, publishes no\nevents, and takes no `Idempotency-Key`.\n\nSend `execution_id` and `update` together to read at a specific\nrevision. A malformed or incomplete pair is `invalid-request`. If\nthe named value is at a different revision, the host answers `conflict`.\nOmit both parameters to read the current value by name.\n\nA name the view does not declare is `forbidden`, and a transform or\nrules source that does not load is `invalid-request`. An unbound\nvariable or a pointer that selects nothing is `not-found`, and a value\nthat kept changing while it was read is `conflict`. The value read\nproblems describe their own conditions.\n",
  );

export const ReadMedia = HttpApiEndpoint.get(
  "readMedia",
  "/notebooks/:notebook_id/studio/media/:media_id",
  {
    params: Schema.Struct({
      notebookId: P.NotebookId,
      mediaId: MediaId.annotateKey({
        description: "The `media_id` of a handle.",
      }),
    }).pipe(Schema.encodeKeys({ notebookId: "notebook_id", mediaId: "media_id" })),
    success: [
      HttpApiSchema.StreamUint8Array({ contentType: "*/*" })
        .pipe(HttpApiSchema.status(200))
        .annotateKey({
          description: "The bytes, served with the handle's `mimetype` as `Content-Type`.",
        }),
    ],
    error: [...Problems.Common.members],
  },
)
  // A handle carries the permission of the read that produced it, so this
  // route has no operation name of its own.
  .annotate(OpenApi.Transform, ({ operationId: _operationId, ...operation }) => operation)
  .annotate(OpenApi.Summary, "Fetch the bytes behind a media handle")
  .annotate(
    OpenApi.Description,
    "Answers with the exact bytes that a `handle` value describes:\n`Content-Type` is its `mimetype` and the body has `size` bytes. A\nclient permitted `studio.value.read` may fetch the handles its\nreads returned. A handle lives while the variable revision it was\nread from is current, unless the host drops it to stay within its\nstorage limit. After that the host answers `not-found`.\n",
  );

export const feature = defineFeature({ notebook: { endpoints: [Read, ReadMedia] } });
