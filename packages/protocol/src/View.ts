/**
 * A view as Studio's APIs describe it, and the stream a view's page follows.
 *
 * The workspace API lists these records among the rest of the notebook's
 * views. A view's page on the view's origin follows its own record at
 * `_studio/events` below the view's root, which `ViewEventsApi` describes,
 * and reloads when the record's `revision` changes. The same stream carries
 * the `Render` record of each render the page's revision declares.
 *
 * @module
 */

import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema } from "effect";
import { HttpApi, HttpApiEndpoint, HttpApiGroup, HttpApiSchema, OpenApi } from "effect/http-api";

import {
  changed,
  ReadyEvent,
  removed,
  ResetEvent,
  sseEvents,
  withUnknownEvents,
} from "./internal/events.ts";
import * as P from "./internal/parameters.ts";
import { RenderEvent } from "./Render.ts";

const Text = Schema.String.check(Schema.isMinCodePoints(1));

export const ViewName = Text.annotate({
  description:
    "Names a view within its notebook. It is the name of the view's\ndirectory and the first segment of its page's path, so a renamed\nview is a new view to clients.\n",
})
  .pipe(Schema.brand("ViewName"))
  .annotate({ identifier: "ViewName" });

export const ViewRevision = Text.annotate({
  description:
    "Identifies one published build of a view: an immutable set of page\nfiles and the grant they were built with. Clients compare revisions\nfor equality.\n",
})
  .pipe(Schema.brand("ViewRevision"))
  .annotate({ identifier: "ViewRevision" });

export const ProviderKey = Text.annotate({
  description: "Names an installed view provider, such as `vanilla` or `typst`.",
})
  .pipe(Schema.brand("ProviderKey"))
  .annotate({ identifier: "ProviderKey" });

export const View = Schema.Struct({
  name: ViewName,
  etag: S.Etag.annotateKey({
    description:
      "Changes whenever the view's `view.toml` or the workspace's\nconfiguration changes. A client sends it as `If-Match` to rename\nthe view, make it the default, or delete it.\n",
  }),
  provider: ProviderKey.annotateKey({ description: "The provider that builds the view." }),
  default: Schema.Boolean.annotateKey({
    description: "Whether the view is the notebook's default view.",
  }),
  url: Schema.String.annotateKey({
    description:
      "The view's page, as a path on the view's own origin, such as\n`/report/`. A client on the Studio origin opens it with `view.launch`.\n",
  }),
  revision: Schema.NullOr(ViewRevision).annotateKey({
    description:
      "The build the view's page serves. Null until a build of the view\npublishes. A failed build leaves it unchanged, so the page keeps\nserving the last build that succeeded.\n",
  }),
}).annotate({
  description: "One named view of the notebook, as it now is.",
  identifier: "View",
});

export const ViewEvent = changed("view", "View", View);
export const ViewRemovedEvent = removed("view", "View");

/**
 * The events of a view page's stream, `/<view>/_studio/events`: the page's
 * own `view` record, its removal, the `render` record of each render its
 * revision declares, and the stream's control events. A page reloads when
 * `revision` changes.
 */
export const ViewStreamEvent = Schema.Union([
  ViewEvent,
  ViewRemovedEvent,
  RenderEvent,
  ResetEvent,
  ReadyEvent,
]).annotate({
  description:
    "Any event a view page's stream carries: the view's own record,\nits removal, the record of each of its renders, `reset`, and\n`ready`.\n",
  identifier: "ViewStreamEvent",
});
export type ViewStreamEvent = typeof ViewStreamEvent.Type;

/** Any event of a view page's stream, including names a later gateway adds. */
export const ClientViewStreamEvent = withUnknownEvents(ViewStreamEvent);
export type ClientViewStreamEvent = typeof ClientViewStreamEvent.Type;

/**
 * A view page's stream on the view's origin, at `_studio/events` below the
 * view's root, as the page's client reads it. The view session the page
 * holds admits it. `state` names the recorded state the page shows of each
 * notebook that has a recording, as `<source>:<state>`, for renders that read
 * it beside a running notebook.
 */
export const ViewEventsApi = HttpApi.make("ViewEvents").add(
  HttpApiGroup.make("View").add(
    HttpApiEndpoint.get("events", "/_studio/events", {
      headers: Schema.Struct({ cursor: Schema.optionalKey(P.LastEventId) }).pipe(
        Schema.encodeKeys({ cursor: "last-event-id" }),
      ),
      query: Schema.Struct({
        state: Schema.optionalKey(Schema.Array(Schema.String)),
      }),
      success: [
        HttpApiSchema.StreamSse({ events: sseEvents(ClientViewStreamEvent) }).pipe(
          HttpApiSchema.status(200),
        ),
      ],
      error: [...Problems.Common.members],
    }).annotate(OpenApi.Identifier, "view.events"),
  ),
);
