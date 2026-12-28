"""A view's `states.yaml` is a marimo-export recording plan."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from marimo_studio._views.build import publish_view
from marimo_studio._views.plan import PlanError, load_plan
from marimo_studio._workspace.config import load_studio
from marimo_studio.errors import ViewProjectError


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


def test_each_notebook_has_a_plan_of_its_own(tmp_path: Path) -> None:
    (tmp_path / "states.lab.yaml").write_text(
        "default_state: fair\nstates:\n  fair: {probability: 50}\n"
        "  biased: {probability: 75}\n"
    )
    plan = load_plan(tmp_path, source="lab")
    assert plan is not None and plan.states is not None
    assert plan.states.states["biased"]["probability"] == 75
    assert load_plan(tmp_path, source="theory") is None


@pytest.mark.parametrize(
    ("manifest", "stray", "plans"),
    [
        (
            'capabilities = []\n[sources.rates]\ncapabilities = ["values"]\n',
            "states.rate.yaml",
            "states.rates.yaml or states.yaml",
        ),
        ("[sources.rates]\ncapabilities = []\n", "states.yaml", "states.rates.yaml"),
        ("capabilities = []\n", "states.rates.yaml", "states.yaml"),
    ],
    ids=["misnamed", "no-default", "one-notebook"],
)
def test_a_plan_for_no_notebook_of_the_view_is_refused(
    tmp_path: Path, manifest: str, stray: str, plans: str
) -> None:
    config = tmp_path / "studio.toml"
    default = 'notebook = "lab.py"\n' if manifest.startswith("cap") else ""
    config.write_text(f'default = "page"\n{default}[sources.rates]\n')
    (tmp_path / "lab.py").write_text("import marimo\n\napp = marimo.App()\n")
    page = tmp_path / "views" / "page"
    page.mkdir(parents=True)
    (page / "view.toml").write_text(
        f'schema = 2\nprovider = "marimo-studio/vanilla"\n{manifest}'
    )
    (page / "index.html").write_text(
        "<html><head><title>Page</title></head><body>"
        '<main id="app-shell"></main></body></html>'
    )
    (page / stray).write_text("default_state: a\nstates: {a: {}}\n")

    with (
        pytest.raises(ViewProjectError, match=re.escape(stray)) as refused,
        publish_view(load_studio(config).view("page"), "production"),
    ):
        pytest.fail("Published a view whose plan would be passed over")
    assert plans in refused.value.public_hint

    (page / stray).unlink()
    with publish_view(load_studio(config).view("page"), "production"):
        pass


@pytest.mark.parametrize("source", [None, "lab"], ids=["default", "named"])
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
