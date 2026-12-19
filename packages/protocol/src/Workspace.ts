/**
 * The workspace API: how an author works with a notebook's views through
 * Studio's gateway.
 *
 * Studio serves it at `/api` on the gateway's Studio origin to the browser
 * session that a `marimo-studio open` link establishes. It lists the
 * notebook's views and the providers and starters that make new ones,
 * creates, renames, and removes views, reads and writes a view's source
 * documents, issues the links that open views in frames, and streams every
 * change as records, so the Studio shell rebuilds its state from one
 * snapshot after any reconnect.
 *
 * @module
 */

import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema } from "effect";
import {
  HttpApi,
  HttpApiEndpoint,
  HttpApiError,
  HttpApiGroup,
  HttpApiMiddleware,
  HttpApiSchema,
  HttpApiSecurity,
  OpenApi,
} from "effect/http-api";

import {
  changed,
  ReadyEvent,
  removed,
  ResetEvent,
  sseEvents,
  withUnknownEvents,
} from "./internal/events.ts";
import { hostTransform, withStudioProblems } from "./internal/openapi.ts";
import * as P from "./internal/parameters.ts";

/** The path below which the gateway's Studio origin serves this API. */
export const BASE_PATH = "/api";

import { Diagnostic } from "./Diagnostic.ts";
import {
  ProviderKey,
  View,
  ViewEvent,
  ViewName,
  ViewRemovedEvent,
  ViewRevision,
  ViewStreamEvent,
} from "./View.ts";

const Text = Schema.String.check(Schema.isMinCodePoints(1));

export const BuildId = Text.annotate({
  description: "Identifies a build. Unique within the gateway.",
})
  .pipe(Schema.brand("BuildId"))
  .annotate({ identifier: "BuildId" });

export const DocumentId = Text.annotate({
  description:
    "Identifies a source document within the workspace. Clients compare\nit for equality and address the document by its view and path.\n",
})
  .pipe(Schema.brand("DocumentId"))
  .annotate({ identifier: "DocumentId" });

export const DocumentPath = Text.annotate({
  description:
    "A document's path below its view's directory, with `/` between\nsegments, such as `src/app.js`.\n",
})
  .pipe(Schema.brand("DocumentPath"))
  .annotate({ identifier: "DocumentPath" });

export const StarterId = Text.annotate({
  description:
    "Names an installed starter as `<provider>:<starter>`, such as\n`vanilla:default`.\n",
})
  .pipe(Schema.brand("StarterId"))
  .annotate({ identifier: "StarterId" });

export const Workspace = Schema.Struct({
  notebook: Schema.String.annotateKey({
    description: "The notebook's file, as a path on the gateway's machine.",
  }),
  editor: Schema.NullOr(Schema.String).annotateKey({
    description:
      "The link that opens the notebook in marimo's editor, in the session\nthe views read. Null when Studio attached to a marimo it did not start.\n",
  }),
  etag: S.Etag.annotateKey({
    description:
      "Changes whenever the notebook's Studio configuration or its set of\nviews changes. A client sends it as `If-Match` to create a view\nagainst the views it has seen.\n",
  }),
  default_view: Schema.NullOr(ViewName).annotateKey({
    description: "The view a notebook opens with. Null until the notebook has a view.",
  }),
  view_root: Schema.String.annotateKey({
    description: "Where view directories live, relative to the notebook's folder.",
  }),
}).annotate({
  description:
    "The notebook's Studio configuration, as it now is. A notebook\nwithout views has a workspace too: creating its first view\nconfigures it.\n",
  identifier: "Workspace",
});

export const BuildSucceeded = Schema.Struct({
  kind: Schema.Literal("succeeded"),
  revision: ViewRevision.annotateKey({
    description: "The revision the build published, which the view now serves.",
  }),
}).annotate({ identifier: "BuildSucceeded" });

export const BuildFailed = Schema.Struct({
  kind: Schema.Literal("failed"),
}).annotate({ identifier: "BuildFailed" });

export const BuildOutcome = Schema.Union([BuildSucceeded, BuildFailed]).annotate({
  description:
    "How a build ended, tagged on `kind`. `succeeded` published a\nrevision. `failed` published nothing, and its diagnostics say why.\n",
  identifier: "BuildOutcome",
});

export const BuildActivity = Schema.Literals(["building", "downloading"]).annotate({
  description:
    "What a running build spends its time on. `downloading` while its\nprovider fetches the dependencies it keeps for later builds, under a\nlimit of its own, and `building` otherwise.\n",
  identifier: "BuildActivity",
});

