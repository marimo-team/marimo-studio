"""What an export records of a view's page: the values it declares, each
under its name, and the cells its cell hosts show."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import anyio
import httpx
import pytest
from marimo_export import ReadSpec, Transform

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery.published import grant_for
from marimo_studio._delivery.recording import (
    _held_renders,
    reads_of,
)
from marimo_studio._host.grant import ViewCapability
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.project_manifest import encode_view_manifest
from marimo_studio.errors import ExportError

from ..helpers import load_standalone_project

DOCUMENT = (
    "<!doctype html><html><head><title>Report</title></head><body>"
    '<main id="app-shell"><span mo-value="metrics.total"></span>'
    '<span mo-value="metrics.missing"></span>'
    '<marimo-output value="chart" accept="image/png"></marimo-output>'
    '<marimo-output value="figure"></marimo-output>'
    '<marimo-cell name="summary"></marimo-cell>'
    '<marimo-cell name="chart_cell"></marimo-cell>'
    "</main></body></html>"
)


VALUE_HOST = ("application/vnd.apache.arrow.stream", "application/json")
VALUES = """
[values.order-counts]
variable = "orders"
transform = "lambda orders: len(orders)"
accept = ["application/json"]

[values.chart]
variable = "chart"
pointer = "/figure"
"""


def publish(
    root: Path,
    name: str,
    capabilities: tuple[ViewCapability, ...],
    document: str,
    values: str = "",
) -> ArtifactLease:
    project_root = root / "views" / name
    project_root.mkdir(parents=True)
    (project_root / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", capabilities) + values,
        encoding="utf-8",
    )
    (project_root / "index.html").write_text(document, encoding="utf-8")
    return publish_view(load_standalone_project(project_root), "production")


@pytest.fixture
def report(tmp_path: Path) -> Iterator[ArtifactLease]:
    with publish(tmp_path, "report", ("values",), DOCUMENT) as lease:
        yield lease


def test_each_selector_a_page_shows_reads_by_its_name_in_its_hosts_types(
    report: ArtifactLease,
) -> None:
    reads = reads_of(report.artifact.sites, report.artifact.declared)

    assert {name: entry.read for name, entry in reads.declared.items()} == {
        "chart@image/png": ReadSpec("chart", accept=("image/png",)),
        "figure@display": ReadSpec("figure", accept=("*/*",)),
        "metrics.missing": ReadSpec("metrics", "/missing", accept=VALUE_HOST),
        "metrics.total": ReadSpec("metrics", "/total", accept=VALUE_HOST),
    }


def test_a_data_host_and_a_display_host_of_one_selector_record_two_reads(
    tmp_path: Path,
) -> None:
    document = (
        '<!doctype html><html><head></head><body><main id="app-shell">'
        '<span mo-value="summary"></span>'
        '<marimo-output value="summary"></marimo-output></main></body></html>'
    )
    with publish(tmp_path, "both", ("values",), document) as lease:
        reads = reads_of(lease.artifact.sites, lease.artifact.declared)

    assert {name: entry.read for name, entry in reads.declared.items()} == {
        "summary": ReadSpec("summary", accept=VALUE_HOST),
        "summary@display": ReadSpec("summary", accept=("*/*",)),
    }


def test_each_value_view_toml_declares_reads_by_its_name(tmp_path: Path) -> None:
    with publish(tmp_path, "declared", ("values",), DOCUMENT, VALUES) as lease:
        reads = reads_of(lease.artifact.sites, lease.artifact.declared)

    assert reads.declared["order-counts"].read == ReadSpec(
        "orders",
        transform=Transform("lambda orders: len(orders)"),
        accept=("application/json",),
    )
    assert reads.declared["chart"].read == ReadSpec("chart", "/figure")
    assert reads.declared["chart@image/png"].read == ReadSpec(
        "chart", "/figure", accept=("image/png",)
    )


def test_a_host_that_picks_its_target_at_runtime_is_refused(tmp_path: Path) -> None:
    document = DOCUMENT.replace(
        '<span mo-value="metrics.missing"></span>',
        '<span mo-value="metrics.missing" data-marimo-allow="*"></span>',
    )
    with (
        publish(tmp_path, "dynamic", ("values",), document) as lease,
        pytest.raises(ExportError, match="data-marimo-allow"),
    ):
        reads_of(lease.artifact.sites, lease.artifact.declared)


def test_the_recorded_outputs_are_those_of_the_cells_the_page_shows(
    report: ArtifactLease,
) -> None:
    assert grant_for(report.artifact).cells == {"chart_cell", "summary"}


def test_a_page_without_cell_hosts_records_no_outputs(tmp_path: Path) -> None:
    document = (
        "<!doctype html><html><head></head><body>"
        '<main id="app-shell"><span mo-value="a"></span></main></body></html>'
    )
    with publish(tmp_path, "values", ("values",), document) as lease:
        assert grant_for(lease.artifact).cells == frozenset()


@pytest.mark.anyio
async def test_render_stream_ending_before_ready_fails_the_export() -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, content=b"event: render\ndata: {}\n\n")
    )
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost"
    ) as http:
        with (
            anyio.fail_after(1),
            pytest.raises(ExportError, match="stream ended before it was ready"),
        ):
            async with _held_renders(http, "/report", True):
                pytest.fail("Recording started before the view was ready")


@pytest.mark.anyio
async def test_render_stream_ending_during_recording_fails_the_export() -> None:
    recording = anyio.Event()

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"event: ready\ndata: {}\n\n"
            await recording.wait()

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=Stream()))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost"
    ) as http:
        with (
            anyio.fail_after(1),
            pytest.raises(ExportError, match="stream ended during recording"),
        ):
            async with _held_renders(http, "/report", True):
                recording.set()
                await anyio.sleep_forever()


@pytest.mark.anyio
async def test_cancelling_a_recording_closes_its_render_stream() -> None:
    closed = anyio.Event()
    stopped = anyio.Event()

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            try:
                yield b"event: ready\ndata: {}\n\n"
                await anyio.sleep_forever()
            finally:
                stopped.set()

        async def aclose(self) -> None:
            closed.set()

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=Stream()))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost"
    ) as http:
        with anyio.fail_after(1), anyio.CancelScope() as cancel:
            async with _held_renders(http, "/report", True):
                cancel.cancel()
                await anyio.lowlevel.checkpoint()

    assert stopped.is_set()
    assert closed.is_set()
