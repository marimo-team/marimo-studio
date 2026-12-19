# Copyright 2026 Marimo. All rights reserved.
# Generated from packages/protocol.
# Do not edit. Regenerate with `pnpm protocol:generate`.
# ruff: noqa: TC003 - msgspec resolves annotations at runtime
# ruff: noqa: RUF036 - the generator orders unions, not the wire shape

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal, NewType, TypeAlias

from msgspec import UNSET, Meta, Struct, UnsetType


class AddSourceRequest(Struct, frozen=True, forbid_unknown_fields=True):
    attach: Annotated[str, Meta(min_length=1)]
    name: Annotated[str, Meta(min_length=1)]


class Availability(Struct, frozen=True):
    action: (
        Annotated[
            str,
            Meta(
                description="What makes the provider available, when it is not."
            ),
        ]
        | None
    )
    available: Annotated[
        bool,
        Meta(
            description="Whether the provider can build views on this machine."
        ),
    ]
    reason: (
        Annotated[
            str,
            Meta(description="Why the provider cannot build, when it cannot."),
        ]
        | None
    )
    version: (
        Annotated[
            str,
            Meta(
                description="The version of the tool the provider builds with."
            ),
        ]
        | None
    )


class BooleanSetting(Struct, frozen=True, tag_field="kind", tag="boolean"):
    default: bool
    help: str
    key: Annotated[
        str,
        Meta(
            description="The name `settings` uses for this setting in `view.create`."
        ),
    ]
    label: str


BuildActivity: TypeAlias = Annotated[
    Literal["building", "downloading"],
    Meta(
        description="What a running build spends its time on. `downloading` while its\nprovider fetches the dependencies it keeps for later builds, under a\nlimit of its own, and `building` otherwise.\n"
    ),
]


class BuildFailed(Struct, frozen=True, tag_field="kind", tag="failed"):
    pass


if TYPE_CHECKING:
    BuildId = NewType("BuildId", str)
else:
    BuildId = NewType(
        "BuildId",
        Annotated[
            str,
            Meta(
                description="Identifies a build. Unique within the gateway.",
                min_length=1,
            ),
        ],
    )


class BuildRunning(Struct, frozen=True, tag_field="status", tag="running"):
    activity: BuildActivity


if TYPE_CHECKING:
    BundleId = NewType("BundleId", str)
else:
    BundleId = NewType(
        "BundleId",
        Annotated[
            str,
            Meta(
                description="Identifies a bundle by its content: the SHA-256 of its files, their\nmedia types, its main and preview files, and its regions.\n"
            ),
        ],
    )


if TYPE_CHECKING:
    CellId = NewType("CellId", str)
else:
    CellId = NewType(
        "CellId",
        Annotated[
            str,
            Meta(
                description="Identifies a cell within its notebook. Stable while the host serves the notebook; whether it survives a reload of the store depends on the format. `setup` is the setup cell.",
                min_length=1,
            ),
        ],
    )


class ConflictProblem(
    Struct, frozen=True, tag_field="type", tag="urn:marimo:problem:conflict"
):
    detail: str | UnsetType = UNSET
    instance: str | UnsetType = UNSET
    status: Literal[409] = 409
    title: str = "Conflict"


DocumentAccess: TypeAlias = Annotated[
    Literal["edit", "read"],
    Meta(
        description="Whether the author may write the document. The view's provider\ndecides for every document but `view.toml`, which is always\neditable.\n"
    ),
]


if TYPE_CHECKING:
    DocumentId = NewType("DocumentId", str)
else:
    DocumentId = NewType(
        "DocumentId",
        Annotated[
            str,
            Meta(
                description="Identifies a source document within the workspace. Clients compare\nit for equality and address the document by its view and path.\n",
                min_length=1,
            ),
        ],
    )


if TYPE_CHECKING:
    DocumentPath = NewType("DocumentPath", str)
else:
    DocumentPath = NewType(
        "DocumentPath",
        Annotated[
            str,
            Meta(
                description="A document's path below its view's directory, with `/` between\nsegments, such as `src/app.js`.\n",
                min_length=1,
            ),
        ],
    )


if TYPE_CHECKING:
    Etag = NewType("Etag", str)
else:
    Etag = NewType(
        "Etag",
        Annotated[
            str,
            Meta(
                description="An identifier a host derives from content, so the same content has the same etag. It is opaque to clients. They read etags from the stream and from responses, and send them back as preconditions.",
                min_length=1,
            ),
        ],
    )