export const BuildRunning = Schema.Struct({
  status: Schema.Literal("running"),
  activity: BuildActivity,
}).annotate({ identifier: "BuildRunning" });

export const BuildCompleted = Schema.Struct({
  status: Schema.Literal("completed"),
  completed_at: S.Timestamp.annotateKey({ description: "When the build ended." }),
  outcome: BuildOutcome,
  diagnostics: Schema.Array(Diagnostic).annotateKey({
    description: "What the provider and Studio reported, warnings included.",
  }),
}).annotate({ identifier: "BuildCompleted" });

export const BuildState = Schema.Union([BuildRunning, BuildCompleted]).annotate({
  description:
    "Where a build is, tagged on `status`. A build is `running` until\nthe view's page matches its source, which can take more than one\nrun of the provider when the source changes while it builds. It is\n`completed` once that settles, and that state is final.\n",
  identifier: "BuildState",
});

export const Build = Schema.Struct({
  id: BuildId,
  view: ViewName.annotateKey({ description: "The view being built." }),
  started_at: S.Timestamp.annotateKey({ description: "When the build started." }),
  state: BuildState,
}).annotate({
  description:
    "One build of a view, which Studio starts when the view's build\ninputs change on disk. The stream keeps the latest build of each\nview: starting a new one removes the one before it, and removing a\nview removes its build.\n",
  identifier: "Build",
});

export const DocumentAccess = Schema.Literals(["edit", "read"]).annotate({
  description:
    "Whether the author may write the document. The view's provider\ndecides for every document but `view.toml`, which is always\neditable.\n",
  identifier: "DocumentAccess",
});

const documentFields = {
  id: DocumentId,
  view: ViewName.annotateKey({ description: "The view the document belongs to." }),
  path: DocumentPath,
  language: Schema.String.annotateKey({
    description: "The language to edit the document as, such as `javascript`.",
  }),
  access: DocumentAccess,
  label: Schema.NullOr(Schema.String).annotateKey({
    description: "A name to show for the document instead of its path.",
  }),
} as const;

export const Document = Schema.Struct({
  ...documentFields,
  revision: Schema.NullOr(S.Etag).annotateKey({
    description:
      "The etag of the document's content. A client sends it as\n`If-Match` to write the document. Null while the file does not exist.\n",
  }),
}).annotate({
  description:
    "One source document of a view: a UTF-8 text file the view's\nprovider lists, or the view's `view.toml`.\n",
  identifier: "Document",
});

export const DocumentContent = Schema.Struct({
  ...documentFields,
  revision: S.Etag.annotateKey({ description: "The etag of `content`." }),
  content: Schema.String.annotateKey({ description: "The document's text." }),
}).annotate({
  description: "A document and its text, as they were when the gateway read them.",
  identifier: "DocumentContent",
});

export const DocumentList = Schema.Struct({
  documents: Schema.Array(Document),
  diagnostics: Schema.Array(Diagnostic).annotateKey({
    description: "What the view's provider reported when it listed the documents.",
  }),
}).annotate({ identifier: "DocumentList" });

export const Availability = Schema.Struct({
  available: Schema.Boolean.annotateKey({
    description: "Whether the provider can build views on this machine.",
  }),
  version: Schema.NullOr(Schema.String).annotateKey({
    description: "The version of the tool the provider builds with.",
  }),
  reason: Schema.NullOr(Schema.String).annotateKey({
    description: "Why the provider cannot build, when it cannot.",
  }),
  action: Schema.NullOr(Schema.String).annotateKey({
    description: "What makes the provider available, when it is not.",
  }),
}).annotate({ identifier: "Availability" });

export const Provider = Schema.Struct({
  key: ProviderKey,
  title: Schema.String,
  summary: Schema.String,
  requirement: Schema.NullOr(Schema.String).annotateKey({
    description: "What the provider needs to build, such as `Quarto 1.9.38+`.",
  }),
  availability: Availability,
}).annotate({ description: "An installed view provider.", identifier: "Provider" });

export const ProviderList = Schema.Struct({ providers: Schema.Array(Provider) }).annotate({
  identifier: "ProviderList",
});

const settingFields = {
  key: Schema.String.annotateKey({
    description: "The name `settings` uses for this setting in `view.create`.",
  }),
  label: Schema.String,
  help: Schema.String,
} as const;

export const SettingChoice = Schema.Struct({
  value: Schema.String,
  label: Schema.String,
}).annotate({ identifier: "SettingChoice" });

export const BooleanSetting = Schema.Struct({
  kind: Schema.Literal("boolean"),
  ...settingFields,
  default: Schema.Boolean,
}).annotate({ identifier: "BooleanSetting" });

