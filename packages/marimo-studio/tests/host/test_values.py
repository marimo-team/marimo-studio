"""What a client reads by name, and what a view's `view.toml` declares.

A client reads a value its grant declares, a selector of a variable the
grant reads whole, or any selector when its page picks selectors at
runtime. Every other name is forbidden.
"""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from marimo_export import ReadSpec, Rules, Transform

from marimo_studio._host.values import (
    DATA_ACCEPT,
    DeclarationError,
    Declared,
    Values,
    host_name,
    host_target,
    load_declarations,
    selector_read,
    shared_types,
)
from marimo_studio.view_providers import SourceLocation
from marimo_studio.view_providers._artifact_sites import ArtifactSite, read_accept
from marimo_studio.view_providers._validation import PAGE_MEDIA_TYPES

ORDERS = ReadSpec(
    "orders", "", Transform("lambda rows: len(rows)"), ("application/json",)
)


def test_a_declared_name_reads_its_declaration() -> None:
    values = Values({"order-counts": Declared(ORDERS, fixed_accept=True)})

    assert values.resolve("order-counts") == Declared(ORDERS, fixed_accept=True)


@pytest.mark.parametrize("name", ["orders", "orders.rows", "order_counts", "x-y"])
def test_an_undeclared_name_or_a_raw_variable_is_not_readable(name: str) -> None:
    values = Values({"order-counts": Declared(ORDERS)})

    assert values.resolve(name) is None


def test_a_page_that_picks_selectors_reads_any_selector_and_no_other_name() -> None:
    values = Values(any_selector=True)

    assert values.resolve('report.rows[0]["total"]') == Declared(
        ReadSpec("report", "/rows/0/total", accept=DATA_ACCEPT)
    )
    assert values.resolve("report@display") == Declared(
        ReadSpec("report", accept=("*/*",))
    )
    assert values.resolve("order-counts") is None


def test_a_declaration_wins_over_the_selector_of_the_same_text() -> None:
    declared = Declared(ReadSpec("orders", "", Transform("lambda rows: rows[:1]")))
    values = Values({"orders": declared}, any_selector=True)

    assert values.resolve("orders") == declared


def test_a_read_variable_allows_every_selector_of_that_variable_alone() -> None:
    values = Values().reading(("threshold",))

    assert values.resolve("threshold@text/html") == Declared(
        ReadSpec("threshold", accept=("text/html",))
    )
    assert values.resolve("threshold.value") == Declared(
        ReadSpec("threshold", "/value", accept=DATA_ACCEPT)
    )
    assert values.resolve("region") is None


def test_a_control_an_export_sets_reads_its_variable_beside_a_value_of_its_name() -> (
    None
):
    declared = Declared(ReadSpec("picked", transform=Transform("lambda value: value")))
    values = Values({"size": declared}).reading(("size",))

    assert values.resolve("size@text/html") == Declared(
        ReadSpec("size", accept=("text/html",))
    )
    assert values.resolve("size") == declared


NAMES = st.sampled_from(
    [
        "orders",
        "order-counts",
        "report.total",
        "report",
        "report@display",
        "report.total@image/png",
        "a-b",
        "x[0]",
        '_z["a@display"]',
        "9",
        "9@display",
    ]
)


@given(
    declared=st.sets(NAMES),
    roots=st.sets(st.sampled_from(["orders", "report", "x"])),
    any_selector=st.booleans(),
    name=NAMES,
)
def test_a_name_reads_exactly_when_the_grant_declares_or_allows_it(
    declared: set[str], roots: set[str], any_selector: bool, name: str
) -> None:
    values = Values(
        {item: Declared(ReadSpec("orders")) for item in declared},
        any_selector=any_selector,
        roots=frozenset(roots),
    )
    target, _accept = host_target(name)
    try:
        root: str | None = selector_read(target).variable
    except ValueError:
        root = None
    allowed = (
        name in declared
        or target in declared
        or (root is not None and (any_selector or root in roots))
    )

    assert (values.resolve(name) is not None) == allowed


HOST_CASES = json.loads(
    (
        Path(__file__).resolve().parents[4]
        / "protocols/studio/values/conformance/cases/host-names.json"
    ).read_text(encoding="utf-8")
)
HOST_NAMES = HOST_CASES["cases"]


@pytest.mark.parametrize("case", HOST_NAMES, ids=lambda case: case["name"])
def test_each_host_reads_its_target_under_a_name_of_its_types(
    case: dict[str, Any],
) -> None:
    accept = tuple(case["accept"])

    assert host_name(case["target"], accept) == case["name"]
    assert host_target(case["name"]) == (case["target"], accept)


@pytest.mark.parametrize("case", HOST_CASES["hosts"], ids=lambda case: case["host"])
def test_each_page_host_reads_in_the_shared_accept_list(case: dict[str, Any]) -> None:
    kind = "value" if case["host"] == "mo-value" else "output"
    site = ArtifactSite(
        "site-1", kind, SourceLocation(PurePosixPath("index.html"), 1, 1), ("summary",)
    )

    assert read_accept(site) == tuple(case["accept"])


