"""A published artifact records what its page may do with the notebook."""

from __future__ import annotations

from pathlib import Path

import pytest
from marimo_export import ReadSpec, Transform

from marimo_studio._artifacts.repository import (
    read_artifact_revision,
    read_published_artifact,
)
from marimo_studio._delivery.published import grant_for
from marimo_studio._host import operations
from marimo_studio._host.values import Declared
from marimo_studio._views.project_inspection import inspect_view_project_sync
from marimo_studio._workspace.project_manifest import (
    ViewSource,
    encode_view_manifest,
    load_view_project,
)
from marimo_studio.errors import ViewProjectError

from ..artifact_test_support import project, publish_artifact

VALUE_HOST = ("application/vnd.apache.arrow.stream", "application/json")
PAGE = (
    '<!doctype html><html><head></head><body><main id="app-shell">'
    '<span mo-value="summary"></span>'
    '<span mo-value="metrics.total"></span>'
    '<span mo-value="summary"></span>'
    "</main></body></html>"
)


def test_a_publication_carries_the_view_capabilities_and_page_values(
    tmp_path: Path,
) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest("marimo-studio/vanilla", ("run", "values")),
        encoding="utf-8",
    )
    (view.root / "index.html").write_text(PAGE, encoding="utf-8")
    view = load_view_project(view.root, locations=view.locations)

    artifact = publish_artifact(view, "development")
    stored = read_artifact_revision(view, artifact.artifact_revision)

    assert stored is not None
    assert stored.manifest.capabilities == ("run", "values")
    values = stored.manifest.values
    assert dict(values.declared) == {
        "metrics.total": Declared(ReadSpec("metrics", "/total", accept=VALUE_HOST)),
        "summary": Declared(ReadSpec("summary", accept=VALUE_HOST)),
    }
    assert not values.any_selector


def test_a_publication_carries_the_values_and_rules_its_view_toml_declares(
    tmp_path: Path,
) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values",))
        + 'rules = ["rules.py"]\n\n[values.order-counts]\nvariable = "orders"\n'
        'transform = "transforms.py:count"\n',
        encoding="utf-8",
    )
    (view.root / "transforms.py").write_text(
        "def count(rows):\n    return len(rows)\n", encoding="utf-8"
    )
    (view.root / "rules.py").write_text(
        "def register(rules):\n    pass\n", encoding="utf-8"
    )
    (view.root / "index.html").write_text(
        '<!doctype html><html><head></head><body><main id="app-shell">'
        '<span mo-value="order-counts"></span></main></body></html>',
        encoding="utf-8",
    )
    view = load_view_project(view.root, locations=view.locations)

    artifact = publish_artifact(view, "development")
    stored = read_artifact_revision(view, artifact.artifact_revision)

    assert stored is not None
    transform = Transform("def count(rows):\n    return len(rows)\n", "count")
    assert stored.manifest.values.declared["order-counts"] == Declared(
        ReadSpec("orders", "", transform, VALUE_HOST)
    )
    assert [rules.source for rules in stored.manifest.values.rules] == [
        "def register(rules):\n    pass\n"
    ]


def test_editing_a_transform_publishes_another_revision(tmp_path: Path) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values",))
        + '[values.first]\nvariable = "orders"\ntransform = "transforms.py:first"\n',
        encoding="utf-8",
    )
    transforms = view.root / "transforms.py"
    transforms.write_text("def first(rows):\n    return rows[0]\n", encoding="utf-8")
    view = load_view_project(view.root, locations=view.locations)
    before = publish_artifact(view, "development")

    transforms.write_text("def first(rows):\n    return rows[:1]\n", encoding="utf-8")
    after = publish_artifact(view, "development")

    assert after.artifact_revision != before.artifact_revision
    assert after.declared.declared["first"].read.transform == Transform(
        "def first(rows):\n    return rows[:1]\n", "first"
    )


def test_a_runtime_selector_lets_the_page_read_any_value(tmp_path: Path) -> None:
    view = project(tmp_path)
    (view.root / "index.html").write_text(
        '<!doctype html><html><head></head><body><main id="app-shell">'
        '<span mo-value="summary" data-marimo-allow="*"></span>'
        "</main></body></html>",
        encoding="utf-8",
    )

    artifact = publish_artifact(view, "development")

    assert artifact.values.any_selector
    assert dict(artifact.values.declared) == {}


def test_changing_capabilities_publishes_another_revision(tmp_path: Path) -> None:
    view = project(tmp_path)
    before = publish_artifact(view, "development")
    view.manifest.write_text(
        encode_view_manifest("marimo-studio/vanilla", ("edit",)),
        encoding="utf-8",
    )
    view = load_view_project(view.root, locations=view.locations)

    after = publish_artifact(view, "development")

    assert (before.capabilities, after.capabilities) == ((), ("edit",))
    assert after.artifact_revision != before.artifact_revision


