/**
 * Read the notebook's Lens dock: the display of the
 * [Lens](https://github.com/marimo-team/marimo-lens) widget that the
 * notebook's runtime holds, for a page that shows the notebook's results.
 *
 * @module
 */

import { defineFeature } from "@marimo-team/host-protocol/experimental";
import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema } from "effect";
import { HttpApiEndpoint, HttpApiSchema, OpenApi } from "effect/http-api";

import * as P from "../internal/parameters.ts";
import * as Operations from "../Operations.ts";

export const LensDock = Schema.Struct({
  runtime_id: S.RuntimeId.annotateKey({
    description: "The runtime the read reached. The widget models the media names belong to it.",
  }),
  media: Schema.NullOr(S.Media).annotateKey({
    description:
      "The Lens widget's display, as the runtime renders it in a cell's output. Null while the runtime holds no open Lens.",
  }),
  installed: Schema.Boolean.annotateKey({
    description:
      "Whether the runtime can import marimo-lens. A runtime that cannot shows no Lens until it is replaced.",
  }),
}).annotate({
  description:
    "The Lens a notebook's runtime holds, as media a renderer of the\nruntime's outputs mounts, or null. The widget models the media names\nbelong to `runtime_id`, and a client drops the media when that\nruntime is replaced.\n",
  identifier: "LensDock",
});

export const Read = HttpApiEndpoint.get("readLens", "/notebooks/:notebook_id/studio/lens", {
  params: P.notebook,
  success: [
    LensDock.pipe(HttpApiSchema.status(200)).annotateKey({
      description:
        "The Lens the runtime holds or null, the runtime, and whether it can import marimo-lens.",
    }),
  ],
  error: [...Problems.Common.members, Problems.UnsupportedOperationProblem],
})
  .annotate(OpenApi.Identifier, Operations.LensRead)
  .annotate(OpenApi.Summary, "Read the notebook's Lens dock")
  .annotate(
    OpenApi.Description,
    "Returns the display of the oldest open Lens in the notebook's\nruntime. A page mounts it with the renderer of the runtime's\noutputs, which reaches the widget through `studio.widget.send` and\n`studio.widget.read`, so selections made on the page reach the same\nLens as selections made in the notebook.\n\n`media` is null while the runtime holds no open Lens, and\n`installed` is false when the runtime cannot import marimo-lens. A\nnotebook without a runtime answers `not-found`. The read changes no\nnotebook state, publishes no events, and takes no `Idempotency-Key`.\n",
  );

export const feature = defineFeature({ notebook: { endpoints: [Read] } });