class ForbiddenProblem(
    Struct, frozen=True, tag_field="type", tag="urn:marimo:problem:forbidden"
):
    detail: str | UnsetType = UNSET
    instance: str | UnsetType = UNSET
    status: Literal[403] = 403
    title: str = "Forbidden"


class InternalProblem(
    Struct, frozen=True, tag_field="type", tag="urn:marimo:problem:internal"
):
    detail: str | UnsetType = UNSET
    instance: str | UnsetType = UNSET
    status: Literal[500] = 500
    title: str = "Internal error"


class InvalidRequestProblem(
    Struct,
    frozen=True,
    tag_field="type",
    tag="urn:marimo:problem:invalid-request",
):
    detail: str | UnsetType = UNSET
    instance: str | UnsetType = UNSET
    status: Literal[400] = 400
    title: str = "Invalid request"


class MethodNotAllowedProblem(
    Struct,
    frozen=True,
    tag_field="type",
    tag="urn:marimo:problem:method-not-allowed",
):
    detail: str | UnsetType = UNSET
    instance: str | UnsetType = UNSET
    status: Literal[405] = 405
    title: str = "Method not allowed"


class NotFoundProblem(
    Struct, frozen=True, tag_field="type", tag="urn:marimo:problem:not-found"
):
    detail: str | UnsetType = UNSET
    instance: str | UnsetType = UNSET
    status: Literal[404] = 404
    title: str = "Not found"


Name: TypeAlias = Annotated[
    str,
    Meta(
        description="The notebook to open, by its name in the workspace. Null for the default.",
        min_length=1,
    ),
]


class OpenSourceRequest(Struct, frozen=True, forbid_unknown_fields=True):
    name: (
        Annotated[
            Name,
            Meta(
                description="The notebook to open, by its name in the workspace. Null for the default."
            ),
        ]
        | None
    )


class OpenedSource(Struct, frozen=True):
    url: (
        Annotated[
            str,
            Meta(
                description="The editor's page for the client to open. Null when the host opened it in the author's browser."
            ),
        ]
        | None
    )


if TYPE_CHECKING:
    ProviderKey = NewType("ProviderKey", str)
else:
    ProviderKey = NewType(
        "ProviderKey",
        Annotated[
            str,
            Meta(
                description="Names an installed view provider, such as `vanilla` or `typst`.",
                min_length=1,
            ),
        ],
    )


class ReadyEvent(Struct, frozen=True, tag_field="event", tag="ready"):
    data: Annotated[dict[str, Any], Meta(max_length=0)]
    id: Annotated[
        str,
        Meta(
            description="The resume cursor. Omitted on snapshot and reset events.",
            min_length=1,
        ),
    ]


class Rect(Struct, frozen=True):
    height: float | Literal["Infinity", "-Infinity", "NaN"]
    width: float | Literal["Infinity", "-Infinity", "NaN"]
    x: float | Literal["Infinity", "-Infinity", "NaN"]
    y: float | Literal["Infinity", "-Infinity", "NaN"]


AbsentItem: TypeAlias = Annotated[str, Meta(min_length=1)]


class RenderFile(Struct, frozen=True):
    media_type: Annotated[
        str,
        Meta(
            description="The file's media type, such as `application/pdf`.",
            min_length=1,
        ),
    ]
    path: str
    size: Annotated[int, Meta(description="The file's length in bytes.", ge=0)]
    url: Annotated[
        str,
        Meta(
            description="Where the page fetches the file, relative to the view's root. It\nnames the file by content, so its bytes never change, and it\nanswers byte ranges.\n",
            min_length=1,
        ),
    ]


class RenderRead(Struct, frozen=True):
    cell_id: (
        Annotated[
            CellId,
            Meta(
                description="The cell that produced the result the render read. Null without one."
            ),
        ]
        | None
    )
    cell_name: (
        Annotated[
            str,
            Meta(
                description="That cell's name, `_` for an anonymous cell. Null without a cell."
            ),
        ]
        | None
    )
    kind: Annotated[
        Literal["value", "output", "cell"],
        Meta(
            description="`value` reads a value as JSON, `output` places a value as media,\nand `cell` places a named cell's output.\n"
        ),
    ]
    target: Annotated[
        str,
        Meta(
            description="The value selector or the cell name the render reads, such as `summary.rooms`.",
            min_length=1,
        ),
    ]


