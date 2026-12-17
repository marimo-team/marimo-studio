# Copyright 2026 Marimo. All rights reserved.
# Generated from packages/protocol by marimo's protocols/host/generate.py.
# Do not edit. Regenerate with `pnpm protocol:generate`.
# ruff: noqa: TC003 - msgspec resolves annotations at runtime
# ruff: noqa: RUF036 - the generator orders unions; the wire shape is the same

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Literal, NewType, TypeAlias

from msgspec import Meta, Struct


class BrowserNotebook(Struct, frozen=True):
    filename: Annotated[
        str,
        Meta(
            description="The notebook's file name, which marimo reports as the notebook's name.",
            min_length=1,
        ),
    ]
    source: Annotated[
        str,
        Meta(
            description="The notebook's source. Its PEP 723 `dependencies` name the\npackages the worker installs before it runs the cells.\n"
        ),
    ]


class BrowserSource(Struct, frozen=True):
    filename: Annotated[
        str,
        Meta(
            description="The file the source came from, relative to the view, as problems name it."
        ),
    ]
    language: Annotated[
        str,
        Meta(description="The language the source runs in, such as `python`."),
    ]
    source: Annotated[str, Meta(description="The source text.")]


class BrowserTransform(Struct, frozen=True):
    call: (
        Annotated[
            str,
            Meta(
                description="The function of the source the read applies to the value, or null\nfor a source that is one expression evaluating to a callable.\n"
            ),
        ]
        | None
    )
    filename: Annotated[
        str,
        Meta(
            description="The file the source came from, relative to the view, as problems name it."
        ),
    ]
    language: Annotated[
        str,
        Meta(description="The language the source runs in, such as `python`."),
    ]
    source: Annotated[str, Meta(description="The source text.")]


class BrowserValue(Struct, frozen=True):
    accept: Annotated[
        tuple[str, ...],
        Meta(
            description="The media types the value reads in, in order of preference. Empty\nasks for the runtime's own rendering.\n"
        ),
    ]
    fixed_accept: Annotated[
        bool,
        Meta(
            description="Whether `accept` limits the types a request may ask for. A request\nfor none of them answers `not-acceptable`.\n"
        ),
    ]
    pointer: Annotated[
        str,
        Meta(
            description="An RFC 6901 JSON Pointer into the variable. Empty selects the whole value."
        ),
    ]
    transform: (
        Annotated[
            BrowserTransform,
            Meta(
                description="The transform applied after the pointer, or null."
            ),
        ]
        | None
    )
    variable: Annotated[str, Meta(description="The variable the value reads.")]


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


class BrowserGrant(Struct, frozen=True):
    any_value: Annotated[
        bool,
        Meta(
            description="Whether the page may also read any selector it names, for hosts\nwhose selectors are chosen at run time.\n"
        ),
    ]
    operations: Annotated[
        tuple[str, ...],
        Meta(
            description="The operations the view's capabilities grant. A record's\n`operations` list keeps those the in-browser host serves.\n"
        ),
    ]
    rules: Annotated[
        tuple[BrowserSource, ...],
        Meta(
            description="The modules of rules every read applies ahead of the default rules,\nin order. Each defines `register(rules)`.\n"
        ),
    ]
    values: Annotated[
        dict[str, BrowserValue],
        Meta(
            description="The values the page may read, by name: those `view.toml` declares\nand those the page's hosts show.\n"
        ),
    ]


class BrowserConfiguration(Struct, frozen=True):
    grant: BrowserGrant
    notebook: BrowserNotebook
    pyodide: Annotated[
        str,
        Meta(
            description="The URL of the Pyodide distribution the worker loads, ending in\n`/`. It holds `pyodide.mjs` and the packages of its lockfile.\n"
        ),
    ]
    revision: Annotated[
        ViewRevision,
        Meta(
            description="The build of the view whose page runs the notebook."
        ),
    ]
    version: Annotated[
        Literal[1],
        Meta(
            description="The configuration format. A reader refuses a version it does not know."
        ),
    ]
    view: ViewName
    wheel: Annotated[
        str,
        Meta(
            description="The URL of the marimo wheel the worker installs, relative to this file."
        ),
    ]
