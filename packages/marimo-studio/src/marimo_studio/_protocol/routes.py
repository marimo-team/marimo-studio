# Copyright 2026 Marimo. All rights reserved.
# Generated from packages/protocol by marimo's protocols/host/generate.py.
# Do not edit. Regenerate with `pnpm protocol:generate`.
"""Every route of the Studio API, with the operation that names it.

`operation` is the route's OpenAPI `operationId`, or None for a route
that no operation names.
"""

from __future__ import annotations

from typing import Literal

from msgspec import Struct


class Route(Struct, frozen=True):
    operation: str | None
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str


ROUTES: tuple[Route, ...] = (
    Route("events", "GET", "/events"),
    Route("notebook.create", "POST", "/notebooks"),
    Route("notebook.delete", "DELETE", "/notebooks/{notebook_id}"),
    Route("notebook.update", "PATCH", "/notebooks/{notebook_id}"),
    Route("notebook.edit", "POST", "/notebooks/{notebook_id}/edits"),
    Route("notebook.events", "GET", "/notebooks/{notebook_id}/events"),
    Route("notebook.open", "POST", "/notebooks/{notebook_id}/open"),
    Route("runtime.stop", "DELETE", "/notebooks/{notebook_id}/runtime"),
    Route("runtime.start", "PUT", "/notebooks/{notebook_id}/runtime"),
    Route(
        "runtime.execute", "POST", "/notebooks/{notebook_id}/runtime/execute"
    ),
    Route(
        "input.reply",
        "POST",
        "/notebooks/{notebook_id}/runtime/inputs/{input_id}/reply",
    ),
    Route(
        "runtime.interrupt",
        "POST",
        "/notebooks/{notebook_id}/runtime/interrupt",
    ),
    Route(
        "runtime.restart", "POST", "/notebooks/{notebook_id}/runtime/restart"
    ),
    Route("runtime.run", "POST", "/notebooks/{notebook_id}/runtime/runs"),
    Route(
        "runtime.cancel",
        "DELETE",
        "/notebooks/{notebook_id}/runtime/runs/{run_id}",
    ),
    Route(
        "studio.widget.read",
        "GET",
        "/notebooks/{notebook_id}/runtime/studio/widgets",
    ),
    Route(
        "studio.widget.send",
        "POST",
        "/notebooks/{notebook_id}/runtime/studio/widgets/send",
    ),
    Route("notebook.save", "POST", "/notebooks/{notebook_id}/save"),
    Route("studio.lens.read", "GET", "/notebooks/{notebook_id}/studio/lens"),
    Route(None, "GET", "/notebooks/{notebook_id}/studio/media/{media_id}"),
    Route(
        "studio.value.read",
        "GET",
        "/notebooks/{notebook_id}/studio/values/{name}",
    ),
)
