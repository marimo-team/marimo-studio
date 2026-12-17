"""The widget contract and its messages on stable streams."""

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from contract import Frame, Watch, frames
from generate import openapi
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
SPEC = openapi(experimental=True)
SEND = SPEC["paths"]["/notebooks/{notebook_id}/runtime/studio/widgets/send"]
READ = SPEC["paths"]["/notebooks/{notebook_id}/runtime/studio/widgets"]
MESSAGE = "studio.widget-message"
MODELS = {
    "set-values-request.json": "WidgetRequest",
    "model-update-request.json": "WidgetRequest",
    "model-custom-request.json": "WidgetRequest",
    "invoke-request.json": "WidgetRequest",
    "send-response.json": "Runtime",
    "state.json": "WidgetState",
    "widget-message.json": "WidgetMessage",
}


def validate(name: str, value: Any) -> None:
    Draft202012Validator(
        {"$ref": f"#/components/schemas/{name}", "components": SPEC["components"]},
        format_checker=FormatChecker(),
    ).validate(value)


async def lines(text: str) -> AsyncIterator[str]:
    for line in text.splitlines():
        yield line


def read_frames(text: str) -> list[Frame]:
    async def collect() -> list[Frame]:
        return [frame async for frame in frames(lines(text))]

    return asyncio.run(collect())


def problems(operation: dict[str, Any]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for status, response in operation["responses"].items():
        schema = (
            response.get("content", {})
            .get("application/problem+json", {})
            .get("schema")
        )
        if schema is not None:
            refs = schema.get("anyOf", [schema])
            found[status] = {ref["$ref"].rsplit("/", 1)[1] for ref in refs}
    return found


def test_schemas_are_valid() -> None:
    for schema in SPEC["components"]["schemas"].values():
        Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize("path", sorted(FIXTURES.rglob("*.json")), ids=lambda p: p.name)
def test_examples(path: Path) -> None:
    schema = "Problem" if path.parent.name == "problems" else MODELS[path.name]
    validate(schema, json.loads(path.read_text()))


@pytest.mark.parametrize(
    "case",
    json.loads((ROOT / "conformance/cases/widget-requests.json").read_text()),
    ids=lambda case: f"{case['schema']}: {case['name']}",
)
def test_widget_requests(case: dict[str, Any]) -> None:
    if case["valid"]:
        validate(case["schema"], case["body"])
    else:
        with pytest.raises(ValidationError):
            validate(case["schema"], case["body"])


def test_send_is_an_idempotent_mutation_answered_with_the_runtime() -> None:
    send = SEND["post"]
    assert send["operationId"] == "studio.widget.send"
    assert send["security"] == [{"hostToken": []}]
    assert {
        (item["in"], item["name"], item["required"]) for item in send["parameters"]
    } == {
        ("path", "notebook_id", True),
        ("header", "idempotency-key", True),
        ("query", "runtime_id", False),
    }
    assert send["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/WidgetRequest"
    }
    assert send["responses"]["202"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/Runtime"
    }
    assert problems(send) == {
        "400": {"InvalidRequestProblem"},
        "401": {"UnauthorizedProblem"},
        "403": {"ForbiddenProblem"},
        "404": {"NotFoundProblem"},
        "409": {"ConflictProblem", "NoRuntimeProblem"},
        "500": {"InternalProblem"},
        "501": {"UnsupportedOperationProblem"},
    }


def test_read_is_an_authorized_get_without_a_key() -> None:
    read = READ["get"]
    assert set(READ) == {"get"}
    assert read["operationId"] == "studio.widget.read"
    assert read["security"] == [{"hostToken": []}]
    assert "requestBody" not in read
    assert [(item["in"], item["name"]) for item in read["parameters"]] == [
        ("path", "notebook_id")
    ]
    assert read["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/WidgetState"
    }
    assert problems(read) == {
        "400": {"InvalidRequestProblem"},
        "401": {"UnauthorizedProblem"},
        "403": {"ForbiddenProblem"},
        "404": {"NotFoundProblem"},
        "409": {"NoRuntimeProblem"},
        "500": {"InternalProblem"},
        "501": {"UnsupportedOperationProblem"},
    }


def test_widget_messages_are_live_custom_events_among_stable_ones() -> None:
    found = read_frames((FIXTURES / "notebook-events.sse").read_text())
    assert [frame.event for frame in found] == [
        "notebook",
        "runtime",
        "ready",
        "custom",
        "run",
        "run",
        "custom",
        "run",
    ]
    messages = []
    for frame in found:
        data = frame.message()
        validate(
            "Event",
            {
                "event": frame.event,
                "data": data,
                **({"id": frame.id} if frame.id else {}),
            },
        )
        if frame.event == "custom" and data["custom"]["type"] == MESSAGE:
            assert frame.id is not None
            validate("WidgetMessage", data["custom"]["data"])
            messages.append(data)
    assert [message["request_id"] for message in messages] == ["6f1c2b"]


def test_stable_consumers_pass_widget_messages_through() -> None:
    stream = (FIXTURES / "notebook-events.sse").read_text()

    async def follow() -> list[Frame]:
        watch = Watch(frames(lines(stream)), timeout=1)
        return await watch.until(lambda frame: frame.id == "918")

    followed = asyncio.run(follow())
    assert [frame.id for frame in followed if frame.event == "custom"] == ["914", "917"]
