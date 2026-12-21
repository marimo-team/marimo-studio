"""Value reads, media handles, and output files through the gateway.

The gateway runs in front of a `FakeHost` with the values and media
capabilities over `FakeValueReader`. The fake host carries the reader's
`variable` records, so the gateway can tell whether a handle's revision is
current. The `report` view declares named values in its `view.toml`, with a
transform and rules from its directory, and its page shows two selectors.
"""

from __future__ import annotations

import ast
import json
import typing
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator, Mapping
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from urllib.parse import quote

import anyio
import httpx
import msgspec
import pytest
from marimo_export.host import (
    HostCapabilities,
    HostClient,
    HostEvent,
    Revision,
    ValueMedia,
    ValueRead,
)
from marimo_export.host.experimental import PythonScratchValueReader

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._capabilities.media import routes as media_routes
from marimo_studio._capabilities.media.held import HeldMedia
from marimo_studio._capabilities.media.routes import handles, output_files
from marimo_studio._capabilities.values.client import ClientValueReader
from marimo_studio._capabilities.values.routes import routes as value_routes
from marimo_studio._delivery.asgi_client import client_for
from marimo_studio._gateway.app import Gateway, ViewSite
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.capability import Capability
from marimo_studio._host.grant import Grant, ViewCapability
from marimo_studio._host.keys import new_key
from marimo_studio._host.values import Values
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame, FrameReader
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..capabilities.values_support import (
    KIT_CELLS,
    FakeValueReader,
    Kit,
)
from ..helpers import load_standalone_project
from ..upstream.support import Credentials, FakeHost, until_ready
from ..workspace_api.fakes import StaticViews
from .asgi_support import composed_gateway, redeem

pytestmark = pytest.mark.anyio

PORT = 49251
STUDIO_PORT = 49252
UPSTREAM_PORT = 49253
ORIGIN = f"http://127.0.0.1:{PORT}"
TOKEN = "values-gateway-token"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
PAGE = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
API = "/api/marimo/v1"
DOCUMENT = (
    "<!doctype html><html><head><title>Report</title></head><body>"
    '<main id="app-shell"><span mo-value="metrics.total"></span>'
    '<marimo-output value="metrics.total"></marimo-output>'
    '<span mo-value="chart"></span></main></body></html>'
)
VALUES = """
rules = ["rules.py"]

[values.order-counts]
variable = "orders"
transform = "transforms.py:count_by_region"

[values.ledger-totals]
variable = "ledger"

[values.total-json]
variable = "metrics"
pointer = "/total"
accept = ["application/json"]
"""
TRANSFORMS = (
    "def count_by_region(orders):\n"
    "    counts = {}\n"
    "    for order in orders:\n"
    '        counts[order["region"]] = counts.get(order["region"], 0) + 1\n'
    "    return counts\n"
)
RULES = 'def register(rules):\n    rules.data("fractions:Fraction", float)\n'
CHART = (
    "class Chart:\n"
    "    def _repr_png_(self):\n"
    "        return b'\\x89PNG' + bytes(range(256))\n"
    "\n"
    "chart = Chart()",
    ("Chart", "chart"),
)
ORDERS = (
    'orders = [{"region": "north"}, {"region": "south"}, {"region": "north"}]',
    ("orders",),
)


def publish(
    root: Path, name: str, capabilities: tuple[ViewCapability, ...]
) -> ArtifactLease:
    project_root = root / "views" / name
    project_root.mkdir(parents=True)
    (project_root / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", capabilities) + VALUES,
        encoding="utf-8",
    )
    (project_root / "transforms.py").write_text(TRANSFORMS, encoding="utf-8")
    (project_root / "rules.py").write_text(RULES, encoding="utf-8")
    (project_root / "index.html").write_text(DOCUMENT, encoding="utf-8")
    return publish_view(load_standalone_project(project_root), "development")