export const ChoiceSetting = Schema.Struct({
  kind: Schema.Literal("choice"),
  ...settingFields,
  default: Schema.String,
  choices: Schema.Array(SettingChoice),
}).annotate({ identifier: "ChoiceSetting" });

export const TextSetting = Schema.Struct({
  kind: Schema.Literal("text"),
  ...settingFields,
  default: Schema.String,
}).annotate({ identifier: "TextSetting" });

export const Setting = Schema.Union([BooleanSetting, ChoiceSetting, TextSetting]).annotate({
  description:
    "A value an author sets before a starter writes a new view's files,\ntagged on `kind`: a switch, a choice among `choices`, or text.\n",
  identifier: "Setting",
});

export const Starter = Schema.Struct({
  id: StarterId,
  title: Schema.String,
  summary: Schema.String,
  provider: ProviderKey,
  documents: Schema.Array(DocumentPath).annotateKey({
    description: "The documents the starter writes.",
  }),
  availability: Availability,
  format: Schema.NullOr(Schema.String),
  icon: Schema.NullOr(Schema.String),
  preview: Schema.NullOr(S.Etag).annotateKey({
    description:
      "The etag of the starter's preview image, which `starter.preview`\nserves. Null when the starter has none.\n",
  }),
  homepage: Schema.NullOr(Schema.String),
  requirement: Schema.NullOr(Schema.String),
  settings: Schema.Array(Setting),
}).annotate({ description: "An installed starting point for a new view.", identifier: "Starter" });

export const StarterList = Schema.Struct({
  starters: Schema.Array(Starter).annotateKey({
    description: "Every installed starter, those that can create a view here first.",
  }),
  default_starter: StarterId.annotateKey({
    description: "The starter a client offers when the author has not chosen one.",
  }),
}).annotate({ identifier: "StarterList" });

export const SourceItem = Schema.Struct({
  kind: Schema.Literals(["variable", "cell"]),
  name: Schema.String,
  status: Schema.Literals(["ready", "stale", "running", "error", "unrun", "unknown"]),
  preview: Schema.String,
}).annotate({ identifier: "SourceItem" });

export const RunningNotebook = Schema.Struct({
  attach: Text.annotateKey({
    description: "What `--attach` takes for this notebook.",
  }),
  name: Schema.String,
  path: Schema.NullOr(Schema.String),
  saved: Schema.Boolean.annotateKey({
    description:
      "Whether the workspace's configuration can name the notebook. Any other takes `--attach` each time the workspace opens.",
  }),
}).annotate({ identifier: "RunningNotebook" });

export const NotebookSource = Schema.Struct({
  name: Schema.NullOr(Schema.String).annotateKey({
    description: "The notebook's name in the workspace. Null for its default notebook.",
  }),
  path: Schema.NullOr(Schema.String),
  running: Schema.NullOr(RunningNotebook),
  editor: Schema.Literals(["here", "open", "closed", "unavailable"]).annotateKey({
    description:
      "Where marimo's editor is for the notebook: `here`, around the shell itself, `open` in a tab, `closed` when `source.open` opens it, or `unavailable` when its host does not offer that.",
  }),
  status: Schema.Literals(["connected", "offline", "ambiguous", "unavailable"]),
  results: Schema.Literals(["none", "running", "live", "saved"]).annotateKey({
    description:
      "What the notebook has to show. `live` results come from its runtime, whose values pages can read. `saved` results come from an earlier runtime. `running` is a run of a notebook without live results, or one Studio started.",
  }),
  reason: Schema.NullOr(Schema.String).annotateKey({
    description: "Why Studio does not read the notebook from the host the workspace names.",
  }),
  limits: Schema.NullOr(Schema.String).annotateKey({
    description: "What pages cannot do with the notebook because of its host.",
  }),
  items: Schema.Array(SourceItem),
  views: Schema.Array(Schema.String),
}).annotate({ identifier: "NotebookSource" });

export const Snippets = Schema.Struct({
  view: Schema.String,
  variable: Schema.String.annotateKey({ description: "Shows a variable." }),
  cell: Schema.String.annotateKey({ description: "Shows a named cell." }),
}).annotate({
  description:
    "What an author pastes into a view's source to show a notebook result,\nas the view's provider writes it. `$name` stands for the name the view\nuses for the result, such as `total` or `rates:total`.\n",
  identifier: "Snippets",
});

export const UnansweredHost = Schema.Struct({
  name: Schema.String,
  reason: Schema.String,
}).annotate({ identifier: "UnansweredHost" });