class RenderReady(Struct, frozen=True, tag_field="status", tag="ready"):
    pass


Label: TypeAlias = Annotated[
    str,
    Meta(
        description="A readable name for the part. Null names it by its first read.",
        max_length=256,
        min_length=1,
    ),
]


Page: TypeAlias = Annotated[
    int,
    Meta(
        description="The PDF page, counted from 1. Null for an image or a video.",
        ge=1,
    ),
]


Read: TypeAlias = Annotated[str, Meta(max_length=4096, min_length=1)]


class RenderRendering(
    Struct, frozen=True, tag_field="status", tag="rendering"
):
    pass


if TYPE_CHECKING:
    RenderSource = NewType("RenderSource", str)
else:
    RenderSource = NewType("RenderSource", str)


class ResetEvent(Struct, frozen=True, tag_field="event", tag="reset"):
    data: Annotated[dict[str, Any], Meta(max_length=0)]
    id: (
        Annotated[
            str,
            Meta(
                description="The resume cursor. Omitted on snapshot and reset events.",
                min_length=1,
            ),
        ]
        | UnsetType
    ) = UNSET


class RunningNotebook(Struct, frozen=True):
    attach: Annotated[
        str,
        Meta(
            description="What `--attach` takes for this notebook.",
            min_length=1,
        ),
    ]
    name: str
    path: str | None
    saved: Annotated[
        bool,
        Meta(
            description="Whether the workspace's configuration can name the notebook. Any other takes `--attach` each time the workspace opens."
        ),
    ]


class SettingChoice(Struct, frozen=True):
    label: str
    value: str


class Snippets(Struct, frozen=True):
    cell: Annotated[str, Meta(description="Shows a named cell.")]
    variable: Annotated[str, Meta(description="Shows a variable.")]
    view: str


class SourceItem(Struct, frozen=True):
    kind: Literal["variable", "cell"]
    name: str
    preview: str
    status: Literal["ready", "stale", "running", "error", "unrun", "unknown"]


class SourceLocation(Struct, frozen=True):
    column: Annotated[int, Meta(ge=1)]
    line: Annotated[int, Meta(ge=1)]
    path: Annotated[
        str, Meta(description="The file, relative to the view's directory.")
    ]


if TYPE_CHECKING:
    StarterId = NewType("StarterId", str)
else:
    StarterId = NewType(
        "StarterId",
        Annotated[
            str,
            Meta(
                description="Names an installed starter as `<provider>:<starter>`, such as\n`vanilla:default`.\n",
                min_length=1,
            ),
        ],
    )


class TextSetting(Struct, frozen=True, tag_field="kind", tag="text"):
    default: str
    help: str
    key: Annotated[
        str,
        Meta(
            description="The name `settings` uses for this setting in `view.create`."
        ),
    ]
    label: str


Timestamp: TypeAlias = Annotated[
    datetime,
    Meta(
        description="A date and time with its offset from UTC, as RFC 3339 writes it."
    ),
]


class UnansweredHost(Struct, frozen=True):
    name: str
    reason: str


class UnauthorizedProblem(
    Struct,
    frozen=True,
    tag_field="type",
    tag="urn:marimo:problem:unauthorized",
):
    detail: str | UnsetType = UNSET
    instance: str | UnsetType = UNSET
    status: Literal[401] = 401
    title: str = "Unauthorized"


class UnknownProblem(Struct, frozen=True):
    status: Annotated[
        int,
        Meta(
            description="The HTTP status code of the response.", ge=400, le=599
        ),
    ]
    title: Annotated[
        str,
        Meta(
            description="A short, human-readable name for the kind of problem."
        ),
    ]
    type: Annotated[
        str, Meta(description="What kind of problem this is, as a URI.")
    ]
    detail: (
        Annotated[
            str,
            Meta(
                description="A human-readable explanation of what went wrong this time."
            ),
        ]
        | UnsetType
    ) = UNSET


if TYPE_CHECKING:
    ViewName = NewType("ViewName", str)
else:
    ViewName = NewType(
        "ViewName",
        Annotated[
            str,
            Meta(
                description="Names a view within its notebook. It is the name of the view's\ndirectory and the first segment of its page's path, so a renamed\nview is a new view to clients.\n",
                min_length=1,
            ),
        ],
    )


if TYPE_CHECKING:
    ViewRevision = NewType("ViewRevision", str)