def test_reloaded_grants_use_each_notebooks_declarations_and_hosts(
    tmp_path: Path,
) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest(
            view.provider,
            (),
            sources={
                "theory": ViewSource(("values",), {"score": {"variable": "expected"}}),
                "lab": ViewSource(
                    ("values", "controls"), {"score": {"variable": "observed"}}
                ),
            },
        ),
        encoding="utf-8",
    )
    view = load_view_project(view.root, locations=view.locations)
    (view.root / "index.html").write_text(
        '<!doctype html><html><head></head><body><main id="app-shell">'
        '<span mo-value="score" mo-source="theory"></span>'
        '<span mo-value="score" mo-source="lab"></span>'
        '<span mo-value="sample.total" mo-source="lab"></span>'
        '<marimo-cell name="summary" source="lab"></marimo-cell>'
        '<marimo-cell name="summary" source="theory"></marimo-cell>'
        '<marimo-output value="chart" source="lab" accept="image/png"></marimo-output>'
        '<marimo-output value="chart" source="theory" '
        'accept="image/svg+xml"></marimo-output>'
        "</main></body></html>",
        encoding="utf-8",
    )
    artifact = publish_artifact(view, "development")
    view.manifest.write_text(
        encode_view_manifest(view.provider, ("edit",)), encoding="utf-8"
    )
    reloaded = read_published_artifact(view, "development")

    assert reloaded is not None
    assert reloaded.artifact_revision == artifact.artifact_revision
    theory = grant_for(reloaded, "theory")
    lab = grant_for(reloaded, "lab")
    assert theory.values.variables == {
        "score": "expected",
        "chart@image/svg+xml": "chart",
    }
    assert lab.values.variables == {
        "score": "observed",
        "sample.total": "sample",
        "chart@image/png": "chart",
    }
    assert theory.values.resolve("sample.total") is None
    assert reloaded.values.resolve("score") is None
    assert lab.allows(operations.WIDGET_SEND)
    assert not theory.allows(operations.WIDGET_SEND)
    assert not lab.allows(operations.NOTEBOOK_EDIT)
    cells = {site.notebook: site.id for site in reloaded.sites if site.kind == "cell"}
    assert cells.keys() == {"lab", "theory"}
    assert cells["lab"] != cells["theory"]


def test_named_source_files_are_snapshotted_and_change_the_published_grant(
    tmp_path: Path,
) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest(
            view.provider,
            (),
            sources={
                "lab": ViewSource(
                    ("values",),
                    {
                        "summary": {
                            "variable": "orders",
                            "transform": "transforms.py:first",
                        }
                    },
                    ("rules.py",),
                ),
            },
        ),
        encoding="utf-8",
    )
    view = load_view_project(view.root, locations=view.locations)
    transform = view.root / "transforms.py"
    transform.write_text("def first(rows):\n    return rows[0]\n", encoding="utf-8")
    rules = view.root / "rules.py"
    rules.write_text("def register(rules):\n    pass\n", encoding="utf-8")
    before = publish_artifact(view, "development")

    transform.write_text("def first(rows):\n    return rows[:1]\n", encoding="utf-8")
    after = publish_artifact(view, "development")

    assert after.project_revision != before.project_revision
    assert after.artifact_revision != before.artifact_revision
    (site,) = after.sites
    assert site.notebook == "lab"
    grant = grant_for(after, "lab")
    assert grant.values.declared["summary"].read.transform == Transform(
        "def first(rows):\n    return rows[:1]\n", "first"
    )
    assert [rule.source for rule in grant.values.rules] == [
        "def register(rules):\n    pass\n"
    ]


@pytest.mark.parametrize(
    ("attribute", "message"),
    [
        ("", "Choose the notebook for this result."),
        (
            ' mo-source="missing"',
            "The view.toml of this page grants no notebook source 'missing'.",
        ),
        (' mo-source="Bad_Source"', "Invalid notebook source 'Bad_Source'."),
        (' source="lab"', "mo-value takes mo-source"),
    ],
)
def test_an_unresolvable_notebook_source_blocks_publication(
    tmp_path: Path, attribute: str, message: str
) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest(
            view.provider, (), sources={"theory": ViewSource(()), "lab": ViewSource(())}
        ),
        encoding="utf-8",
    )
    view = load_view_project(view.root, locations=view.locations)
    (view.root / "index.html").write_text(
        '<!doctype html><html><head></head><body><main id="app-shell">'
        f'<span mo-value="score"{attribute}></span></main></body></html>',
        encoding="utf-8",
    )

    (problem,) = inspect_view_project_sync(view).diagnostics
    assert problem.code == "projection-source-invalid"
    assert message in problem.message
    assert problem.source is not None and problem.source.path.name == "index.html"
    with pytest.raises(ViewProjectError):
        publish_artifact(view, "development")