export const SourceList = Schema.Struct({
  sources: Schema.Array(NotebookSource),
  snippets: Schema.Array(Snippets).annotateKey({
    description: "The snippets of each view whose provider can be loaded.",
  }),
  available: Schema.Array(RunningNotebook).annotateKey({
    description: "Running notebooks the workspace does not read.",
  }),
  unanswered: Schema.Array(UnansweredHost).annotateKey({
    description: "The hosts the workspace names that did not list their notebooks, and why.",
  }),
}).annotate({ identifier: "SourceList" });

export const AddSourceRequest = Schema.Struct({
  name: Text,
  attach: Text,
}).annotate({ identifier: "AddSourceRequest" });

export const OpenSourceRequest = Schema.Struct({
  name: Schema.NullOr(Text).annotateKey({
    description: "The notebook to open, by its name in the workspace. Null for the default.",
  }),
}).annotate({ identifier: "OpenSourceRequest" });

export const OpenedSource = Schema.Struct({
  url: Schema.NullOr(Schema.String).annotateKey({
    description:
      "The editor's page for the client to open. Null when the host opened it in the author's browser.",
  }),
}).annotate({ identifier: "OpenedSource" });

export const ViewList = Schema.Struct({ views: Schema.Array(View) }).annotate({
  identifier: "ViewList",
});

export const BuildList = Schema.Struct({
  builds: Schema.Array(Build).annotateKey({
    description: "The latest build of each view that has one.",
  }),
}).annotate({ identifier: "BuildList" });

export const CreateViewRequest = Schema.Struct({
  name: ViewName,
  starter: StarterId,
  title: Schema.optionalKey(
    Schema.String.annotateKey({
      description: "The view's title. Omitted means a title derived from `name`.",
    }),
  ),
  settings: Schema.optionalKey(
    Schema.Record(Schema.String, Schema.Union([Schema.String, Schema.Boolean])).annotateKey({
      description:
        "Values for the starter's settings by `key`. A setting left out\nkeeps its default.\n",
    }),
  ),
  default: Schema.optionalKey(
    Schema.Boolean.annotateKey({
      description:
        "Whether the new view becomes the default. A notebook's first view\nalways does.\n",
    }),
  ),
}).annotate({ identifier: "CreateViewRequest" });

export const UpdateViewRequest = Schema.Struct({
  name: Schema.optionalKey(
    ViewName.annotateKey({
      description: "A new name. The view moves to a new directory and page.",
    }),
  ),
  default: Schema.optionalKey(
    Schema.Literal(true).annotateKey({
      description: "Makes the view the notebook's default view.",
    }),
  ),
}).annotate({ identifier: "UpdateViewRequest" });

export const ViewLaunch = Schema.Struct({
  view: ViewName,
  url: Schema.String.annotateKey({
    description:
      "The launch page on the view's own origin, with a one-time key in\nits fragment, such as\n`http://127.0.0.1:53124/_studio/open?view=report#key=…`, or, when\nStudio serves on the origin of marimo's editor, the view's page below a\npath token, relative to the shell's document, such as\n`../../v/<token>/report/`.\n",
  }),
}).annotate({
  description:
    "A link that opens a view in a frame or a tab. The launch page\nredeems the key for the view session, which the view's page and its\nStudio API take, and then shows the view. A link below a path token\nopens the view directly.\n",
  identifier: "ViewLaunch",
});

export const WriteDocumentRequest = Schema.Struct({
  content: Schema.String.annotateKey({ description: "The document's new text." }),
}).annotate({ identifier: "WriteDocumentRequest" });

const problem = <const Kind extends string>(kind: Kind) =>
  `urn:marimo-studio:problem:${kind}` as const;

export class SourceConflictProblem extends HttpApiError.Problem<SourceConflictProblem>()(
  "SourceConflictProblem",
  { type: problem("source-conflict"), status: 412, title: "Source changed" },
  {
    document: Schema.NullOr(DocumentContent).annotateKey({
      description: "The document as it now is. Null when the file no longer exists.",
    }),
  },
  {
    description:
      "The document changed since the client read the revision it sent,\nso nothing was written. The problem carries the document as it\nnow is.\n",
  },
) {}

export class ViewChangedProblem extends HttpApiError.Problem<ViewChangedProblem>()(
  "ViewChangedProblem",
  { type: problem("view-generation-conflict"), status: 412, title: "View changed" },
  {
    view: Schema.NullOr(View).annotateKey({
      description: "The view as it now is. Null when it no longer exists.",
    }),
  },
  {
    description:
      "The view changed since the client read the etag it sent, so\nnothing changed. The problem carries the view as it now is.\n",
  },
) {}

