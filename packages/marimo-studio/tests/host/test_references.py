"""References to notebook results: the exact split, and what binds in a view."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from marimo_studio._host.references import Reference, SourceError, bind
from marimo_studio.view_providers._targets import (
    validate_projection_target,
    validate_reference,
)

CASES = json.loads(
    Path(__file__)
    .parents[4]
    .joinpath("protocols/studio/values/conformance/cases/references.json")
    .read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", CASES["parse"], ids=lambda case: case["reference"])
def test_a_reference_splits_at_its_source(case: dict[str, Any]) -> None:
    reference = Reference.parse(case["reference"])

    assert reference == Reference(case["source"], case["target"])
    assert str(reference) == case["reference"]


@pytest.mark.parametrize("case", CASES["bind"], ids=lambda case: case["name"])
def test_a_reference_binds_to_a_notebook_of_the_view(case: dict[str, Any]) -> None:
    if "code" not in case:
        assert bind(case["reference"], case["sources"]) == Reference(
            case["source"], case["target"]
        )
        return
    with pytest.raises(SourceError) as raised:
        bind(case["reference"], case["sources"])
    assert (raised.value.code, str(raised.value), raised.value.hint) == (
        case["code"],
        case["message"],
        case["hint"],
    )


SOURCES = st.from_regex(r"[a-z][a-z0-9-]*", fullmatch=True)
NAMES = st.from_regex(r"[A-Za-z_][A-Za-z0-9_-]{0,20}", fullmatch=True)
STEPS = st.one_of(
    st.from_regex(r"\.[A-Za-z][A-Za-z0-9_]{0,8}", fullmatch=True),
    st.integers(0, 99).map(lambda index: f"[{index}]"),
    st.text(st.characters(codec="utf-8"), max_size=12).map(
        lambda key: f"[{json.dumps(key)}]"
    ),
    st.sampled_from(['["lab:total"]', '[":"]', '["a:b:c"]']),
)
SELECTORS = st.builds(
    lambda root, steps: root + "".join(steps),
    st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,20}", fullmatch=True),
    st.lists(STEPS, max_size=4),
)
CELLS = st.one_of(
    st.from_regex(r"[A-Za-z][A-Za-z0-9_-]{0,20}", fullmatch=True),
    st.text(st.characters(categories=("L", "Nl", "Mn", "Nd", "Pc")), min_size=1).filter(
        lambda name: name.isidentifier() and name != "_"
    ),
)
SUFFIXES = st.sampled_from(["", "@display", "@image/svg+xml,image/png"])


@given(
    kind_target=st.one_of(
        st.tuples(st.just("cell"), CELLS),
        st.tuples(st.just("value"), st.one_of(NAMES, SELECTORS)),
    ),
    source=SOURCES,
    suffix=SUFFIXES,
)
def test_every_legal_name_splits_exactly(
    kind_target: tuple[str, str], source: str, suffix: str
) -> None:
    kind, target = kind_target
    assert validate_projection_target(kind, target) == target
    name = f"{target}{suffix}"

    assert Reference.parse(name) == Reference(None, name)
    assert Reference.parse(f"{source}:{name}") == Reference(source, name)
    assert validate_reference(kind, f"{source}:{target}") == f"{source}:{target}"