class Setup:
    def __init__(self, fake: FakeHost, reader: FakeValueReader, kit: Kit) -> None:
        self.fake = fake
        self.reader = reader
        self.kit = kit

    def value_path(self, name: str, view: str | None = None) -> str:
        base = API if view is None else f"/{view}{API}"
        return (
            f"{base}/notebooks/{self.kit.notebook_id}/studio/values/"
            f"{quote(name, safe='')}"
        )

    def media_path(self, media_id: str, view: str | None = None) -> str:
        base = API if view is None else f"/{view}{API}"
        return f"{base}/notebooks/{self.kit.notebook_id}/studio/media/{media_id}"

    def rebind(self, name: str) -> None:
        old = self.kit.variables[name]
        self.kit = self.reader.run(
            [cell for cell in (*KIT_CELLS, CHART, ORDERS) if name in cell[1]],
            self.kit.notebook_id,
        )
        self.fake.unbind(self.kit.notebook_id, old.id)
        self.fake.bind(self.kit.notebook_id, self.kit.variables[name])


def _site(
    notebook_id: str, views: Mapping[str, ArtifactLease], assets: Path
) -> ViewSite:
    return ViewSite(notebook_id, StaticViews(views), assets, framing=(STUDIO_PORT,))


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[Setup]:
    async with FakeHost(tmp_path, credentials=Credentials.EDITOR) as fake:
        notebook_id = fake.add_notebook("report.py", ("answer",))
        await fake.start_runtime(notebook_id, protocol.StartRuntimeRequest(), new_key())
        reader = FakeValueReader()
        kit = reader.run((*KIT_CELLS, CHART, ORDERS), notebook_id)
        for variable in kit.variables.values():
            fake.bind(notebook_id, variable)
        yield Setup(fake, reader, kit)


@pytest.fixture
def views(tmp_path: Path) -> Iterator[dict[str, ArtifactLease]]:
    published = {
        "report": publish(tmp_path, "report", ("values",)),
        "plain": publish(tmp_path, "plain", ()),
    }
    with ExitStack() as stack:
        for view in published.values():
            stack.callback(view.close)
        yield published


def gateway_for(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> Gateway:
    media = HeldMedia()
    capabilities = [
        Capability(
            {**value_routes(setup.reader, media), **handles(media, setup.fake)},
            output_files(setup.fake.files()),
        ),
    ]
    assets = tmp_path / "assets"
    assets.mkdir(exist_ok=True)
    return Gateway(
        setup.fake,
        offered=setup.fake.project.operations,
        capabilities=capabilities,
        grant=Grant(
            serves(op for capability in capabilities for op in capability.operations),
            Values(any_selector=True),
        ),
        token=TOKEN,
        port=PORT,
        site=_site(setup.kit.notebook_id, views, assets),
    )


@asynccontextmanager
async def browser(
    gateway: Gateway, view: str = "report"
) -> AsyncGenerator[httpx.AsyncClient]:
    origin = gateway.view(view, PORT)
    async with client_for(origin, port=PORT) as (http, _):
        opened = await redeem(http, origin.launch_link())
        assert opened.status_code == 204
        yield http


def problem_of(response: httpx.Response) -> protocol.Problem:
    assert response.headers["content-type"] == "application/problem+json"
    return msgspec.json.decode(response.content, type=protocol.Problem)


def value_of(response: httpx.Response) -> protocol.ValueAnswer:
    assert response.status_code == 200, response.text
    return msgspec.json.decode(response.content, type=protocol.ValueAnswer)


def json_of(answer: protocol.ValueAnswer) -> object:
    assert isinstance(answer.value, protocol.ValueMedia)
    assert answer.value.media.mimetype == "application/json"
    return msgspec.json.decode(answer.value.media.data)


# Composition


@pytest.mark.parametrize(
    ("name", "operation"),
    [("marimo", "runtime.execute"), ("custom", "studio.value.read")],
)
async def test_gateway_advertises_supported_value_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, operation: str
) -> None:
    async with (
        FakeHost(tmp_path, operations=(operation,)) as fake,
        composed_gateway(
            fake, monkeypatch, token=TOKEN, port=PORT, name=name
        ) as gateway,
        client_for(gateway, port=PORT) as (http, _),
        http.stream(
            "GET", f"{API}/events", headers=BEARER, params={"kinds": "host"}
        ) as stream,
    ):
        (host,) = await until_ready(frames(stream))

    assert "studio.value.read" in msgspec.json.decode(host.data)["host"]["operations"]


