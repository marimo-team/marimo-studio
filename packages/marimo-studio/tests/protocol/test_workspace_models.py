"""Decode the workspace API's wire examples into Studio's generated models."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import msgspec
import pytest

from marimo_studio._protocol import workspace
from marimo_studio._protocol.routes import Route
from marimo_studio._protocol.workspace_routes import WORKSPACE_ROUTES

REPOSITORY = Path(__file__).resolve().parents[4]
EXAMPLES = REPOSITORY / "protocols" / "workspace"

MODELS: dict[str, Any] = {
    "workspace.json": workspace.Workspace,
    "view.json": workspace.View,
    "view-list.json": workspace.ViewList,
    "view-launch.json": workspace.ViewLaunch,
    "build-running.json": workspace.Build,
    "build-succeeded.json": workspace.Build,
    "build-failed.json": workspace.Build,
    "build-list.json": workspace.BuildList,
    "document.json": workspace.Document,
    "document-content.json": workspace.DocumentContent,
    "document-list.json": workspace.DocumentList,
    "render-ready.json": workspace.Render,
    "render-rendering.json": workspace.Render,
    "render-failed.json": workspace.Render,
    "provider-list.json": workspace.ProviderList,
    "starter-list.json": workspace.StarterList,
    "create-view-request.json": workspace.CreateViewRequest,
    "update-view-request.json": workspace.UpdateViewRequest,
    "write-document-request.json": workspace.WriteDocumentRequest,
}
REQUESTS: dict[str, Any] = {
    "CreateViewRequest": workspace.CreateViewRequest,
    "UpdateViewRequest": workspace.UpdateViewRequest,
    "WriteDocumentRequest": workspace.WriteDocumentRequest,
}


def test_every_example_names_its_model() -> None:
    assert sorted(path.name for path in (EXAMPLES / "fixtures").glob("*.json")) == (
        sorted(MODELS)
    )


@pytest.mark.parametrize("name", sorted(MODELS))
def test_examples_round_trip(name: str) -> None:
    source = (EXAMPLES / "fixtures" / name).read_bytes()

    value = msgspec.json.decode(source, type=MODELS[name])

    assert msgspec.json.decode(msgspec.json.encode(value)) == json.loads(source)


@pytest.mark.parametrize(
    "path", sorted((EXAMPLES / "fixtures" / "problems").glob("*.json")), ids=str
)
def test_problem_examples_decode(path: Path) -> None:
    problem = msgspec.json.decode(path.read_bytes(), type=workspace.WorkspaceProblem)

    assert problem.status == json.loads(path.read_bytes())["status"]


def test_the_example_stream_decodes_frame_by_frame() -> None:
    blocks = (EXAMPLES / "fixtures" / "workspace-events.sse").read_text().split("\n\n")
    events = []
    for block in filter(None, (block.strip() for block in blocks)):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        frame = {"event": fields["event"], "data": json.loads(fields["data"])}
        if "id" in fields:
            frame["id"] = fields["id"]
        events.append(
            msgspec.json.decode(json.dumps(frame), type=workspace.WorkspaceStreamEvent)
        )

    assert [type(event) for event in events[:6]] == [
        workspace.WorkspaceEvent,
        workspace.ViewEvent,
        workspace.DocumentEvent,
        workspace.DocumentEvent,
        workspace.BuildEvent,
        workspace.ReadyEvent,
    ]


@pytest.mark.parametrize(
    "case",
    json.loads((EXAMPLES / "cases" / "requests.json").read_text()),
    ids=lambda case: case["name"],
)
def test_request_bodies_are_closed(case: dict[str, Any]) -> None:
    body = json.dumps(case["body"]).encode()
    model = REQUESTS[case["schema"]]

    if case["valid"]:
        msgspec.json.decode(body, type=model)
    else:
        with pytest.raises(msgspec.ValidationError):
            msgspec.json.decode(body, type=model)


def test_the_route_table_names_every_workspace_operation() -> None:
    assert set(WORKSPACE_ROUTES) == {
        Route("workspace.read", "GET", "/workspace"),
        Route("workspace.events", "GET", "/events"),
        Route("source.list", "GET", "/sources"),
        Route("source.add", "POST", "/sources"),
        Route("source.open", "POST", "/sources/open"),
        Route("provider.list", "GET", "/providers"),
        Route("starter.list", "GET", "/starters"),
        Route("starter.preview", "GET", "/starters/{starter_id}/preview"),
        Route("view.list", "GET", "/views"),
        Route("view.create", "POST", "/views"),
        Route("view.read", "GET", "/views/{view_name}"),
        Route("view.update", "PATCH", "/views/{view_name}"),
        Route("view.delete", "DELETE", "/views/{view_name}"),
        Route("view.launch", "POST", "/views/{view_name}/launches"),
        Route("build.list", "GET", "/builds"),
        Route("document.list", "GET", "/views/{view_name}/documents"),
        Route("document.read", "GET", "/views/{view_name}/documents/{path}"),
        Route("document.write", "PUT", "/views/{view_name}/documents/{path}"),
    }
