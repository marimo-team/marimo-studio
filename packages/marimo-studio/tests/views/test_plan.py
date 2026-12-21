"""A view's `states.yaml` is a marimo-export recording plan."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from marimo_studio._views.plan import PlanError, load_plan


def test_a_view_without_states_yaml_has_no_plan(tmp_path: Path) -> None:
    assert load_plan(tmp_path) is None


def test_a_plan_declares_named_states_and_a_matrix(tmp_path: Path) -> None:
    (tmp_path / "states.yaml").write_text(
        "default_state: default\n"
        "states:\n  default: {}\n"
        "matrix:\n  size: [1, 2]\n  color: [[red], [blue]]\n"
        "limits:\n  member_bytes: 1024\n",
        encoding="utf-8",
    )

    plan = load_plan(tmp_path)

    assert plan is not None and plan.states is not None
    assert len(plan.states.states) == 5
    row = dict(plan.states.states["matrix-000003"])
    assert json.dumps(row, sort_keys=True) == '{"color": ["blue"], "size": 2}'
    assert plan.limits.member_bytes == 1024


@pytest.mark.parametrize(
    "text",
    [
        "reads:\n  total: { variable: summary }\n",
        "outputs: [c1]\n",
        "schema: marimo-studio.states.v1\nmatrix:\n  size: [1]\n",
        "matrix:\n  size: [1, 2]\n",
    ],
)
def test_a_plan_studio_cannot_follow_fails_the_build(tmp_path: Path, text: str) -> None:
    (tmp_path / "states.yaml").write_text(text, encoding="utf-8")

    with pytest.raises(PlanError) as raised:
        load_plan(tmp_path)

    assert raised.value.diagnostic.code == "prepared-states-invalid"
    assert str(tmp_path) not in raised.value.diagnostic.message


@pytest.mark.parametrize(
    "rules",
    ["[]", "[rules.py]", "[missing.py]", "[../outside.py]"],
    ids=["empty", "present", "missing", "outside"],
)
def test_a_plan_that_names_rules_points_to_the_view_s_rules(
    tmp_path: Path, rules: str
) -> None:
    (tmp_path / "rules.py").write_text(
        "def register(rules):\n    pass\n", encoding="utf-8"
    )
    (tmp_path / "states.yaml").write_text(
        f"default_state: base\nstates:\n  base: {{}}\nrules: {rules}\n",
        encoding="utf-8",
    )

    with pytest.raises(PlanError) as raised:
        load_plan(tmp_path)

    diagnostic = raised.value.diagnostic
    assert diagnostic.code == "prepared-states-invalid"
    assert diagnostic.message == (
        "a view's plan names no rules: list them in view.toml as "
        'rules = ["rules.py"], which the page\'s reads and its recording share'
    )
    assert diagnostic.source is not None and diagnostic.source.line == 4


def test_a_site_records_the_states_of_each_source_independently(tmp_path: Path) -> None:
    (tmp_path / "states.lab.yaml").write_text(
        "default_state: fair\nstates:\n  fair: {probability: 50}\n"
        "  biased: {probability: 75}\n"
    )
    plan = load_plan(tmp_path, source="lab")
    assert plan is not None and plan.states is not None
    assert plan.states.states["biased"]["probability"] == 75
    assert load_plan(tmp_path, source="theory") is None


@pytest.mark.parametrize("source", [None, "lab"], ids=["view", "site source"])
def test_a_plan_that_names_include_code_points_to_the_code_capability(
    tmp_path: Path, source: str | None
) -> None:
    name = "states.yaml" if source is None else f"states.{source}.yaml"
    (tmp_path / name).write_text("include_code: true\n", encoding="utf-8")

    with pytest.raises(PlanError) as raised:
        load_plan(tmp_path, source=source)

    assert raised.value.location.path.name == name
    assert '"code"' in raised.value.diagnostic.message
    assert "view.toml" in raised.value.diagnostic.message