INTERSECTIONS = json.loads(
    (
        Path(__file__).resolve().parents[4]
        / "protocols/studio/values/conformance/cases/accept-intersections.json"
    ).read_text(encoding="utf-8")
)["cases"]


@pytest.mark.parametrize("case", INTERSECTIONS, ids=lambda case: case["name"])
def test_a_host_reads_a_declared_value_in_the_types_both_allow(
    case: dict[str, Any],
) -> None:
    declared = Declared(
        ReadSpec("orders", accept=tuple(case["declared"])), case["fixed"]
    )

    assert shared_types(declared, tuple(case["host"])) == tuple(case["shared"])


def test_an_output_host_lists_the_shared_image_types() -> None:
    (output,) = (case for case in HOST_CASES["hosts"] if "image_types" in case)

    assert tuple(output["image_types"]) == PAGE_MEDIA_TYPES


def test_a_data_host_and_a_display_host_of_one_selector_read_two_values() -> None:
    values = Values(
        {
            "summary": Declared(ReadSpec("summary", accept=DATA_ACCEPT)),
            "summary@display": Declared(ReadSpec("summary", accept=("*/*",))),
        }
    )

    data, display = values.resolve("summary"), values.resolve("summary@display")

    assert data is not None and data.read.accept == DATA_ACCEPT
    assert display is not None and display.read.accept == ("*/*",)
    assert values.resolve("other@display") is None


def test_a_host_of_a_declared_value_reads_it_in_the_host_s_types() -> None:
    counts = ReadSpec("orders", transform=Transform("lambda rows: len(rows)"))
    values = Values(
        {
            "order-counts": Declared(counts),
            "total": Declared(ReadSpec("t", accept=("application/json",)), True),
        }
    )

    assert values.resolve("order-counts@display") == Declared(
        ReadSpec("orders", transform=counts.transform, accept=("*/*",))
    )
    assert values.resolve("total@display") == Declared(
        ReadSpec("t", accept=("application/json",)), True
    )


# Declarations


def write(root: Path, name: str, text: str) -> None:
    (root / name).write_text(text, encoding="utf-8")


def test_a_view_declares_values_with_transforms_and_rules_from_its_directory(
    tmp_path: Path,
) -> None:
    write(tmp_path, "transforms.py", "def count(rows):\n    return len(rows)\n")
    write(tmp_path, "rules.py", "def register(rules):\n    pass\n")

    values = load_declarations(
        tmp_path,
        {
            "rules": ["rules.py"],
            "values": {
                "order-counts": {
                    "variable": "orders",
                    "pointer": "/rows",
                    "transform": "transforms.py:count",
                    "accept": ["application/json"],
                },
                "first": {"variable": "orders", "transform": "lambda rows: rows[0]"},
            },
        },
    )

    counts = values.declared["order-counts"]
    assert counts == Declared(
        ReadSpec(
            "orders",
            "/rows",
            Transform.from_file(tmp_path / "transforms.py", "count"),
            ("application/json",),
        ),
        fixed_accept=True,
    )
    assert values.declared["first"] == Declared(
        ReadSpec("orders", "", Transform("lambda rows: rows[0]"))
    )
    assert values.rules == (Rules.from_file(tmp_path / "rules.py"),)


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ({"values": {"t": {"variable": "x", "query": 1}}}, "values.t sets 'query'"),
        ({"values": {"t": {}}}, "values.t.variable must name a notebook variable"),
        ({"values": {"t": {"variable": "x.y"}}}, "values.t.variable"),
        ({"values": {"9t": {"variable": "x"}}}, "values.9t: a value name"),
        ({"values": {"t": {"variable": "x", "pointer": "rows"}}}, "values.t:"),
        ({"values": {"t": {"variable": "x", "accept": []}}}, "at least one"),
        ({"values": {"t": {"variable": "x", "accept": ["png"]}}}, "values.t:"),
        (
            {"values": {"t": {"variable": "x", "transform": "missing.py:f"}}},
            "names missing.py, which the view does not hold",
        ),
        (
            {"values": {"t": {"variable": "x", "transform": "transforms.py:g"}}},
            "names g, which transforms.py does not define",
        ),
        (
            {"values": {"t": {"variable": "x", "transform": "lambda x:"}}},
            "neither",
        ),
        (
            {"values": {"t": {"variable": "x", "transform": "../t.py:f"}}},
            "must be a .py file in the view's directory",
        ),
        ({"rules": ["transforms.py"]}, "defines no register(rules)"),
        ({"rules": ["missing.py"]}, "missing.py, which the view does not hold"),
        ({"rules": "rules.py"}, "rules must be a list"),
    ],
)
def test_a_declaration_a_read_cannot_use_names_its_entry(
    tmp_path: Path, document: dict[str, object], message: str
) -> None:
    write(tmp_path, "transforms.py", "def f(rows):\n    return rows\n")

    with pytest.raises(DeclarationError, match=re.escape(message)):
        load_declarations(tmp_path, document)