else:
    ViewRevision = NewType(
        "ViewRevision",
        Annotated[
            str,
            Meta(
                description="Identifies one published build of a view: an immutable set of page\nfiles and the grant they were built with. Clients compare revisions\nfor equality.\n",
                min_length=1,
            ),
        ],
    )


class Workspace(Struct, frozen=True):
    default_view: (
        Annotated[
            ViewName,
            Meta(
                description="The view a notebook opens with. Null until the notebook has a view."
            ),
        ]
        | None
    )
    editor: (
        Annotated[
            str,
            Meta(
                description="The link that opens the notebook in marimo's editor, in the session\nthe views read. Null when Studio attached to a marimo it did not start.\n"
            ),
        ]
        | None
    )
    etag: Annotated[
        Etag,
        Meta(
            description="Changes whenever the notebook's Studio configuration or its set of\nviews changes. A client sends it as `If-Match` to create a view\nagainst the views it has seen.\n"
        ),
    ]
    notebook: Annotated[
        str,
        Meta(
            description="The notebook's file, as a path on the gateway's machine."
        ),
    ]
    view_root: Annotated[
        str,
        Meta(
            description="Where view directories live, relative to the notebook's folder."
        ),
    ]


class WorkspaceChangedProblem(
    Struct,
    frozen=True,
    tag_field="type",
    tag="urn:marimo-studio:problem:workspace-generation-conflict",
):
    workspace: Annotated[
        Workspace, Meta(description="The workspace as it now is.")
    ]
    detail: str | UnsetType = UNSET
    instance: str | UnsetType = UNSET
    status: Literal[412] = 412
    title: str = "Workspace changed"


