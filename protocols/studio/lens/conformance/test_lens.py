"""The Lens dock contract, checked against the printed OpenAPI document."""

import json
from pathlib import Path
from typing import Any

import pytest
from generate import openapi
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
SPEC = openapi(experimental=True)
READ = SPEC["paths"]["/notebooks/{notebook_id}/studio/lens"]


def validate(name: str, value: Any) -> None:
    Draft202012Validator(
        {"$ref": f"#/components/schemas/{name}", "components": SPEC["components"]},
        format_checker=FormatChecker(),
    ).validate(value)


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


@pytest.mark.parametrize("path", sorted(FIXTURES.rglob("*.json")), ids=lambda p: p.name)
def test_examples(path: Path) -> None:
    schema = "Problem" if path.parent.name == "problems" else "LensDock"
    validate(schema, json.loads(path.read_text()))


def test_read_is_an_authorized_get_without_a_key() -> None:
    read = READ["get"]
    assert set(READ) == {"get"}
    assert read["operationId"] == "studio.lens.read"
    assert read["security"] == [{"hostToken": []}]
    assert "requestBody" not in read
    assert [(item["in"], item["name"]) for item in read["parameters"]] == [
        ("path", "notebook_id")
    ]
    assert read["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/LensDock"
    }
    assert problems(read) == {
        "400": {"InvalidRequestProblem"},
        "401": {"UnauthorizedProblem"},
        "403": {"ForbiddenProblem"},
        "404": {"NotFoundProblem"},
        "500": {"InternalProblem"},
        "501": {"UnsupportedOperationProblem"},
    }


def test_the_dock_names_its_runtime_and_carries_runtime_media() -> None:
    dock = json.loads((FIXTURES / "dock.json").read_text())
    with pytest.raises(ValidationError):
        validate("LensDock", {"media": dock["media"], "installed": True})
    with pytest.raises(ValidationError):
        validate(
            "LensDock", {"runtime_id": "", "media": dock["media"], "installed": True}
        )
    with pytest.raises(ValidationError):
        validate(
            "LensDock",
            {"runtime_id": "rt-1", "media": {"data": "<p></p>"}, "installed": True},
        )


def test_the_dock_says_whether_the_runtime_can_import_marimo_lens() -> None:
    validate("LensDock", {"runtime_id": "rt-1", "media": None, "installed": False})
    with pytest.raises(ValidationError):
        validate("LensDock", {"runtime_id": "rt-1", "media": None})
    with pytest.raises(ValidationError):
        validate("LensDock", {"runtime_id": "rt-1", "installed": True})
    with pytest.raises(ValidationError):
        validate("LensDock", {"runtime_id": "rt-1", "media": None, "installed": "no"})
