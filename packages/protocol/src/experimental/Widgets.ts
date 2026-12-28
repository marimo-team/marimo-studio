/**
 * Drive a runtime's controls and widgets: send values, model messages, and
 * function calls, read the current widget state, and follow widget messages.
 *
 * @module
 */

import { defineFeature } from "@marimo-team/host-protocol/experimental";
import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema } from "effect";
import { HttpApiEndpoint, HttpApiSchema, OpenApi } from "effect/http-api";

import * as P from "../internal/parameters.ts";
import { Integer } from "../internal/schema.ts";
import * as Operations from "../Operations.ts";

/** The `type` of the `custom` events that carry widget messages. */
export const MessageType = "studio.widget-message";

export const ModelId = Schema.String.check(Schema.isMinCodePoints(1))
  .annotate({
    description:
      "Identifies a widget model within its runtime. The runtime assigns it when it opens the model.",
  })
  .pipe(Schema.brand("ModelId"))
  .annotate({ identifier: "ModelId" });

const Values = Schema.Record(Schema.String, Schema.Json);

const Buffers = Schema.Array(Schema.String).annotateKey({
  description: "Binary buffers, each encoded as base64, in the order `buffer_paths` names them.",
});

export const SetValues = Schema.Struct({
  kind: Schema.Literal("set_values"),
  values: Values.annotateKey({
    description:
      "New values for controls, keyed by the id the runtime gave each control in its output. The runtime reruns the cells that read them.",
  }),
}).annotate({ identifier: "SetValues" });

export const SetControls = Schema.Struct({
  kind: Schema.Literal("set_controls"),
  controls: Values.annotateKey({
    description:
      "New values for controls, keyed by the variable that holds each control. A value is the one the control's frontend sends, except that a dropdown takes the label of its option, or null for none. The host resolves each variable to its control and sends the values together.",
  }),
}).annotate({ identifier: "SetControls" });

export const ModelUpdate = Schema.Struct({
  kind: Schema.Literal("update"),
  state: Values.annotateKey({
    description: "The members of the model's state that change.",
  }),
  buffer_paths: Schema.Array(
    Schema.Array(Schema.Union([Schema.String, Integer.check(Schema.isGreaterThanOrEqualTo(0))])),
  ).annotateKey({
    description:
      "Where each buffer belongs in `state`, as a list of keys and indexes. The first path names the first buffer.",
  }),
}).annotate({ identifier: "ModelUpdate" });

export const ModelCustom = Schema.Struct({
  kind: Schema.Literal("custom"),
  content: Schema.Json.annotateKey({
    description: "A message the widget's own code defines and handles.",
  }),
}).annotate({ identifier: "ModelCustom" });

export const ModelMessage = Schema.Union([ModelUpdate, ModelCustom]).annotate({
  description:
    "A message to a widget model, tagged on `kind`. An `update` changes\nmembers of the model's state. A `custom` message carries content\nthe widget's code interprets.\n",
  identifier: "ModelMessage",
});

export const SendModelMessage = Schema.Struct({
  kind: Schema.Literal("model"),
  model_id: ModelId,
  message: ModelMessage,
  buffers: Buffers,
}).annotate({ identifier: "SendModelMessage" });

export const InvokeFunction = Schema.Struct({
  kind: Schema.Literal("invoke"),
  namespace: Schema.String.annotateKey({
    description: "The id of the control or widget that exposes the function.",
  }),
  name: Schema.String.annotateKey({
    description: "The function's name within the namespace.",
  }),
  args: Schema.Json.annotateKey({
    description: "The arguments, as the function defines them.",
  }),
}).annotate({ identifier: "InvokeFunction" });

export const WidgetRequest = Schema.Union([
  SetValues,
  SetControls,
  SendModelMessage,
  InvokeFunction,
]).annotate({
  description:
    "Something for the runtime's controls and widgets to act on,\ntagged on `kind`. `set_values` gives controls new values by id,\n`set_controls` gives them by variable, `model` sends a message to\none widget model, and `invoke` calls a function that a control or widget exposes.\n",
  identifier: "WidgetRequest",
});