class WorkspaceMessage(Struct, frozen=True):
    workspace: Workspace
    request_id: (
        Annotated[
            str,
            Meta(
                description="The `Idempotency-Key` of the request that caused this event. Omitted when no request did, and on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET
    time: (
        Annotated[
            Timestamp,
            Meta(
                description="When the host published this event. Present on live events; omitted on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET


class WriteDocumentRequest(Struct, frozen=True, forbid_unknown_fields=True):
    content: Annotated[str, Meta(description="The document's new text.")]


class BuildSucceeded(Struct, frozen=True, tag_field="kind", tag="succeeded"):
    revision: Annotated[
        ViewRevision,
        Meta(
            description="The revision the build published, which the view now serves."
        ),
    ]


class ChoiceSetting(Struct, frozen=True, tag_field="kind", tag="choice"):
    choices: tuple[SettingChoice, ...]
    default: str
    help: str
    key: Annotated[
        str,
        Meta(
            description="The name `settings` uses for this setting in `view.create`."
        ),
    ]
    label: str


class CreateViewRequest(Struct, frozen=True, forbid_unknown_fields=True):
    name: ViewName
    starter: StarterId
    default: (
        Annotated[
            bool,
            Meta(
                description="Whether the new view becomes the default. A notebook's first view\nalways does.\n"
            ),
        ]
        | UnsetType
    ) = UNSET
    settings: (
        Annotated[
            dict[str, str | bool],
            Meta(
                description="Values for the starter's settings by `key`. A setting left out\nkeeps its default.\n"
            ),
        ]
        | UnsetType
    ) = UNSET
    title: (
        Annotated[
            str,
            Meta(
                description="The view's title. Omitted means a title derived from `name`."
            ),
        ]
        | UnsetType
    ) = UNSET


class Diagnostic(Struct, frozen=True):
    code: Annotated[
        str,
        Meta(
            description="What kind of problem this is, such as `view-project-error`."
        ),
    ]
    hint: Annotated[
        str,
        Meta(
            description="What the author can do about it. Empty when there is no advice."
        ),
    ]
    message: str
    severity: Literal["warning", "error"]
    source: (
        Annotated[
            SourceLocation,
            Meta(
                description="Where in the view's source the problem is, when the provider knows."
            ),
        ]
        | None
    )


class Document(Struct, frozen=True):
    access: DocumentAccess
    id: DocumentId
    label: (
        Annotated[
            str,
            Meta(
                description="A name to show for the document instead of its path."
            ),
        ]
        | None
    )
    language: Annotated[
        str,
        Meta(
            description="The language to edit the document as, such as `javascript`."
        ),
    ]
    path: DocumentPath
    revision: (
        Annotated[
            Etag,
            Meta(
                description="The etag of the document's content. A client sends it as\n`If-Match` to write the document. Null while the file does not exist.\n"
            ),
        ]
        | None
    )
    view: Annotated[
        ViewName, Meta(description="The view the document belongs to.")
    ]


class DocumentContent(Struct, frozen=True):
    access: DocumentAccess
    content: Annotated[str, Meta(description="The document's text.")]
    id: DocumentId
    label: (
        Annotated[
            str,
            Meta(
                description="A name to show for the document instead of its path."
            ),
        ]
        | None
    )
    language: Annotated[
        str,
        Meta(
            description="The language to edit the document as, such as `javascript`."
        ),
    ]
    path: DocumentPath
    revision: Annotated[Etag, Meta(description="The etag of `content`.")]
    view: Annotated[
        ViewName, Meta(description="The view the document belongs to.")
    ]


class DocumentList(Struct, frozen=True):
    diagnostics: Annotated[
        tuple[Diagnostic, ...],
        Meta(
            description="What the view's provider reported when it listed the documents."
        ),
    ]
    documents: tuple[Document, ...]


class DocumentMessage(Struct, frozen=True):
    document: Document
    request_id: (
        Annotated[
            str,
            Meta(
                description="The `Idempotency-Key` of the request that caused this event. Omitted when no request did, and on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET
    time: (
        Annotated[
            Timestamp,
            Meta(
                description="When the host published this event. Present on live events; omitted on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET


class NotebookSource(Struct, frozen=True):
    editor: Annotated[
        Literal["here", "open", "closed", "unavailable"],
        Meta(
            description="Where marimo's editor is for the notebook: `here`, around the shell itself, `open` in a tab, `closed` when `source.open` opens it, or `unavailable` when its host does not offer that."
        ),
    ]
    items: tuple[SourceItem, ...]
    limits: (
        Annotated[
            str,
            Meta(
                description="What pages cannot do with the notebook because of its host."
            ),
        ]
        | None
    )
    name: (
        Annotated[
            str,
            Meta(
                description="The notebook's name in the workspace. Null for its default notebook."
            ),
        ]
        | None
    )
    path: str | None
    reason: (
        Annotated[
            str,
            Meta(
                description="Why Studio does not read the notebook from the host the workspace names."
            ),
        ]
        | None
    )
    results: Annotated[
        Literal["none", "running", "live", "saved"],
        Meta(
            description="What the notebook has to show. `live` results come from its runtime, whose values pages can read. `saved` results come from an earlier runtime. `running` is a run of a notebook without live results, or one Studio started."
        ),
    ]
    running: RunningNotebook | None
    status: Literal["connected", "offline", "ambiguous", "unavailable"]
    views: tuple[str, ...]


class Provider(Struct, frozen=True):
    availability: Availability
    key: ProviderKey
    requirement: (
        Annotated[
            str,
            Meta(
                description="What the provider needs to build, such as `Quarto 1.9.38+`."
            ),
        ]
        | None
    )
    summary: str
    title: str


class ProviderList(Struct, frozen=True):
    providers: tuple[Provider, ...]


class RemovedMessage(Struct, frozen=True):
    id: Annotated[
        str,
        Meta(
            description="The `name` of the view, or the `id` of the document or build, that was removed."
        ),
    ]
    request_id: (
        Annotated[
            str,
            Meta(
                description="The `Idempotency-Key` of the request that caused this event. Omitted when no request did, and on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET
    time: (
        Annotated[
            Timestamp,
            Meta(
                description="When the host published this event. Present on live events; omitted on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET


class RenderFailed(Struct, frozen=True, tag_field="status", tag="failed"):
    diagnostics: Annotated[
        tuple[Diagnostic, ...],
        Meta(
            description="Why the render has no files for the current results.",
            min_length=1,
        ),
    ]


class RenderRegion(Struct, frozen=True):
    end: (
        Annotated[
            float | Literal["Infinity", "-Infinity", "NaN"],
            Meta(
                description="The second of a video the part stops showing at. Null for the end."
            ),
        ]
        | None
    )
    file: Annotated[
        str, Meta(description="The bundle file the part belongs to.")
    ]
    label: (
        Annotated[
            Label,
            Meta(
                description="A readable name for the part. Null names it by its first read."
            ),
        ]
        | None
    )
    page: (
        Annotated[
            Page,
            Meta(
                description="The PDF page, counted from 1. Null for an image or a video."
            ),
        ]
        | None
    )
    reads: Annotated[
        tuple[Read, ...],
        Meta(
            description="The results the part shows. Each is a target the render reads,\noptionally narrowed by `.field` and `[index]` steps, such as\n`rows[3].total`.\n",
            max_length=64,
            min_length=1,
        ),
    ]
    rect: Rect
    source: (
        Annotated[
            SourceLocation,
            Meta(description="Where the render's source places the part."),
        ]
        | None
    )
    start: (
        Annotated[
            float | Literal["Infinity", "-Infinity", "NaN"],
            Meta(
                description="The second of a video the part first shows at. Null for the start."
            ),
        ]
        | None
    )


RenderState: TypeAlias = Annotated[
    RenderRendering | RenderReady | RenderFailed,
    Meta(
        description="Where a render is, tagged on `status`. A `rendering` render waits\nfor the notebook's results or runs the provider. A `ready` render's\n`bundle` holds the files of the current results. A `failed` render\ncould not render them, and `bundle` keeps the last files it did.\n"
    ),
]


Setting: TypeAlias = Annotated[
    BooleanSetting | ChoiceSetting | TextSetting,
    Meta(
        description="A value an author sets before a starter writes a new view's files,\ntagged on `kind`: a switch, a choice among `choices`, or text.\n"
    ),
]


class SourceConflictProblem(
    Struct,
    frozen=True,
    tag_field="type",
    tag="urn:marimo-studio:problem:source-conflict",
):
    document: (
        Annotated[
            DocumentContent,
            Meta(
                description="The document as it now is. Null when the file no longer exists."
            ),
        ]
        | None
    )
    detail: str | UnsetType = UNSET
    instance: str | UnsetType = UNSET
    status: Literal[412] = 412
    title: str = "Source changed"


class SourceList(Struct, frozen=True):
    available: Annotated[
        tuple[RunningNotebook, ...],
        Meta(description="Running notebooks the workspace does not read."),
    ]
    snippets: Annotated[
        tuple[Snippets, ...],
        Meta(
            description="The snippets of each view whose provider can be loaded."
        ),
    ]
    sources: tuple[NotebookSource, ...]
    unanswered: Annotated[
        tuple[UnansweredHost, ...],
        Meta(
            description="The hosts the workspace names that did not list their notebooks, and why."
        ),
    ]


class Starter(Struct, frozen=True):
    availability: Availability
    documents: Annotated[
        tuple[DocumentPath, ...],
        Meta(description="The documents the starter writes."),
    ]
    format: str | None
    homepage: str | None
    icon: str | None
    id: StarterId
    preview: (
        Annotated[
            Etag,
            Meta(
                description="The etag of the starter's preview image, which `starter.preview`\nserves. Null when the starter has none.\n"
            ),
        ]
        | None
    )
    provider: ProviderKey
    requirement: str | None
    settings: tuple[Setting, ...]
    summary: str
    title: str


class StarterList(Struct, frozen=True):
    default_starter: Annotated[
        StarterId,
        Meta(
            description="The starter a client offers when the author has not chosen one."
        ),
    ]
    starters: Annotated[
        tuple[Starter, ...],
        Meta(
            description="Every installed starter, those that can create a view here first."
        ),
    ]


class UpdateViewRequest(Struct, frozen=True, forbid_unknown_fields=True):
    default: (
        Annotated[
            Literal[True],
            Meta(description="Makes the view the notebook's default view."),
        ]
        | UnsetType
    ) = UNSET
    name: (
        Annotated[
            ViewName,
            Meta(
                description="A new name. The view moves to a new directory and page."
            ),
        ]
        | UnsetType
    ) = UNSET


class View(Struct, frozen=True):
    default: Annotated[
        bool,
        Meta(description="Whether the view is the notebook's default view."),
    ]
    etag: Annotated[
        Etag,
        Meta(
            description="Changes whenever the view's `view.toml` or the workspace's\nconfiguration changes. A client sends it as `If-Match` to rename\nthe view, make it the default, or delete it.\n"
        ),
    ]
    name: ViewName
    provider: Annotated[
        ProviderKey, Meta(description="The provider that builds the view.")
    ]
    revision: (
        Annotated[
            ViewRevision,
            Meta(
                description="The build the view's page serves. Null until a build of the view\npublishes. A failed build leaves it unchanged, so the page keeps\nserving the last build that succeeded.\n"
            ),
        ]
        | None
    )
    url: Annotated[
        str,
        Meta(
            description="The view's page, as a path on the view's own origin, such as\n`/report/`. A client on the Studio origin opens it with `view.launch`.\n"
        ),
    ]


class ViewChangedProblem(
    Struct,
    frozen=True,
    tag_field="type",
    tag="urn:marimo-studio:problem:view-generation-conflict",
):
    view: (
        Annotated[
            View,
            Meta(
                description="The view as it now is. Null when it no longer exists."
            ),
        ]
        | None
    )
    detail: str | UnsetType = UNSET
    instance: str | UnsetType = UNSET
    status: Literal[412] = 412
    title: str = "View changed"


class ViewLaunch(Struct, frozen=True):
    url: Annotated[
        str,
        Meta(
            description="The launch page on the view's own origin, with a one-time key in\nits fragment, such as\n`http://127.0.0.1:53124/_studio/open?view=report#key=…`, or, when\nStudio serves on the origin of marimo's editor, the view's page below a\npath token, relative to the shell's document, such as\n`../../v/<token>/report/`.\n"
        ),
    ]
    view: ViewName


class ViewList(Struct, frozen=True):
    views: tuple[View, ...]


class ViewMessage(Struct, frozen=True):
    view: View
    request_id: (
        Annotated[
            str,
            Meta(
                description="The `Idempotency-Key` of the request that caused this event. Omitted when no request did, and on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET
    time: (
        Annotated[
            Timestamp,
            Meta(
                description="When the host published this event. Present on live events; omitted on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET


class ViewRemovedEvent(
    Struct, frozen=True, tag_field="event", tag="view.removed"
):
    data: RemovedMessage
    id: (
        Annotated[
            str,
            Meta(
                description="The resume cursor. Omitted on snapshot and reset events.",
                min_length=1,
            ),
        ]
        | UnsetType
    ) = UNSET


class WorkspaceEvent(Struct, frozen=True, tag_field="event", tag="workspace"):
    data: WorkspaceMessage
    id: (
        Annotated[
            str,
            Meta(
                description="The resume cursor. Omitted on snapshot and reset events.",
                min_length=1,
            ),
        ]
        | UnsetType
    ) = UNSET


WorkspaceProblem: TypeAlias = Annotated[
    InvalidRequestProblem
    | UnauthorizedProblem
    | ForbiddenProblem
    | NotFoundProblem
    | MethodNotAllowedProblem
    | ConflictProblem
    | InternalProblem
    | SourceConflictProblem
    | ViewChangedProblem
    | WorkspaceChangedProblem,
    Meta(
        description="An error, as an RFC 9457 problem served as `application/problem+json`.\n`type` says which. A client ignores members it does not recognize.\n"
    ),
]


BuildOutcome: TypeAlias = Annotated[
    BuildSucceeded | BuildFailed,
    Meta(
        description="How a build ended, tagged on `kind`. `succeeded` published a\nrevision. `failed` published nothing, and its diagnostics say why.\n"
    ),
]


class BuildRemovedEvent(
    Struct, frozen=True, tag_field="event", tag="build.removed"
):
    data: RemovedMessage
    id: (
        Annotated[
            str,
            Meta(
                description="The resume cursor. Omitted on snapshot and reset events.",
                min_length=1,
            ),
        ]
        | UnsetType
    ) = UNSET


class DocumentEvent(Struct, frozen=True, tag_field="event", tag="document"):
    data: DocumentMessage
    id: (
        Annotated[
            str,
            Meta(
                description="The resume cursor. Omitted on snapshot and reset events.",
                min_length=1,
            ),
        ]
        | UnsetType
    ) = UNSET


class DocumentRemovedEvent(
    Struct, frozen=True, tag_field="event", tag="document.removed"
):
    data: RemovedMessage
    id: (
        Annotated[
            str,
            Meta(
                description="The resume cursor. Omitted on snapshot and reset events.",
                min_length=1,
            ),
        ]
        | UnsetType
    ) = UNSET


class RenderBundle(Struct, frozen=True):
    absent: Annotated[
        tuple[AbsentItem, ...],
        Meta(
            description="The targets the render read without a current result, which it\nrendered with the source's default.\n"
        ),
    ]
    files: Annotated[
        tuple[RenderFile, ...], Meta(max_length=1024, min_length=1)
    ]
    id: BundleId
    main: Annotated[
        str, Meta(description="The file a reader opens and downloads.")
    ]
    preview: (
        Annotated[
            str,
            Meta(
                description="A companion a page shows in the main file's place, such as a\nvideo's poster image. Null without one.\n"
            ),
        ]
        | None
    )
    reads: Annotated[
        tuple[RenderRead, ...],
        Meta(
            description="Every target the render read, in the order the source declares them."
        ),
    ]
    regions: Annotated[
        tuple[RenderRegion, ...],
        Meta(
            description="The parts of the files that notebook results produced.",
            max_length=4096,
        ),
    ]
    warnings: Annotated[
        tuple[Diagnostic, ...],
        Meta(
            description="What the render reported about these results without failing."
        ),
    ]


class ViewEvent(Struct, frozen=True, tag_field="event", tag="view"):
    data: ViewMessage
    id: (
        Annotated[
            str,
            Meta(
                description="The resume cursor. Omitted on snapshot and reset events.",
                min_length=1,
            ),
        ]
        | UnsetType
    ) = UNSET


class BuildCompleted(Struct, frozen=True, tag_field="status", tag="completed"):
    completed_at: Annotated[
        Timestamp, Meta(description="When the build ended.")
    ]
    diagnostics: Annotated[
        tuple[Diagnostic, ...],
        Meta(
            description="What the provider and Studio reported, warnings included."
        ),
    ]
    outcome: BuildOutcome


BuildState: TypeAlias = Annotated[
    BuildRunning | BuildCompleted,
    Meta(
        description="Where a build is, tagged on `status`. A build is `running` until\nthe view's page matches its source, which can take more than one\nrun of the provider when the source changes while it builds. It is\n`completed` once that settles, and that state is final.\n"
    ),
]


class Render(Struct, frozen=True):
    bundle: (
        Annotated[
            RenderBundle,
            Meta(
                description="The files of the last render that succeeded. Null until one has."
            ),
        ]
        | None
    )
    source: RenderSource
    state: RenderState


class RenderMessage(Struct, frozen=True):
    render: Render
    request_id: (
        Annotated[
            str,
            Meta(
                description="The `Idempotency-Key` of the request that caused this event. Omitted when no request did, and on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET
    time: (
        Annotated[
            Timestamp,
            Meta(
                description="When the host published this event. Present on live events; omitted on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET


class Build(Struct, frozen=True):
    id: BuildId
    started_at: Annotated[
        Timestamp, Meta(description="When the build started.")
    ]
    state: BuildState
    view: Annotated[ViewName, Meta(description="The view being built.")]


class BuildList(Struct, frozen=True):
    builds: Annotated[
        tuple[Build, ...],
        Meta(description="The latest build of each view that has one."),
    ]


class BuildMessage(Struct, frozen=True):
    build: Build
    request_id: (
        Annotated[
            str,
            Meta(
                description="The `Idempotency-Key` of the request that caused this event. Omitted when no request did, and on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET
    time: (
        Annotated[
            Timestamp,
            Meta(
                description="When the host published this event. Present on live events; omitted on snapshots."
            ),
        ]
        | UnsetType
    ) = UNSET


class RenderEvent(Struct, frozen=True, tag_field="event", tag="render"):
    data: RenderMessage
    id: (
        Annotated[
            str,
            Meta(
                description="The resume cursor. Omitted on snapshot and reset events.",
                min_length=1,
            ),
        ]
        | UnsetType
    ) = UNSET


ViewStreamEvent: TypeAlias = Annotated[
    ViewEvent | ViewRemovedEvent | RenderEvent | ResetEvent | ReadyEvent,
    Meta(
        description="Any event a view page's stream carries: the view's own record,\nits removal, the record of each of its renders, `reset`, and\n`ready`.\n"
    ),
]


class BuildEvent(Struct, frozen=True, tag_field="event", tag="build"):
    data: BuildMessage
    id: (
        Annotated[
            str,
            Meta(
                description="The resume cursor. Omitted on snapshot and reset events.",
                min_length=1,
            ),
        ]
        | UnsetType
    ) = UNSET


WorkspaceStreamEvent: TypeAlias = Annotated[
    WorkspaceEvent
    | ViewEvent
    | DocumentEvent
    | BuildEvent
    | ViewRemovedEvent
    | DocumentRemovedEvent
    | BuildRemovedEvent
    | ResetEvent
    | ReadyEvent,
    Meta(
        description="Any event the workspace stream carries. Snapshot records and\n`reset` omit the cursor, and `ready` and live events carry it.\nClients ignore event names they do not recognize.\n"
    ),
]
