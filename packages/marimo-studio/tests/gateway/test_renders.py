"""A Typst view's page follows its render on the view stream and fetches the
rendered PDF by content, with byte ranges.

The gateway runs in front of a `FakeHost` whose values `FakeValueReader`
holds, and the view is a real publication of the Typst starter, rendered by
the provider through the render service.
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

import anyio
import httpx
import pytest

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._gateway.app import Gateway, ViewSite
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.grant import Grant
from marimo_studio._providers.builtin.typst import provider
from marimo_studio._renders.capture import RenderSource
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.port import FrameReader
from marimo_studio._views.build import build_view_project_sync
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..asgi_client import client_for
from ..capabilities.values_support import FakeValueReader
from ..helpers import load_standalone_project
from ..provider_test_support import provider_starter_context
from ..renders.support import DEADLINE, Notebook
from ..upstream.support import FakeHost
from ..workspace_api.fakes import StaticViews
from .asgi_support import redeem

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        not provider.availability().available,
        reason="marimo-studio[typst] is unavailable",
    ),
]

PORT = 49241
PAGE = {"Origin": f"http://127.0.0.1:{PORT}", "Sec-Fetch-Site": "same-origin"}
MAIN = """#import "marimo.typ": marimo_value
= Report
Total: #marimo_value("report.total", default: 0)
"""


DOUBLED = """#import "marimo.typ": marimo_value
#let doubled = marimo_value("doubled-total", default: none)
#if doubled != none and doubled != 84 { panic("doubled-total read " + repr(doubled)) }
Doubled: #doubled
"""
DOUBLED_VALUES = """
rules = ["rules.py"]