export const WidgetState = Schema.Struct({
  runtime_id: S.RuntimeId.annotateKey({
    description: "The runtime this state belongs to.",
  }),
  values: Values.annotateKey({
    description: "The current value of each control, keyed by the id the runtime gave it.",
  }),
  models: Schema.Array(Schema.Json).annotateKey({
    description:
      "Every widget model the runtime has open, in the order it opened them. Each body describes one model as the runtime does, and a client passes it to the renderer of the runtime's outputs.",
  }),
}).annotate({
  description:
    "The state of a runtime's controls and widgets as it now is. A\nrenderer reads it when it mounts and after a stream `reset`, then\nfollows widget messages. The state belongs to the runtime and is\ngone when the runtime ends.\n",
  identifier: "WidgetState",
});

export const WidgetMessage = Schema.Struct({
  message: Schema.Json.annotateKey({
    description: "A notification from the runtime's widgets, as the runtime sent it.",
  }),
}).annotate({
  description:
    "The `data` of a `custom` event whose `type` is\n`studio.widget-message`. It reports one change to a\nwidget model, a value a control received, or the result of an\n`invoke`. The result of an `invoke` carries that request's\n`Idempotency-Key` as `request_id`.\n",
  identifier: "WidgetMessage",
});

export const Send = HttpApiEndpoint.post(
  "sendWidget",
  "/notebooks/:notebook_id/runtime/studio/widgets/send",
  {
    params: P.notebook,
    headers: P.idempotent,
    query: Schema.Struct({
      runtimeId: Schema.optionalKey(
        S.RuntimeId.annotateKey({
          description: "Refuse the edit with 409 conflict if this runtime has been replaced.",
        }),
      ),
    }).pipe(Schema.encodeKeys({ runtimeId: "runtime_id" })),
    payload: WidgetRequest,
    success: [
      S.Runtime.pipe(HttpApiSchema.status(202)).annotateKey({
        description:
          "The runtime accepted the request. Its effects arrive on the notebook's stream.",
      }),
    ],
    error: [...Problems.Mutation.members, Problems.NoRuntimeProblem],
  },
)
  .annotate(OpenApi.Identifier, Operations.WidgetSend)
  .annotate(
    OpenApi.Summary,
    "Send values, a model message, or a function call to the runtime's widgets",
  )
  .annotate(
    OpenApi.Description,
    "Hands the request to the notebook's runtime and returns the runtime.\nThe response acknowledges the request. New control values rerun the\ncells that read them as a run with origin `runtime`, and widget\nmessages and function results arrive as `custom` events of type\n`studio.widget-message`.\n\nA notebook without a runtime, or whose runtime has ended, answers\n`no-runtime`, and an unknown notebook `not-found`. The runtime\nignores values and messages for controls and models it does not\nhave. Within the host's retry window, repeating the request\nwith the same key returns the original response without sending it\nagain.\n",
  );

export const Read = HttpApiEndpoint.get(
  "readWidgets",
  "/notebooks/:notebook_id/runtime/studio/widgets",
  {
    params: P.notebook,
    success: [
      WidgetState.pipe(HttpApiSchema.status(200)).annotateKey({
        description: "The current state of the runtime's controls and widgets.",
      }),
    ],
    error: [
      ...Problems.Common.members,
      Problems.NoRuntimeProblem,
      Problems.UnsupportedOperationProblem,
    ],
  },
)
  .annotate(OpenApi.Identifier, Operations.WidgetRead)
  .annotate(OpenApi.Summary, "Read the state of the runtime's controls and widgets")
  .annotate(
    OpenApi.Description,
    "Returns every control value and open widget model of the notebook's\nruntime. Widget messages describe changes as they happen and are\nabsent from snapshots, so this read is how a client recovers the\nstate after a `reset` or when it starts following a runtime that is\nalready running. The read publishes no events and takes no\n`Idempotency-Key`. A notebook without a runtime, or whose runtime\nhas ended, answers `no-runtime`.\n",
  );

export const feature = defineFeature({ notebook: { endpoints: [Send, Read] } });