async def test_a_private_gateway_passes_a_raised_read_budget_to_the_host(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    limit = 65 * 1024 * 1024
    variable = setup.kit.variables["chart"]
    budgets = []

    expected = Revision(variable.revision.execution_id, variable.revision.update)

    async def snapshot(*args, **kwargs):
        return (HostEvent("variable", {"variable": msgspec.to_builtins(variable)}),)

    async def capabilities(*args):
        execute = frozenset({"runtime.execute"})
        return HostCapabilities(execute, execute)

    async def read(self, notebook, variable_id, *, revision, max_bytes, **options):
        assert variable_id == variable.id and revision == expected
        budgets.append(max_bytes)
        return ValueRead(
            variable_id, revision, ValueMedia("image/png", "cG5n"), "image/png"
        )

    monkeypatch.setattr(HostClient, "snapshot", snapshot)
    monkeypatch.setattr(HostClient, "capabilities", capabilities)
    monkeypatch.setattr(PythonScratchValueReader, "read", read)
    async with composed_gateway(
        setup.fake, monkeypatch, token=TOKEN, port=PORT, value_bytes=limit
    ) as gateway:
        async with client_for(gateway, port=PORT) as (http, _):
            answer = value_of(
                await http.get(
                    setup.value_path("chart"),
                    headers=BEARER,
                    params={"accept": "image/png"},
                )
            )
            assert isinstance(answer.value, protocol.ValueHandle)
            media = await http.get(
                setup.media_path(answer.value.media_id), headers=BEARER
            )
        assert media.status_code == 200
        assert media.content == b"png"
        assert budgets == [limit]


@pytest.mark.parametrize(
    ("name", "operation"), [("marimo", "runtime.run"), ("custom", "runtime.execute")]
)
async def test_a_gateway_without_values_advertises_no_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, operation: str
) -> None:
    async with (
        FakeHost(tmp_path, operations=(operation,)) as fake,
        composed_gateway(
            fake, monkeypatch, token=TOKEN, port=PORT, name=name
        ) as gateway,
        client_for(gateway, port=PORT) as (http, _),
        http.stream(
            "GET", f"{API}/events", headers=BEARER, params={"kinds": "host"}
        ) as stream,
    ):
        (host,) = await until_ready(frames(stream))
        read = await http.get(
            f"{API}/notebooks/nb-1/studio/values/total", headers=BEARER
        )

    assert (
        "studio.value.read" not in msgspec.json.decode(host.data)["host"]["operations"]
    )
    assert isinstance(problem_of(read), protocol.UnsupportedOperationProblem)


