"""The value read contract, checked against the printed OpenAPI document."""

import json
from pathlib import Path
from typing import Any

import pytest
from generate import openapi
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
SPEC = openapi(experimental=True)
ROUTE = SPEC["paths"]["/notebooks/{notebook_id}/studio/values/{name}"]
MEDIA_ROUTE = SPEC["paths"]["/notebooks/{notebook_id}/studio/media/{media_id}"]
MODELS = {
    "value-media.json": "ValueAnswer",
    "value-handle.json": "ValueAnswer",
    "value-image.json": "ValueAnswer",
    "not-acceptable.json": "NotAcceptableProblem",
    "no-representation.json": "NotAcceptableProblem",
    "nondeterministic.json": "NondeterministicProblem",
    "too-large.json": "TooLargeProblem",
    "read-failed.json": "ReadFailedProblem",
}


def validate(name: str, value: Any) -> None:
    Draft202012Validator(
        {"$ref": f"#/components/schemas/{name}", "components": SPEC["components"]},
        format_checker=FormatChecker(),
    ).validate(value)


def test_schemas_are_valid() -> None:
    for schema in SPEC["components"]["schemas"].values():
        Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize("path", sorted(FIXTURES.rglob("*.json")), ids=lambda p: p.name)
def test_examples(path: Path) -> None:
    schema = MODELS.get(path.name, "Problem")
    validate(schema, json.loads(path.read_text()))


@pytest.mark.parametrize(
    "case",
    json.loads((ROOT / "conformance/cases/value-answers.json").read_text()),
    ids=lambda case: f"{case['schema']}: {case['name']}",
)
def test_value_answers(case: dict[str, Any]) -> None:
    if case["valid"]:
        validate(case["schema"], case["body"])
    else:
        with pytest.raises(ValidationError):
            validate(case["schema"], case["body"])


def test_a_read_is_an_authorized_get_by_name_without_a_key() -> None:
    assert set(ROUTE) == {"get"}
    read = ROUTE["get"]
    assert read["operationId"] == "studio.value.read"
    assert read["security"] == [{"hostToken": []}]
    assert "requestBody" not in read
    parameters = {
        (item["in"], item["name"]): item["required"] for item in read["parameters"]
    }
    assert parameters == {
        ("path", "notebook_id"): True,
        ("path", "name"): True,
        ("query", "accept"): False,
        ("query", "execution_id"): False,
        ("query", "update"): False,
    }


def test_a_read_answers_a_value_or_one_of_its_problems() -> None:
    responses = ROUTE["get"]["responses"]
    assert responses["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ValueAnswer"
    }
    problems = {
        status: sorted(
            schema["$ref"].rsplit("/", 1)[1]
            for schema in _members(
                response["content"]["application/problem+json"]["schema"]
            )
        )
        for status, response in responses.items()
        if status != "200"
    }
    assert problems == {
        "400": ["InvalidRequestProblem"],
        "401": ["UnauthorizedProblem"],
        "403": ["ForbiddenProblem"],
        "404": ["NotFoundProblem"],
        "406": ["NotAcceptableProblem"],
        "409": ["ConflictProblem", "NoRuntimeProblem", "NondeterministicProblem"],
        "413": ["TooLargeProblem"],
        "500": ["InternalProblem", "ReadFailedProblem"],
        "501": ["UnsupportedOperationProblem"],
    }


def _members(schema: dict[str, Any]) -> list[dict[str, Any]]:
    return schema.get("anyOf", [schema])


def test_the_media_route_answers_raw_bytes_of_any_media_type() -> None:
    assert set(MEDIA_ROUTE) == {"get"}
    body = MEDIA_ROUTE["get"]["responses"]["200"]["content"]
    assert set(body) == {"*/*"}
    assert body["*/*"]["schema"] == {"type": "string", "format": "binary"}


def test_the_media_route_is_authorized_without_an_operation_of_its_own() -> None:
    fetch = MEDIA_ROUTE["get"]
    assert "operationId" not in fetch
    assert fetch["security"] == [{"hostToken": []}]
    assert "requestBody" not in fetch
    assert [(item["in"], item["name"]) for item in fetch["parameters"]] == [
        ("path", "notebook_id"),
        ("path", "media_id"),
    ]


def test_media_ids_are_opaque_and_non_empty() -> None:
    validate("MediaId", "m-7f3a")
    validate("MediaId", "custom:v1:opaque")
    with pytest.raises(ValidationError):
        validate("MediaId", "")
