"""A view's `[values]` and `rules` in `view.toml` pass Studio's validation
before a page or render reads them."""

from __future__ import annotations

from pathlib import Path

import pytest

from marimo_studio._views.build import publish_view
from marimo_studio._views.project_inspection import inspect_view_project_sync
from marimo_studio._views.validation.static import check_studio
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import MarimoStudioError

from .source_test_support import document
from .source_test_support import studio as prepared

VIEW = "dashboard"


def declare(studio: StudioWorkspace, values: str, page: str = "") -> StudioWorkspace:
    project = studio.views[VIEW]
    project.manifest.write_text(
        project.manifest.read_text(encoding="utf-8") + values, encoding="utf-8"
    )
    (project.root / "index.html").write_text(document(page), encoding="utf-8")
    return load_studio(studio.notebook)


def codes(studio: StudioWorkspace) -> set[str]:
    inspection = inspect_view_project_sync(studio.views[VIEW])
    return {item.code for item in inspection.diagnostics if item.severity == "error"}


def test_a_transform_whose_file_is_missing_fails_validation(
    notebook_path: Path,
) -> None:
    studio = declare(
        prepared(notebook_path),
        '\n[values.order-counts]\nvariable = "orders"\n'
        'transform = "transforms.py:count"\n',
    )

    report = check_studio(studio, view_name=VIEW)

    assert codes(studio) == {"view-values-invalid"}
    assert not report.ok
    (failed,) = [item for item in report.checks if item.status == "fail"]
    assert "transforms.py, which the view does not hold" in failed.message


def test_a_page_that_shows_an_undeclared_value_fails_validation(
    notebook_path: Path,
) -> None:
    studio = declare(
        prepared(notebook_path), "", '<span mo-value="order-counts"></span>'
    )

    inspection = inspect_view_project_sync(studio.views[VIEW])

    (problem,) = [item for item in inspection.diagnostics if item.severity == "error"]
    assert problem.code == "value-undeclared"
    assert problem.source is not None
    assert problem.source.path.as_posix() == "index.html"


def test_a_build_refuses_a_rules_file_without_register(notebook_path: Path) -> None:
    studio = prepared(notebook_path)
    (studio.views[VIEW].root / "rules.py").write_text("x = 1\n", encoding="utf-8")
    studio = declare(studio, '\nrules = ["rules.py"]\n')

    with pytest.raises(MarimoStudioError) as raised:
        publish_view(studio.views[VIEW], "development")

    assert "defines no register(rules)" in str(raised.value)


def test_a_page_reads_a_declared_value_by_its_name(notebook_path: Path) -> None:
    studio = prepared(notebook_path)
    (studio.views[VIEW].root / "transforms.py").write_text(
        "def count(rows):\n    return len(rows)\n", encoding="utf-8"
    )
    studio = declare(
        studio,
        '\n[values.order-counts]\nvariable = "orders"\n'
        'transform = "transforms.py:count"\n',
        '<span mo-value="order-counts"></span>',
    )

    assert codes(studio) == set()
    with publish_view(studio.views[VIEW], "development") as lease:
        values = lease.artifact.source_values(None)

    assert values.resolve("order-counts") is not None
    assert values.resolve("orders") is None


def test_an_element_that_shares_no_type_with_a_declared_value_fails_validation(
    notebook_path: Path,
) -> None:
    studio = declare(
        prepared(notebook_path),
        '\n[values.order-counts]\nvariable = "orders"\naccept = ["text/csv"]\n',
        '<span mo-value="order-counts"></span>',
    )

    inspection = inspect_view_project_sync(studio.views[VIEW])

    (problem,) = [item for item in inspection.diagnostics if item.severity == "error"]
    assert problem.code == "value-not-acceptable"
    assert problem.message == (
        "A mo-value element reads order-counts in "
        "application/vnd.apache.arrow.stream, application/json, and "
        "[values.order-counts] in view.toml accepts only text/csv."
    )
    assert problem.hint is not None
    assert "[values.order-counts].accept" in problem.hint


def test_an_output_element_of_a_data_value_fails_validation_naming_both_remedies(
    notebook_path: Path,
) -> None:
    studio = declare(
        prepared(notebook_path),
        '\n[values.north-orders]\nvariable = "orders"\naccept = ["application/json"]\n',
        '<marimo-output value="north-orders"></marimo-output>',
    )

    inspection = inspect_view_project_sync(studio.views[VIEW])

    (problem,) = [item for item in inspection.diagnostics if item.severity == "error"]
    assert problem.code == "value-not-acceptable"
    assert problem.message == (
        "A <marimo-output> element reads north-orders in */*, and "
        "[values.north-orders] in view.toml accepts only application/json."
    )
    assert problem.hint == (
        'Add "*/*" to [values.north-orders].accept in view.toml, or add an image '
        "type such as image/png to it and list that type in the element's accept "
        "attribute."
    )


def test_an_output_element_of_an_image_value_names_the_image_types_it_lists(
    notebook_path: Path,
) -> None:
    studio = declare(
        prepared(notebook_path),
        '\n[values.chart]\nvariable = "orders"\n'
        'accept = ["application/json", "image/svg+xml"]\n',
        '<marimo-output value="chart"></marimo-output>',
    )

    inspection = inspect_view_project_sync(studio.views[VIEW])

    (problem,) = [item for item in inspection.diagnostics if item.severity == "error"]
    assert problem.hint == (
        'Add "*/*" to [values.chart].accept in view.toml, or give the element an '
        "accept attribute that lists one of image/svg+xml."
    )


def test_an_output_element_of_a_value_that_accepts_its_display_form_builds(
    notebook_path: Path,
) -> None:
    studio = declare(
        prepared(notebook_path),
        '\n[values.north-orders]\nvariable = "orders"\n'
        'accept = ["application/json", "*/*"]\n',
        '<marimo-output value="north-orders"></marimo-output>',
    )

    assert codes(studio) == set()
    with publish_view(studio.views[VIEW], "development") as lease:
        shown = lease.artifact.source_values(None).resolve("north-orders@display")

    assert shown is not None and shown.read.accept == ("*/*",)


def test_an_element_reads_a_declared_value_in_the_types_both_list_in_its_order(
    notebook_path: Path,
) -> None:
    studio = declare(
        prepared(notebook_path),
        '\n[values.chart]\nvariable = "orders"\n'
        'accept = ["image/png", "image/svg+xml", "text/plain"]\n'
        '\n[values.totals]\nvariable = "orders"\n'
        'accept = ["text/csv", "application/json"]\n',
        '<marimo-output value="chart" accept="image/svg+xml,image/jpeg,image/png">'
        "</marimo-output>"
        '<span mo-value="totals"></span>',
    )

    assert codes(studio) == set()
    with publish_view(studio.views[VIEW], "development") as lease:
        values = lease.artifact.source_values(None)

    chart = values.resolve("chart@image/svg+xml,image/jpeg,image/png")
    totals = values.resolve("totals")
    assert chart is not None
    assert chart.read.accept == ("image/svg+xml", "image/png")
    assert totals is not None
    assert totals.read.accept == ("application/json",)