@pytest.mark.parametrize(
    ("credentials", "status"), [(Credentials.BEARER, 404), (Credentials.EDITOR, 200)]
)
async def test_notebook_files_need_the_server_access_token(
    tmp_path: Path,
    views: dict[str, ArtifactLease],
    credentials: Credentials,
    status: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with FakeHost(
        tmp_path, operations=("runtime.run",), credentials=credentials
    ) as upstream:
        notebook = upstream.add_notebook("report.py", ("answer",))
        upstream.output_files["5-chart.png"] = ("image/png", b"\x89PNGx")
        upstream.public_files[notebook, "public/style.css"] = ("text/css", b"p {}")
        async with (
            composed_gateway(
                upstream,
                monkeypatch,
                token=TOKEN,
                port=PORT,
                site=_site(notebook, views, tmp_path),
            ) as gateway,
            browser(gateway, "plain") as http,
        ):
            output = await http.get("/plain/@file/5-chart.png", headers=PAGE)
            public = await http.get("/plain/public/style.css", headers=PAGE)

    assert output.status_code == public.status_code == status
    if status == 200:
        assert output.content == b"\x89PNGx"
        assert public.content == b"p {}"


async def frames(response: httpx.Response) -> AsyncIterator[Frame]:
    reader = FrameReader()
    async for chunk in response.aiter_raw():
        for frame in reader.feed(chunk):
            yield frame


# Reads


@pytest.mark.parametrize(
    "query",
    [
        "execution_id=e",
        "update=0",
        "execution_id=&update=1",
        "execution_id=e&update=0&update=1",
        "execution_id=e&execution_id=f&update=0",
        "execution_id=e&update=-1",
        "execution_id=e&update=01",
        "execution_id=e&update=9007199254740992",
        "execution_id=e&update=1.0",
    ],
)
async def test_malformed_revision_is_rejected_before_reading(
    query: str, setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.get(
            setup.value_path("metrics.total", "report") + "?" + query, headers=PAGE
        )
    assert isinstance(problem_of(response), protocol.InvalidRequestProblem)
    assert setup.reader.reads == []


async def test_a_view_can_require_the_revision_it_displayed(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    revision = setup.kit.variables["metrics"].revision
    params = {"execution_id": revision.execution_id, "update": str(revision.update)}
    path = setup.value_path("metrics.total", "report")
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        answer = value_of(await http.get(path, headers=PAGE, params=params))
        assert answer.revision == revision
        setup.rebind("metrics")
        stale = await http.get(path, headers=PAGE, params=params)
        assert isinstance(problem_of(stale), protocol.ConflictProblem)
        assert value_of(await http.get(path, headers=PAGE)).revision != revision


async def test_the_host_surface_reads_any_selector(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        response = await http.get(
            setup.value_path("metrics.label"),
            headers=BEARER,
            params={"accept": "application/json"},
        )

    answer = value_of(response)
    assert answer.variable_id == setup.kit.variables["metrics"].id
    assert answer.revision == setup.kit.variables["metrics"].revision
    assert answer.accepted == "application/json"
    assert answer.value == protocol.ValueMedia(
        media=protocol.Media(data='"a<b>&\\"☃ \U0001f600"', mimetype="application/json")
    )


async def test_a_view_reads_a_selector_its_page_shows(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.get(
            setup.value_path("metrics.total", "report"),
            headers=PAGE,
            params={"accept": "application/json"},
        )

    assert json_of(value_of(response)) == 42


async def test_a_view_reads_a_declared_value_through_its_transform(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.get(
            setup.value_path("order-counts", "report"),
            headers=PAGE,
            params={"accept": "application/json"},
        )

    answer = value_of(response)
    assert json_of(answer) == {"north": 2, "south": 1}
    assert answer.variable_id == setup.kit.variables["orders"].id
    assert answer.accepted == "application/json"


async def test_a_view_reads_with_the_rules_of_its_directory(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.get(
            setup.value_path("ledger-totals", "report"),
            headers=PAGE,
            params={"accept": "application/json"},
        )

    assert json_of(value_of(response)) == {"rows": [{"region": "north", "total": 2.5}]}


async def test_a_data_host_and_a_display_host_of_one_selector_both_answer(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        data = await http.get(
            setup.value_path("metrics.total", "report"),
            headers=PAGE,
            params={"accept": "application/vnd.apache.arrow.stream,application/json"},
        )
        display = await http.get(
            setup.value_path("metrics.total@display", "report"),
            headers=PAGE,
            params={"accept": "*/*"},
        )

    assert json_of(value_of(data)) == 42
    shown = value_of(display)
    assert shown.accepted == "*/*"
    assert shown.value == protocol.ValueMedia(
        media=protocol.Media(data="42", mimetype="text/plain")
    )


@pytest.mark.parametrize(
    "name",
    [
        "orders",
        "orders@display",
        "metrics",
        "metrics.rows",
        "metrics.rows@display",
        "nested.regions",
        "undeclared-name",
    ],
)
async def test_a_view_may_not_read_a_value_it_does_not_declare(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path, name: str
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.get(setup.value_path(name, "report"), headers=PAGE)

    assert isinstance(problem_of(response), protocol.ForbiddenProblem)
    assert setup.reader.reads == []


async def test_a_view_without_values_may_not_read(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path), "plain") as http:
        response = await http.get(
            setup.value_path("metrics.total", "plain"), headers=PAGE
        )

    assert isinstance(problem_of(response), protocol.ForbiddenProblem)


async def test_a_value_that_lists_accept_answers_only_those_types(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        refused = await http.get(
            setup.value_path("total-json", "report"),
            headers=PAGE,
            params={"accept": "image/png,text/plain"},
        )
        narrowed = await http.get(
            setup.value_path("total-json", "report"),
            headers=PAGE,
            params={"accept": "application/vnd.apache.arrow.stream,application/json"},
        )

    assert refused.status_code == 406
    assert refused.headers["content-type"] == "application/problem+json"
    assert refused.json()["type"] == "urn:marimo-studio:problem:not-acceptable"
    assert refused.json()["available"] == ["application/json"]
    assert json_of(value_of(narrowed)) == 42
    assert [spec.accept for _, spec, _ in setup.reader.reads] == [("application/json",)]


async def test_a_view_catalog_tracks_its_project_and_child_records_across_reset(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with (
        browser(gateway_for(setup, views, tmp_path)) as http,
        http.stream("GET", f"/report{API}/events", headers=PAGE) as stream,
    ):
        events = frames(stream)
        opening = await until_ready(events)
        project = next(frame for frame in opening if frame.event == "project")
        notebook = setup.kit.notebook_id

        def emit(event: str, data: dict[str, object]) -> Frame:
            return setup.fake.publish(None, event, msgspec.json.encode(data))

        emit("extension.guide", {"text": "private"})
        emit("project", {"project": {"id": "other", "operations": []}})
        emit("runtime", {"runtime": {"id": "sibling", "notebook_id": "other"}})
        emit("runtime.removed", {"id": "sibling"})
        runtime = emit("runtime", {"runtime": {"id": "ours", "notebook_id": notebook}})
        removed = emit("runtime.removed", {"id": "ours"})
        emit("runtime.removed", {"id": "ours"})
        attached = emit(
            "attachment", {"attachment": {"id": "a", "notebook_id": notebook}}
        )
        reset = emit("reset", {})
        emit("attachment.removed", {"id": "a"})
        current = setup.fake.publish(None, "project", project.data)
        gone = emit("notebook.removed", {"id": notebook})
        setup.fake.publish(None, "project", project.data)
        ready = emit("ready", {})

        with anyio.fail_after(5):
            for expected in (runtime, removed, attached, reset, current, gone, ready):
                observed = await anext(events)
                assert (observed.event, observed.id) == (expected.event, expected.id)


async def test_a_view_learns_the_read_operation_from_its_notebook_record(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with (
        browser(gateway_for(setup, views, tmp_path)) as http,
        http.stream(
            "GET",
            f"/report{API}/events",
            headers=PAGE,
            params={"kinds": "notebook"},
        ) as stream,
    ):
        opening = await until_ready(frames(stream))

    (notebook,) = opening
    assert (
        "studio.value.read"
        in msgspec.json.decode(notebook.data)["notebook"]["operations"]
    )


@pytest.mark.parametrize(
    ("name", "query", "problem"),
    [
        ("metrics", {"accept": "image"}, (400, "urn:marimo:problem:invalid-request")),
        ("metrics.missing", {}, (404, "urn:marimo:problem:not-found")),
        ("unbound", {}, (404, "urn:marimo:problem:not-found")),
        (
            "ledger",
            {"accept": "application/json"},
            (406, "urn:marimo-studio:problem:not-acceptable"),
        ),
    ],
)
async def test_a_read_answers_its_problems(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    name: str,
    query: dict[str, str],
    problem: tuple[int, str],
) -> None:
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        response = await http.get(setup.value_path(name), headers=BEARER, params=query)

    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert (response.status_code, body["type"]) == problem
    assert body["status"] == response.status_code


READ_PROBLEMS = json.loads(
    (
        Path(__file__).resolve().parents[4]
        / "protocols/studio/values/conformance/cases/read-problems.json"
    ).read_text(encoding="utf-8")
)["cases"]


def _failing(failure: Mapping[str, object]) -> Callable[[str], protocol.Media]:
    """The scratch output of a read program that fails with `failure`, for
    the nonce of the read the code runs."""

    def output(code: str) -> protocol.Media:
        # The read program's last statement passes its request, a JSON
        # string literal, to `json.loads`.
        call = ast.parse(code).body[-1]
        assert isinstance(call, ast.Expr) and isinstance(call.value, ast.Call)
        loads = call.value.args[1]
        assert isinstance(loads, ast.Call) and isinstance(loads.args[0], ast.Constant)
        request = loads.args[0].value
        assert isinstance(request, str)
        nonce = json.loads(request)["nonce"]
        envelope = {"read": nonce, "kind": "error", **failure}
        return protocol.Media(mimetype="application/json", data=json.dumps(envelope))

    return output


async def _read_through_client(setup: Setup, accept: str) -> httpx.Response:
    """Read `metrics` through a gateway whose value reader is a host client
    of another gateway, as `open` reads a marimo host."""
    upstream = Gateway(
        setup.fake,
        offered=setup.fake.project.operations,
        capabilities=[],
        grant=Grant(serves(()), Values(any_selector=True)),
        token=TOKEN,
        port=UPSTREAM_PORT,
    )
    async with (
        client_for(upstream, port=UPSTREAM_PORT) as (_, transport),
        HostClient(
            f"http://127.0.0.1:{UPSTREAM_PORT}{API}",
            TOKEN,
            transport=transport,
            name="marimo",
        ) as client,
    ):
        values = Capability(value_routes(ClientValueReader(client), HeldMedia()))
        gateway = Gateway(
            setup.fake,
            offered=setup.fake.project.operations,
            capabilities=[values],
            grant=Grant(serves(values.operations), Values(any_selector=True)),
            token=TOKEN,
            port=PORT,
        )
        async with client_for(gateway, port=PORT) as (http, _):
            return await http.get(
                setup.value_path("metrics"), headers=BEARER, params={"accept": accept}
            )


@pytest.mark.parametrize("case", READ_PROBLEMS, ids=lambda case: case["name"])
async def test_a_failed_read_answers_the_problem_the_values_protocol_lists(
    setup: Setup, case: dict[str, typing.Any]
) -> None:
    setup.fake.script_scratch(setup.kit.notebook_id, media=_failing(case["failure"]))

    response = await _read_through_client(setup, ",".join(case["accept"]))

    assert response.headers["content-type"] == "application/problem+json"
    assert response.status_code == case["problem"]["status"]
    assert response.json() == case["problem"]


async def test_a_read_whose_run_fails_answers_read_failed(setup: Setup) -> None:
    setup.fake.script_scratch(
        setup.kit.notebook_id,
        outcome=protocol.ExecutionFailedOutcome(
            error=protocol.Error(
                kind="exception",
                message="ZeroDivisionError: division by zero",
                name="ZeroDivisionError",
                range=None,
                related=(),
                severity="error",
                source="marimo",
                traceback=None,
            )
        ),
    )

    response = await _read_through_client(setup, "application/json")

    assert response.status_code == 500
    assert response.json() == {
        "type": "urn:marimo-studio:problem:read-failed",
        "title": "Read failed",
        "status": 500,
        "detail": "The host could not execute the value read.",
    }


@pytest.mark.parametrize("observer", ["host", "report"])
async def test_reads_publish_nothing_on_another_client_s_stream(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path, observer: str
) -> None:
    # A record every client receives as the host sent it.
    marker = b'{"document":{"notebook_id":"marker","order":[]}}'
    base = API if observer == "host" else f"/{observer}{API}"
    headers = BEARER if observer == "host" else PAGE
    gateway = gateway_for(setup, views, tmp_path)
    async with (
        browser(gateway) as http,
        client_for(gateway, port=PORT) as (host, _),
        (host if observer == "host" else http).stream(
            "GET", f"{base}/notebooks/{setup.kit.notebook_id}/events", headers=headers
        ) as stream,
    ):
        events = frames(stream)
        await until_ready(events)
        declared = await http.get(
            setup.value_path("metrics.total", "report"), headers=PAGE
        )
        chart = value_of(
            await host.get(
                setup.value_path("chart"),
                headers=BEARER,
                params={"accept": "image/png"},
            )
        )
        assert isinstance(chart.value, protocol.ValueHandle)
        fetched = await host.get(setup.media_path(chart.value.media_id), headers=BEARER)
        setup.fake.publish(setup.kit.notebook_id, "document", marker)
        after = await anext(events)

    assert (declared.status_code, fetched.status_code) == (200, 200)
    assert after.data == marker


# Media


async def read_chart(
    http: httpx.AsyncClient,
    setup: Setup,
    view: str | None = None,
    headers: dict[str, str] = BEARER,
) -> protocol.ValueHandle:
    response = await http.get(
        setup.value_path("chart", view), headers=headers, params={"accept": "image/png"}
    )
    handle = value_of(response).value
    assert isinstance(handle, protocol.ValueHandle)
    return handle


async def test_a_handle_serves_the_value_s_bytes(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        handle = await read_chart(http, setup)
        first = await http.get(setup.media_path(handle.media_id), headers=BEARER)
        again = await http.get(setup.media_path(handle.media_id), headers=BEARER)

    expected = b"\x89PNG" + bytes(range(256))
    assert (handle.mimetype, handle.size) == ("image/png", len(expected))
    assert first.status_code == 200
    assert first.headers["content-type"] == "image/png"
    assert int(first.headers["content-length"]) == len(expected)
    assert first.content == expected
    assert again.content == expected


async def test_a_figure_s_handle_gives_its_display_size(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    figure = (
        "import matplotlib\n"
        "from matplotlib.figure import Figure\n"
        "matplotlib.use('Agg')\n"
        "figure = Figure(figsize=(3, 2))\n"
        "figure.subplots().plot([1, 2])",
        ("figure",),
    )
    setup.kit = setup.reader.run([figure], setup.kit.notebook_id)
    setup.fake.bind(setup.kit.notebook_id, setup.kit.variables["figure"])
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        response = await http.get(
            setup.value_path("figure"), headers=BEARER, params={"accept": "image/png"}
        )
        handle = value_of(response).value
        assert isinstance(handle, protocol.ValueHandle)
        png = (
            await http.get(setup.media_path(handle.media_id), headers=BEARER)
        ).content

    assert isinstance(handle.metadata, protocol.MediaMetadata)
    pixels = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    shown = handle.metadata.width, handle.metadata.height
    # The PNG has twice the pixels of its display size, which rounds.
    assert all(
        abs(2 * css - pixel) <= 1 for css, pixel in zip(shown, pixels, strict=True)
    )


async def test_a_handle_is_served_only_on_the_surface_that_read_it(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    gateway = gateway_for(setup, views, tmp_path)
    async with browser(gateway) as http, client_for(gateway, port=PORT) as (bearer, _):
        handle = await read_chart(http, setup, "report", PAGE)
        own = await http.get(setup.media_path(handle.media_id, "report"), headers=PAGE)
        host = await bearer.get(setup.media_path(handle.media_id), headers=BEARER)

    assert own.status_code == 200
    assert isinstance(problem_of(host), protocol.NotFoundProblem)


async def test_a_handle_ends_with_its_revision(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        handle = await read_chart(http, setup)
        setup.rebind("chart")
        stale = await http.get(setup.media_path(handle.media_id), headers=BEARER)
        renewed = await read_chart(http, setup)
        current = await http.get(setup.media_path(renewed.media_id), headers=BEARER)

    assert isinstance(problem_of(stale), protocol.NotFoundProblem)
    assert renewed.media_id != handle.media_id
    assert current.status_code == 200


async def test_an_unknown_handle_is_not_found(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        response = await http.get(setup.media_path("m-unknown"), headers=BEARER)

    assert isinstance(problem_of(response), protocol.NotFoundProblem)


# Output files


async def test_a_view_serves_an_output_file_of_the_length_its_name_gives(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    setup.fake.output_files["5-chart.png"] = ("image/png", b"\x89PNGx")
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.get("/report/@file/5-chart.png", headers=PAGE)
        head = await http.head("/report/@file/5-chart.png", headers=PAGE)

    assert response.status_code == head.status_code == 200
    assert (
        response.headers["content-type"] == head.headers["content-type"] == "image/png"
    )
    assert response.headers["content-length"] == head.headers["content-length"] == "5"
    assert response.content == b"\x89PNGx"
    assert head.content == b""


async def test_an_oversized_notebook_file_reports_the_read_limit(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media_routes, "FILE_LIMIT", 4)
    setup.fake.public_files[(setup.kit.notebook_id, "public/style.css")] = (
        "text/css",
        b"body {}",
    )
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.get("/report/public/style.css", headers=PAGE)

    assert response.status_code == 413
    assert response.json()["detail"] == "Notebook files must be at most 4 bytes"


async def test_unknown_output_files_return_not_found(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.get("/report/@file/5-chart.png", headers=PAGE)

    assert response.status_code == 404


async def test_a_view_serves_a_zero_byte_output_file(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    setup.fake.output_files["0-empty.txt"] = ("text/plain; charset=utf-8", b"")
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.get("/report/@file/0-empty.txt", headers=PAGE)

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers["content-length"] == "0"
    assert response.content == b""


async def test_output_files_are_served_below_views_only(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    setup.fake.output_files["5-chart.png"] = ("image/png", b"\x89PNGx")
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        session = await http.get("/@file/5-chart.png", headers=PAGE)
        bearer = await http.get("/@file/5-chart.png", headers=BEARER)

    assert (session.status_code, bearer.status_code) == (404, 404)