export class WorkspaceChangedProblem extends HttpApiError.Problem<WorkspaceChangedProblem>()(
  "WorkspaceChangedProblem",
  {
    type: problem("workspace-generation-conflict"),
    status: 412,
    title: "Workspace changed",
  },
  { workspace: Workspace.annotateKey({ description: "The workspace as it now is." }) },
  {
    description:
      "The notebook's configuration or views changed since the client\nread the etag it sent, so nothing changed. The problem carries the\nworkspace as it now is.\n",
  },
) {}

/** Admits requests that carry the browser session of the gateway they reach. */
export class Session extends HttpApiMiddleware.Service<Session>()(
  "@marimo-studio/protocol/Workspace/Session",
  {
    security: {
      session: HttpApiSecurity.apiKey({ in: "cookie", key: "studio_session" }).pipe(
        HttpApiSecurity.annotate(
          OpenApi.Description,
          "The Studio session that the Studio link `marimo-studio open`\nprints establishes through `/open` on the Studio origin. The gateway\nnames its session cookie `studio_` and sixteen hexadecimal digits\nthat differ per origin and process, and the Studio origin accepts\nonly its own, so the session of a view's origin does not open this\nAPI. The cookie is `HttpOnly`, so a page sends it\nwithout reading it. The gateway answers only requests from the\nStudio origin's own pages over loopback: a request whose\n`Sec-Fetch-Site` is not `same-origin`, or whose `Origin` names\nanother origin, a view's origin included, is `forbidden`, and a\nrequest that changes state must carry the Studio origin.\n",
        ),
      ),
    },
    error: [Problems.UnauthorizedProblem, Problems.ForbiddenProblem],
  },
) {}

/** Every problem the workspace API answers with. `type` tells them apart. */
export const Problem = Schema.Union([
  Problems.InvalidRequestProblem,
  Problems.UnauthorizedProblem,
  Problems.ForbiddenProblem,
  Problems.NotFoundProblem,
  Problems.MethodNotAllowedProblem,
  Problems.ConflictProblem,
  Problems.InternalProblem,
  SourceConflictProblem,
  ViewChangedProblem,
  WorkspaceChangedProblem,
]).annotate({
  description:
    "An error, as an RFC 9457 problem served as `application/problem+json`.\n`type` says which. A client ignores members it does not recognize.\n",
  identifier: "WorkspaceProblem",
});

const Common = [...Problems.Common.members];
const Mutation = [...Problems.Common.members, Problems.ConflictProblem];

const viewParams = Schema.Struct({
  viewName: ViewName.annotateKey({ description: "The view's name." }),
}).pipe(Schema.encodeKeys({ viewName: "view_name" }));

const documentParams = Schema.Struct({
  viewName: ViewName.annotateKey({ description: "The view's name." }),
  path: DocumentPath.annotateKey({
    description: "The document's path, percent-encoded as one path segment.",
  }),
}).pipe(Schema.encodeKeys({ viewName: "view_name", path: "path" }));

const preconditioned = (description: string) =>
  Schema.Struct({
    idempotencyKey: P.IdempotencyKey,
    ifMatch: S.Etag.annotateKey({ description }),
  }).pipe(Schema.encodeKeys({ idempotencyKey: "idempotency-key", ifMatch: "if-match" }));

export const WorkspaceEvent = changed("workspace", "Workspace", Workspace);
export const DocumentEvent = changed("document", "Document", Document);
export const BuildEvent = changed("build", "Build", Build);
export const DocumentRemovedEvent = removed("document", "Document");
export const BuildRemovedEvent = removed("build", "Build");

export const StreamEvent = Schema.Union([
  WorkspaceEvent,
  ViewEvent,
  DocumentEvent,
  BuildEvent,
  ViewRemovedEvent,
  DocumentRemovedEvent,
  BuildRemovedEvent,
  ResetEvent,
  ReadyEvent,
]).annotate({
  description:
    "Any event the workspace stream carries. Snapshot records and\n`reset` omit the cursor, and `ready` and live events carry it.\nClients ignore event names they do not recognize.\n",
  identifier: "WorkspaceStreamEvent",
});
export type StreamEvent = typeof StreamEvent.Type;

export const ReadWorkspace = HttpApiEndpoint.get("readWorkspace", "/workspace", {
  success: [Workspace.pipe(HttpApiSchema.status(200))],
  error: Common,
})
  .annotate(OpenApi.Identifier, "workspace.read")
  .annotate(OpenApi.Summary, "Read the notebook's Studio configuration");

