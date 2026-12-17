"""A published artifact records what its page may do with the notebook."""

from __future__ import annotations

from pathlib import Path

from marimo_export import ReadSpec, Transform

from marimo_studio._artifacts.repository import read_artifact_revision
from marimo_studio._host.values import Declared
from marimo_studio._workspace.project_manifest import (
    encode_view_manifest,
    load_view_project,
)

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
