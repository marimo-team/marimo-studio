"""A published artifact records what its page may do with the notebook."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from marimo_export import ReadSpec, Transform

from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._artifacts.repository import (
    read_artifact_revision,
    read_published_artifact,
)
from marimo_studio._delivery.published import grant_for
from marimo_studio._host import operations
from marimo_studio._host.values import Declared
from marimo_studio._views.project_inspection import inspect_view_project_sync
from marimo_studio._workspace.project_manifest import (
    CatalogProject,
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
    assert stored.manifest.sources[None].capabilities == ("run", "values")
    values = artifact.source_values(None)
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
    values = stored.manifest.sources[None].values
    assert values.declared["order-counts"] == Declared(
        ReadSpec("orders", "", transform)
    )
    assert [rules.source for rules in values.rules] == [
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
    assert after.sources[None].values.declared["first"].read.transform == Transform(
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

    values = artifact.source_values(None)
    assert values.any_selector
    assert dict(values.declared) == {}


def test_a_page_shows_the_cells_of_its_hosts_and_of_view_toml(tmp_path: Path) -> None:
    view = project(tmp_path)
    (view.root / "index.html").write_text(
        '<!doctype html><html><head></head><body><main id="app-shell">'
        '<marimo-cell name="chart"></marimo-cell></main></body></html>',
        encoding="utf-8",
    )
    before = publish_artifact(view, "development")
    view.manifest.write_text(
        f'{view.manifest.read_text(encoding="utf-8")}cells = ["summary"]\n',
        encoding="utf-8",
    )
    view = load_view_project(view.root, locations=view.locations)

    publish_artifact(view, "development")
    after = read_published_artifact(view, "development")

    assert after is not None
    assert after.artifact_revision != before.artifact_revision
    assert grant_for(before).shown == {"chart"}
    assert grant_for(after).shown == {"chart", "summary"}


def test_the_cells_of_a_notebook_show_in_that_notebook_alone(tmp_path: Path) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest(
            view.provider, (), sources={"lab": ViewSource((), cells=("samples",))}
        ),
        encoding="utf-8",
    )
    view = over_named_sources(view)
    (view.root / "index.html").write_text(
        '<!doctype html><html><head></head><body><main id="app-shell">'
        '<marimo-cell name="summary"></marimo-cell>'
        '<marimo-cell name="lab:bias"></marimo-cell>'
        "</main></body></html>",
        encoding="utf-8",
    )

    publish_artifact(view, "development")
    artifact = read_published_artifact(view, "development")

    assert artifact is not None
    assert grant_for(artifact).shown == {"summary"}
    assert grant_for(artifact, "lab").shown == {"bias", "samples"}


def test_changing_capabilities_publishes_another_revision(tmp_path: Path) -> None:
    view = project(tmp_path)
    before = publish_artifact(view, "development")
    view.manifest.write_text(
        encode_view_manifest("marimo-studio/vanilla", ("edit",)),
        encoding="utf-8",
    )
    view = load_view_project(view.root, locations=view.locations)

    after = publish_artifact(view, "development")

    assert tuple(item.sources[None].capabilities for item in (before, after)) == (
        (),
        ("edit",),
    )
    assert after.artifact_revision != before.artifact_revision


def over_named_sources(view: CatalogProject) -> CatalogProject:
    """The view in a workspace that also names the notebooks `lab` and `theory`."""
    named = replace(
        view.locations,
        notebooks={**view.locations.notebooks, "lab": None, "theory": None},
    )
    return load_view_project(view.root, locations=named)


def test_reloaded_grants_use_each_notebooks_declarations_and_hosts(
    tmp_path: Path,
) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest(
            view.provider,
            None,
            sources={
                "theory": ViewSource(("values",), {"score": {"variable": "expected"}}),
                "lab": ViewSource(
                    ("values", "controls"), {"score": {"variable": "observed"}}
                ),
            },
        ),
        encoding="utf-8",
    )
    view = over_named_sources(view)
    (view.root / "index.html").write_text(
        '<!doctype html><html><head></head><body><main id="app-shell">'
        '<span mo-value="theory:score"></span>'
        '<span mo-value="lab:score"></span>'
        '<span mo-value="lab:sample.total"></span>'
        '<marimo-cell name="lab:summary"></marimo-cell>'
        '<marimo-cell name="theory:summary"></marimo-cell>'
        '<marimo-output value="lab:chart" accept="image/png"></marimo-output>'
        '<marimo-output value="theory:chart" accept="image/svg+xml"></marimo-output>'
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
    assert None not in reloaded.sources
    assert lab.allows(operations.WIDGET_SEND)
    assert not theory.allows(operations.WIDGET_SEND)
    assert not lab.allows(operations.NOTEBOOK_EDIT)
    assert [site.targets for site in reloaded.source_sites("lab")] == [
        ("score",),
        ("sample.total",),
        ("summary",),
        ("chart",),
    ]


def test_named_source_files_are_snapshotted_and_change_the_published_grant(
    tmp_path: Path,
) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest(
            view.provider,
            None,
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
    view = over_named_sources(view)
    transform = view.root / "transforms.py"
    transform.write_text("def first(rows):\n    return rows[0]\n", encoding="utf-8")
    rules = view.root / "rules.py"
    rules.write_text("def register(rules):\n    pass\n", encoding="utf-8")
    before = publish_artifact(view, "development")

    transform.write_text("def first(rows):\n    return rows[:1]\n", encoding="utf-8")
    after = publish_artifact(view, "development")

    assert after.project_revision != before.project_revision
    assert after.artifact_revision != before.artifact_revision
    grant = grant_for(after, "lab")
    assert grant.values.declared["summary"].read.transform == Transform(
        "def first(rows):\n    return rows[:1]\n", "first"
    )
    assert [rule.source for rule in grant.values.rules] == [
        "def register(rules):\n    pass\n"
    ]


@pytest.mark.parametrize(
    ("reference", "code", "text"),
    [
        ("score", "source-required", "Write lab:score or theory:score."),
        ("missing:score", "unknown-source", "Declare [sources.missing] in view.toml"),
        ("Bad_Source:score", "projection-target-invalid", "Invalid notebook source"),
    ],
)
def test_a_reference_to_no_notebook_blocks_publication(
    tmp_path: Path, reference: str, code: str, text: str
) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest(
            view.provider,
            None,
            sources={"theory": ViewSource(()), "lab": ViewSource(())},
        ),
        encoding="utf-8",
    )
    view = over_named_sources(view)
    (view.root / "index.html").write_text(
        '<!doctype html><html><head></head><body><main id="app-shell">\n'
        f'<span mo-value="{reference}"></span></main></body></html>',
        encoding="utf-8",
    )

    (problem,) = inspect_view_project_sync(view).diagnostics
    assert problem.code == code
    assert text in f"{problem.message} {problem.hint}"
    assert problem.source is not None
    assert (problem.source.path.name, problem.source.line) == ("index.html", 2)
    with pytest.raises(ViewProjectError):
        publish_artifact(view, "development")


def test_a_view_gains_a_notebook_and_loses_it_without_edits_to_its_names(
    tmp_path: Path,
) -> None:
    view = project(tmp_path)
    page = view.root / "index.html"
    one = (
        '<!doctype html><html><head></head><body><main id="app-shell">'
        '<span mo-value="total"></span><marimo-cell name="summary"></marimo-cell>'
        "</main></body></html>"
    )

    def publish(sources: dict[str, ViewSource], document: str) -> ViewArtifact:
        view.manifest.write_text(
            encode_view_manifest(view.provider, ("values",), sources=sources),
            encoding="utf-8",
        )
        page.write_text(document, encoding="utf-8")
        current = over_named_sources(view)
        assert inspect_view_project_sync(current).diagnostics == ()
        return publish_artifact(current, "development")

    alone = publish({}, one)
    added = {"lab": ViewSource(("run",), {"total": {"variable": "observed"}})}
    beside = publish(
        added, one.replace("</main>", '<b mo-value="lab:total"></b></main>')
    )
    again = publish({}, one)

    assert grant_for(beside) == grant_for(alone)
    assert beside.source_sites(None) == alone.sites
    assert grant_for(beside, "lab").values.variables == {"total": "observed"}
    assert again.artifact_revision == alone.artifact_revision


def test_a_name_with_and_without_the_only_source_reads_one_value(
    tmp_path: Path,
) -> None:
    view = project(tmp_path)
    view.manifest.write_text(
        encode_view_manifest(
            view.provider, None, sources={"lab": ViewSource(("values",))}
        ),
        encoding="utf-8",
    )
    (view.root / "index.html").write_text(
        '<!doctype html><html><head></head><body><main id="app-shell">'
        '<b mo-value="total"></b><b mo-value="lab:total"></b></main></body></html>',
        encoding="utf-8",
    )
    view = over_named_sources(view)

    artifact = publish_artifact(view, "development")

    assert [site.targets for site in artifact.source_sites("lab")] == [
        ("total",),
        ("total",),
    ]
    assert list(artifact.source_values("lab").declared) == ["total"]