const makeEvents = <E extends Schema.Constraint>(events: E) =>
  HttpApiEndpoint.get("events", "/events", {
    headers: Schema.Struct({ cursor: Schema.optionalKey(P.LastEventId) }).pipe(
      Schema.encodeKeys({ cursor: "last-event-id" }),
    ),
    success: [
      HttpApiSchema.StreamSse({ events: sseEvents(events) })
        .pipe(HttpApiSchema.status(200))
        .annotateKey({
          description: "The workspace, then changes, as server-sent events.",
        }),
    ],
    error: Common,
  })
    .annotate(OpenApi.Identifier, "workspace.events")
    .annotate(OpenApi.Summary, "Follow the workspace as a stream")
    .annotate(
      OpenApi.Description,
      "Sends the workspace, every view, each view's documents, and the\nlatest build of each view, then every change as it happens, as\nserver-sent events. The stream follows the host protocol's rules:\nsnapshot records carry no `id`, a `ready` event with an `id` ends\nthe snapshot, and live events carry an `id` and a `time`. A record\nevent replaces the earlier record with the same identity: the\nworkspace, a view's `name`, or a document's or build's `id`.\n\nA client that reconnects sends the last `id` it received as\n`Last-Event-ID`. When nothing changed since, the gateway answers\nwith `ready` alone. Otherwise it sends `reset`, and the client\ndiscards its records and receives a fresh snapshot. A cursor from\nan earlier gateway process always resets. The gateway writes a\n`: ping` comment every fifteen seconds when nothing else is\nhappening, and ends a stream that falls too far behind, so the\nclient reconnects with its cursor.\n\nA document changed on disk arrives as a `document` event with its\nnew `revision`. A change to a view's build inputs starts a\n`build`, which replaces the view's previous build. When it\nsucceeds, the `view` event that follows carries the new\n`revision`. When it fails, the view keeps its revision and the\nbuild's diagnostics say why.\n",
    );

export const ListProviders = HttpApiEndpoint.get("listProviders", "/providers", {
  success: [ProviderList.pipe(HttpApiSchema.status(200))],
  error: Common,
})
  .annotate(OpenApi.Identifier, "provider.list")
  .annotate(OpenApi.Summary, "List the installed view providers");

export const ListStarters = HttpApiEndpoint.get("listStarters", "/starters", {
  success: [StarterList.pipe(HttpApiSchema.status(200))],
  error: Common,
})
  .annotate(OpenApi.Identifier, "starter.list")
  .annotate(OpenApi.Summary, "List the starters a new view can begin from")
  .annotate(
    OpenApi.Description,
    "Returns every installed starter with its provider's availability in\nthe notebook's environment.\n",
  );

export const ReadStarterPreview = HttpApiEndpoint.get(
  "readStarterPreview",
  "/starters/:starter_id/preview",
  {
    params: Schema.Struct({ starterId: StarterId }).pipe(
      Schema.encodeKeys({ starterId: "starter_id" }),
    ),
    success: [
      HttpApiSchema.StreamUint8Array({ contentType: "image/*" })
        .pipe(HttpApiSchema.status(200))
        .annotateKey({ description: "The image, with its `ETag`." }),
    ],
    error: Common,
  },
)
  .annotate(OpenApi.Identifier, "starter.preview")
  .annotate(OpenApi.Summary, "Fetch a starter's preview image")
  .annotate(
    OpenApi.Description,
    "Answers with the image a starter shows in a picker, or `not-found`\nfor a starter without one.\n",
  );

export const ListSources = HttpApiEndpoint.get("listSources", "/sources", {
  success: [SourceList.pipe(HttpApiSchema.status(200))],
  error: Common,
})
  .annotate(OpenApi.Identifier, "source.list")
  .annotate(OpenApi.Summary, "Inspect notebook results and discover running notebooks");

export const AddSource = HttpApiEndpoint.post("addSource", "/sources", {
  headers: preconditioned("The workspace etag the author saw."),
  payload: AddSourceRequest,
  success: [HttpApiSchema.NoContent],
  error: [...Mutation, WorkspaceChangedProblem],
})
  .annotate(OpenApi.Identifier, "source.add")
  .annotate(OpenApi.Summary, "Name a running notebook in the workspace's configuration");

export const OpenSource = HttpApiEndpoint.post("openSource", "/sources/open", {
  headers: preconditioned("The workspace etag the author saw."),
  payload: OpenSourceRequest,
  success: [OpenedSource.pipe(HttpApiSchema.status(200))],
  error: [...Mutation, WorkspaceChangedProblem],
})
  .annotate(OpenApi.Identifier, "source.open")
  .annotate(OpenApi.Summary, "Show a notebook in marimo's editor")
  .annotate(
    OpenApi.Description,
    "Asks the notebook's host for `notebook.open`. marimo on this machine opens the\neditor in the author's browser. A host the workspace names may run elsewhere, so\nthe client opens the page it answers with, which carries no access token. A\nnotebook that no host serves is a `conflict`.\n",
  );

