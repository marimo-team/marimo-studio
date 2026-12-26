# Copyright 2026 Marimo. All rights reserved.
# Generated from packages/protocol.
# Do not edit. Regenerate with `pnpm protocol:generate`.
"""Every route of the workspace API, with the operation that names it.

Paths are below `/api` on the Studio origin.
"""

from __future__ import annotations

from marimo_studio._protocol.routes import Route

WORKSPACE_ROUTES: tuple[Route, ...] = (
    Route("build.list", "GET", "/builds"),
    Route("workspace.events", "GET", "/events"),
    Route("provider.list", "GET", "/providers"),
    Route("source.list", "GET", "/sources"),
    Route("source.add", "POST", "/sources"),
    Route("source.open", "POST", "/sources/open"),
    Route("starter.list", "GET", "/starters"),
    Route("starter.preview", "GET", "/starters/{starter_id}/preview"),
    Route("view.list", "GET", "/views"),
    Route("view.create", "POST", "/views"),
    Route("view.delete", "DELETE", "/views/{view_name}"),
    Route("view.read", "GET", "/views/{view_name}"),
    Route("view.update", "PATCH", "/views/{view_name}"),
    Route("document.list", "GET", "/views/{view_name}/documents"),
    Route("document.read", "GET", "/views/{view_name}/documents/{path}"),
    Route("document.write", "PUT", "/views/{view_name}/documents/{path}"),
    Route("view.launch", "POST", "/views/{view_name}/launches"),
    Route("workspace.read", "GET", "/workspace"),
)