[values.doubled-total]
variable = "report"
pointer = "/total"
transform = "transforms.py:double"
"""


def typst_view(root: Path, main: str = MAIN, values: str = "") -> ArtifactLease:
    starter = provider.starters()[0]
    plan = provider.create(
        starter, provider_starter_context(root, view_name="report", starter=starter)
    )
    project = root / "report"
    for relative, content in plan.files.items():
        path = project.joinpath(*relative.parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (project / "view.toml").write_text(
        encode_view_manifest("marimo-studio/typst", ()) + values, encoding="utf-8"
    )
    (project / "transforms.py").write_text(
        "def double(total):\n    return total * 2\n", encoding="utf-8"
    )
    (project / "rules.py").write_text(
        "def register(rules):\n    pass\n", encoding="utf-8"
    )
    (project / "main.typ").write_text(main, encoding="utf-8")
    return build_view_project_sync(
        load_standalone_project(project), profile="development"
    )


@dataclass(frozen=True)
class Served:
    http: httpx.AsyncClient
    notebook: Notebook
    revision: str
    renders: Renders


@asynccontextmanager
async def serving_view(
    tmp_path: Path, main: str = MAIN, values: str = ""
) -> AsyncGenerator[Served]:
    lease = await anyio.to_thread.run_sync(typst_view, tmp_path, main, values)
    try:
        async with FakeHost(tmp_path) as host:
            notebook = Notebook(host, FakeValueReader())
            views = StaticViews({"report": lease}, tmp_path / "analysis.py")
            source = RenderSource(host, notebook.reader, notebook.id)
            async with Renders(views, lambda _: nullcontext(source)) as renders:
                gateway = Gateway(
                    host,
                    offered=host.project.operations,
                    grant=Grant(serves(())),
                    token="render-test-token",
                    port=PORT,
                    site=ViewSite(notebook.id, views, tmp_path, renders=renders),
                )
                origin = gateway.view("report", PORT)
                async with client_for(origin, port=PORT) as (http, _):
                    opened = await redeem(http, origin.launch_link())
                    assert opened.status_code == 204
                    yield Served(
                        http, notebook, lease.artifact.artifact_revision, renders
                    )
                await gateway.aclose()
    finally:
        lease.close()


@pytest.fixture
async def served(tmp_path: Path) -> AsyncIterator[Served]:
    async with serving_view(tmp_path) as served:
        yield served


async def ready_render(http: httpx.AsyncClient) -> dict[str, object]:
    """Follow the view stream until its render is ready, and return it."""
    reader = FrameReader()
    with anyio.fail_after(DEADLINE * 6):
        async with http.stream(
            "GET", "/report/_studio/events", headers=PAGE
        ) as response:
            assert response.status_code == 200
            async for chunk in response.aiter_raw():
                for frame in reader.feed(chunk):
                    if frame.event != "render":
                        continue
                    render = json.loads(frame.data)["render"]
                    if render["state"]["status"] == "ready":
                        return render
    raise AssertionError("The stream ended before the render was ready")


async def rendered_pdf(served: Served) -> tuple[str, bytes]:
    await served.notebook.start()
    await served.notebook.produce(42)
    render = await ready_render(served.http)
    bundle = render["bundle"]
    assert isinstance(bundle, dict)
    (file,) = bundle["files"]
    response = await served.http.get(f"/report/{file['url']}", headers=PAGE)
    return file["url"], response.content


async def test_the_view_stream_carries_the_render_until_its_pdf_is_ready(
    served: Served,
) -> None:
    await served.notebook.start()
    await served.notebook.produce(42)

    render = await ready_render(served.http)

    bundle = render["bundle"]
    assert isinstance(bundle, dict)
    assert render["source"] == "main.typ"
    assert bundle["main"] == "main.pdf"
    assert bundle["absent"] == []
    assert [file["media_type"] for file in bundle["files"]] == ["application/pdf"]
    assert bundle["reads"] == [
        {
            "kind": "value",
            "target": "report.total",
            "cell_id": "cell-producer",
            "cell_name": "producer",
        }
    ]


async def test_a_rendered_file_answers_byte_ranges(served: Served) -> None:
    url, whole = await rendered_pdf(served)

    head = await served.http.get(
        f"/report/{url}", headers={**PAGE, "Range": "bytes=0-7"}
    )
    tail = await served.http.get(
        f"/report/{url}", headers={**PAGE, "Range": "bytes=-5"}
    )
    outside = await served.http.get(
        f"/report/{url}", headers={**PAGE, "Range": f"bytes={len(whole)}-"}
    )

    assert whole.startswith(b"%PDF-")
    assert head.status_code == 206
    assert head.content == whole[:8]
    assert head.headers["content-range"] == f"bytes 0-7/{len(whole)}"
    assert tail.status_code == 206
    assert tail.content == whole[-5:]
    assert outside.status_code == 416
    assert outside.headers["content-range"] == f"bytes */{len(whole)}"


async def test_a_rendered_file_is_cached_by_its_content(served: Served) -> None:
    url, _whole = await rendered_pdf(served)

    first = await served.http.get(f"/report/{url}", headers=PAGE)
    again = await served.http.get(
        f"/report/{url}", headers={**PAGE, "If-None-Match": first.headers["etag"]}
    )

    assert first.headers["accept-ranges"] == "bytes"
    assert "immutable" in first.headers["cache-control"]
    assert again.status_code == 304


async def test_a_file_outside_the_view_s_bundles_is_not_found(served: Served) -> None:
    url, _whole = await rendered_pdf(served)

    missing = await served.http.get(
        f"/report/{url.rsplit('/', 1)[0]}/other.pdf", headers=PAGE
    )
    escaping = await served.http.get(
        f"/report/{url.rsplit('/', 1)[0]}/%2E%2E/main.pdf", headers=PAGE
    )

    assert missing.status_code == 404
    assert escaping.status_code == 404


async def test_a_render_reads_a_declared_value_through_its_transform(
    tmp_path: Path,
) -> None:
    async with serving_view(tmp_path, DOUBLED, DOUBLED_VALUES) as served:
        await served.notebook.start()
        await served.notebook.produce(42)
        render = await ready_render(served.http)

    bundle = render["bundle"]
    assert isinstance(bundle, dict)
    assert bundle["absent"] == []
    assert [(read["target"], read["cell_name"]) for read in bundle["reads"]] == [
        ("doubled-total", "producer")
    ]
    reads = served.notebook.reader.reads
    assert reads
    assert {
        (spec.variable, spec.pointer, spec.transform.call, len(rules))
        for _, spec, rules in reads
        if spec.transform is not None
    } == {("report", "/total", "double", 1)}
    assert all(spec.transform is not None for _, spec, _ in reads)