export const ListViews = HttpApiEndpoint.get("listViews", "/views", {
  success: [ViewList.pipe(HttpApiSchema.status(200))],
  error: Common,
})
  .annotate(OpenApi.Identifier, "view.list")
  .annotate(OpenApi.Summary, "List the notebook's views");

export const CreateView = HttpApiEndpoint.post("createView", "/views", {
  headers: preconditioned(
    "The workspace `etag` the client last read. The gateway answers\n`workspace-generation-conflict` when the workspace has changed.\n",
  ),
  payload: CreateViewRequest,
  success: [
    View.pipe(HttpApiSchema.status(201)).annotateKey({ description: "The view was created." }),
  ],
  error: [...Mutation, WorkspaceChangedProblem],
})
  .annotate(OpenApi.Identifier, "view.create")
  .annotate(OpenApi.Summary, "Create a view from a starter")
  .annotate(
    OpenApi.Description,
    "Writes the starter's files into a new view directory and adds the\nview to the notebook, configuring the notebook first when it has no\nviews. The response carries the view as created, and the stream\nreports it, its documents, and its first build. A name that is\ntaken or a starter whose provider is unavailable is a `conflict`,\nand a name Studio does not accept is `invalid-request`.\n",
  );

export const ReadView = HttpApiEndpoint.get("readView", "/views/:view_name", {
  params: viewParams,
  success: [View.pipe(HttpApiSchema.status(200))],
  error: Common,
})
  .annotate(OpenApi.Identifier, "view.read")
  .annotate(OpenApi.Summary, "Read a view");

export const UpdateView = HttpApiEndpoint.patch("updateView", "/views/:view_name", {
  params: viewParams,
  headers: preconditioned(
    "The view's `etag` the client last read. The gateway answers\n`view-generation-conflict` when the view has changed.\n",
  ),
  payload: UpdateViewRequest,
  success: [
    View.pipe(HttpApiSchema.status(200)).annotateKey({
      description: "The view as it now is, under its new name when it has one.",
    }),
  ],
  error: [...Mutation, ViewChangedProblem],
})
  .annotate(OpenApi.Identifier, "view.update")
  .annotate(OpenApi.Summary, "Rename a view or make it the default")
  .annotate(
    OpenApi.Description,
    "Applies `name`, then `default`. A rename moves the view's\ndirectory and page, so the stream removes the view under its old\nname and adds it under the new one. Renaming to a name that is\ntaken is a `conflict`. A view whose page files are being sent at\nthat moment is a `conflict` too, and the client can retry.\n",
  );

export const DeleteView = HttpApiEndpoint.delete("deleteView", "/views/:view_name", {
  params: viewParams,
  headers: preconditioned(
    "The view's `etag` the client last read. The gateway answers\n`view-generation-conflict` when the view has changed.\n",
  ),
  success: [
    Schema.Void.pipe(HttpApiSchema.status(204)).annotateKey({
      description: "The view was deleted.",
    }),
  ],
  error: [...Mutation, ViewChangedProblem],
})
  .annotate(OpenApi.Identifier, "view.delete")
  .annotate(OpenApi.Summary, "Delete a view")
  .annotate(
    OpenApi.Description,
    "Removes the view's directory and its builds. Deleting a notebook's\nlast view is a `conflict`. When the deleted view was the default,\nanother view becomes the default.\n",
  );

export const LaunchView = HttpApiEndpoint.post("launchView", "/views/:view_name/launches", {
  params: viewParams,
  headers: preconditioned(
    "The view's `etag` the client last read. The gateway answers\n`view-generation-conflict` when the view has changed.\n",
  ),
  success: [
    ViewLaunch.pipe(HttpApiSchema.status(200)).annotateKey({
      description: "The link that opens the view, once.",
    }),
  ],
  error: [...Mutation, ViewChangedProblem],
})
  .annotate(OpenApi.Identifier, "view.launch")
  .annotate(OpenApi.Summary, "Issue a link that opens a view")
  .annotate(
    OpenApi.Description,
    "Draws a launch key for the view and answers with the launch page\non the view's own origin, the key in its fragment. The Studio shell loads the\nlink in a frame to show the view. The key opens that view alone, and\nonly once: loading the link again after the key was redeemed shows\nthe view only to a browser that already holds the view session. A\nretry with the same `Idempotency-Key` answers with the same link.\nThe request has no body.\n",
  );

