"""Decode the host protocol's wire examples into Studio's generated models."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import msgspec
import pytest

from marimo_studio._protocol import protocol
from marimo_studio._protocol.routes import ROUTES, Route

REPOSITORY = Path(__file__).resolve().parents[4]
STUDIO = REPOSITORY / "protocols" / "studio"
MARIMO = REPOSITORY / ".cache" / "marimo" / "protocols" / "host" / "fixtures"

EXAMPLES: dict[str, Any] = {
    "values/fixtures/value-media.json": protocol.ValueAnswer,
    "values/fixtures/value-handle.json": protocol.ValueAnswer,
    "values/fixtures/value-image.json": protocol.ValueAnswer,
    "values/fixtures/problems/not-acceptable.json": protocol.NotAcceptableProblem,
    "widgets/fixtures/set-values-request.json": protocol.WidgetRequest,
    "widgets/fixtures/model-update-request.json": protocol.WidgetRequest,
    "widgets/fixtures/model-custom-request.json": protocol.WidgetRequest,
    "widgets/fixtures/invoke-request.json": protocol.WidgetRequest,
    "widgets/fixtures/send-response.json": protocol.Runtime,
    "widgets/fixtures/state.json": protocol.WidgetState,
    "widgets/fixtures/widget-message.json": protocol.WidgetMessage,
}


@pytest.mark.parametrize("name", sorted(EXAMPLES))
def test_studio_examples_decode(name: str) -> None:
    value = msgspec.json.decode((STUDIO / name).read_bytes(), type=EXAMPLES[name])

    assert msgspec.json.decode(msgspec.json.encode(value)) == msgspec.json.decode(
        (STUDIO / name).read_bytes()
    )


VALUE_PROBLEMS: dict[str, type] = {
    "not-acceptable.json": protocol.NotAcceptableProblem,
    "no-representation.json": protocol.NotAcceptableProblem,
    "nondeterministic.json": protocol.NondeterministicProblem,
    "too-large.json": protocol.TooLargeProblem,
    "read-failed.json": protocol.ReadFailedProblem,
}


@pytest.mark.parametrize(
    "path", sorted(STUDIO.glob("*/fixtures/problems/*.json")), ids=str
)
def test_studio_problem_examples_decode(path: Path) -> None:
    problem = VALUE_PROBLEMS.get(path.name, protocol.Problem)
    msgspec.json.decode(path.read_bytes(), type=problem)


def test_a_model_message_decodes_to_its_tagged_members() -> None:
    request = msgspec.json.decode(
        (STUDIO / "widgets/fixtures/model-update-request.json").read_bytes(),
        type=protocol.WidgetRequest,
    )

    assert isinstance(request, protocol.SendModelMessage)
    assert isinstance(request.message, protocol.ModelUpdate)
    assert request.message.state == {"count": 3}


@pytest.mark.parametrize(
    "body",
    [
        b'{"kind": "set_values", "values": {}, "future": true}',
        b'{"kind": "model", "model_id": "w1", "buffers": [],'
        b' "message": {"kind": "update", "state": {}, "buffer_paths": [],'
        b' "future": true}}',
        b'{"kind": "invoke", "call": "c1", "namespace": "n", "name": "f",'
        b' "args": null}',
    ],
)
def test_a_widget_request_rejects_an_unknown_member(body: bytes) -> None:
    with pytest.raises(msgspec.ValidationError, match="unknown field"):
        msgspec.json.decode(body, type=protocol.WidgetRequest)


def test_a_value_ignores_members_from_later_versions() -> None:
    value = msgspec.json.decode(
        b'{"variable_id": "v1", "revision": {"execution_id": "e1", "update": 0},'
        b' "accepted": "image/png",'
        b' "value": {"kind": "handle", "media_id": "m1", "mimetype": "image/png",'
        b' "size": 3, "expires_at": null}, "future": true}',
        type=protocol.ValueAnswer,
    )

    assert value.value == protocol.ValueHandle(
        media_id=protocol.MediaId("m1"), mimetype="image/png", size=3
    )


def test_the_route_table_names_every_operation_and_path() -> None:
    assert set(ROUTES) == {
        Route("events", "GET", "/events"),
        Route("notebook.create", "POST", "/notebooks"),
        Route("notebook.delete", "DELETE", "/notebooks/{notebook_id}"),
        Route("notebook.update", "PATCH", "/notebooks/{notebook_id}"),
        Route("notebook.edit", "POST", "/notebooks/{notebook_id}/edits"),
        Route("notebook.events", "GET", "/notebooks/{notebook_id}/events"),
        Route("notebook.open", "POST", "/notebooks/{notebook_id}/open"),
        Route("notebook.save", "POST", "/notebooks/{notebook_id}/save"),
        Route("runtime.start", "PUT", "/notebooks/{notebook_id}/runtime"),
        Route("runtime.stop", "DELETE", "/notebooks/{notebook_id}/runtime"),
        Route("runtime.execute", "POST", "/notebooks/{notebook_id}/runtime/execute"),
        Route(
            "input.reply",
            "POST",
            "/notebooks/{notebook_id}/runtime/inputs/{input_id}/reply",
        ),
        Route(
            "runtime.interrupt", "POST", "/notebooks/{notebook_id}/runtime/interrupt"
        ),
        Route("runtime.restart", "POST", "/notebooks/{notebook_id}/runtime/restart"),
        Route("runtime.run", "POST", "/notebooks/{notebook_id}/runtime/runs"),
        Route(
            "runtime.cancel", "DELETE", "/notebooks/{notebook_id}/runtime/runs/{run_id}"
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
        Route("studio.lens.read", "GET", "/notebooks/{notebook_id}/studio/lens"),
        Route(None, "GET", "/notebooks/{notebook_id}/studio/media/{media_id}"),
        Route(
            "studio.value.read", "GET", "/notebooks/{notebook_id}/studio/values/{name}"
        ),
    }


@pytest.mark.marimo_checkout
@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("interrupt-runtime-response.json", protocol.Runtime),
        ("edit.json", protocol.EditRequest),
        ("execution-restored.json", protocol.Execution),
    ],
)
def test_marimo_examples_decode(name: str, model: Any) -> None:
    msgspec.json.decode((MARIMO / name).read_bytes(), type=model)