export const ListBuilds = HttpApiEndpoint.get("listBuilds", "/builds", {
  success: [BuildList.pipe(HttpApiSchema.status(200))],
  error: Common,
})
  .annotate(OpenApi.Identifier, "build.list")
  .annotate(OpenApi.Summary, "List the latest build of each view");

export const ListDocuments = HttpApiEndpoint.get("listDocuments", "/views/:view_name/documents", {
  params: viewParams,
  success: [DocumentList.pipe(HttpApiSchema.status(200))],
  error: Common,
})
  .annotate(OpenApi.Identifier, "document.list")
  .annotate(OpenApi.Summary, "List a view's source documents")
  .annotate(
    OpenApi.Description,
    "Returns the documents the view's provider lists, and `view.toml`.\nWhen the provider cannot inspect the view, the list holds\n`view.toml` alone and the diagnostics say why, so the author can\nrepair the view.\n",
  );

export const ReadDocument = HttpApiEndpoint.get(
  "readDocument",
  "/views/:view_name/documents/:path",
  {
    params: documentParams,
    success: [DocumentContent.pipe(HttpApiSchema.status(200))],
    error: Common,
  },
)
  .annotate(OpenApi.Identifier, "document.read")
  .annotate(OpenApi.Summary, "Read a source document")
  .annotate(
    OpenApi.Description,
    "Returns the document's text and the revision it was read at. A path\nthe view does not list is `not-found`.\n",
  );

export const WriteDocument = HttpApiEndpoint.put(
  "writeDocument",
  "/views/:view_name/documents/:path",
  {
    params: documentParams,
    headers: preconditioned(
      "The document `revision` the client last read. The gateway answers\n`source-conflict` with the current document when it differs.\n",
    ),
    payload: WriteDocumentRequest,
    success: [
      Document.pipe(HttpApiSchema.status(200)).annotateKey({
        description: "The document with the revision of the text written.",
      }),
    ],
    error: [...Mutation, SourceConflictProblem],
  },
)
  .annotate(OpenApi.Identifier, "document.write")
  .annotate(OpenApi.Summary, "Replace a source document")
  .annotate(
    OpenApi.Description,
    "Replaces the document's text in one atomic write, when its revision\nstill matches `If-Match`. A document the provider lists as `read`\nis `forbidden`. Text larger than Studio's source limit, or a\n`view.toml` that names another provider, is `invalid-request`. The\nwrite changes the view's build inputs, so a `build` follows on the\nstream.\n",
  );

const makeGroup = <E extends Schema.Constraint>(events: E) =>
  HttpApiGroup.make("Workspace").add(
    ReadWorkspace,
    makeEvents(events),
    ListProviders,
    ListStarters,
    ReadStarterPreview,
    ListSources,
    AddSource,
    OpenSource,
    ListViews,
    CreateView,
    ReadView,
    UpdateView,
    DeleteView,
    LaunchView,
    ListBuilds,
    ListDocuments,
    ReadDocument,
    WriteDocument,
  );

export const group = makeGroup(StreamEvent);

/** The workspace API, as the gateway serves it. */
export const Api = HttpApi.make("Workspace")
  .add(group)
  .middleware(Session)
  .annotate(HttpApi.PayloadParseOptions, { onExcessProperty: "error" })
  .annotate(HttpApi.AdditionalSchemas, [
    StreamEvent,
    ViewStreamEvent,
    Problem,
    Problems.UnknownProblem,
  ])
  .annotate(
    OpenApi.Transform,
    // The host protocol's transform closes request bodies, opens responses,
    // and requires the members every problem carries.
    withStudioProblems(hostTransform),
  )
  .annotate(OpenApi.Title, "marimo Studio workspace API")
  .annotate(OpenApi.Version, "1.0.0")
  .annotate(
    OpenApi.Description,
    "How an author works with a notebook's views through a Studio\ngateway, at `/api` on the gateway's Studio origin. Reads are\n`GET` requests without keys. Every mutation carries an\n`Idempotency-Key` and an `If-Match` precondition naming the state\nthe client read, answers with the record it touched, and answers a\nstale precondition with `412` and the current state. A `conflict`\nmeans the current state does not allow the request, so reading\nagain does not help. Clients ignore fields and event names they do\nnot recognize, and the gateway rejects a request body with a member\nit does not declare.\n",
  );

/** Any event of the workspace stream, including names a later gateway adds. */
export const ClientStreamEvent = withUnknownEvents(StreamEvent);
export type ClientStreamEvent = typeof ClientStreamEvent.Type;

/** The API a client derives its typed client from. */
export const ClientApi = HttpApi.make("WorkspaceClient")
  .add(makeGroup(ClientStreamEvent))
  .middleware(Session);
