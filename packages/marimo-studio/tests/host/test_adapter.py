"""`StudioAdapter` claims value reads and widget writes on hosts that serve
Studio's operations, and keeps a denied operation denied instead of letting
marimo's native drivers serve it. `StudioValueReader` reads by name."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

import pytest
from marimo_export import ReadSpec, Rules, StateSpace, Transform
from marimo_export.host import (
    HostCapabilities,
    HostClient,
    HostError,
    HostEvent,
    Revision,
)
from marimo_export.host.experimental import (
    DeniedDriver,
    MarimoWidgetDriver,
    PythonScratchValueReader,
    require_driver,
    resolve_drivers,
)
from marimo_export.recorder import record
from marimo_export.values import Size

from marimo_studio._host import operations
from marimo_studio._host.adapter import (
    StudioAdapter,
    StudioValueReader,
    StudioWidgetChannel,
)
from marimo_studio._host.values import Declared, Values

pytestmark = pytest.mark.anyio

NOTEBOOK = "nb-1"
NATIVE = frozenset({"runtime.execute", "notebook.edit"})
STUDIO = frozenset(
    {operations.VALUE_READ, operations.WIDGET_READ, operations.WIDGET_SEND}
)
CATALOG = (HostEvent("notebook", {"notebook": {"id": NOTEBOOK, "path": "report.py"}}),)


async def drivers_for(
    monkeypatch: pytest.MonkeyPatch,
    *,
    offered: Collection[str],
    permitted: Collection[str],
    name: str | None = "marimo",
    version: str | None = None,
):
    async def capabilities(client: HostClient, notebook_id: str) -> HostCapabilities:
        assert notebook_id == NOTEBOOK
        return HostCapabilities(frozenset(offered), frozenset(permitted))

    async def snapshot(client: HostClient, *_args: object, **_kwargs: object):
        return (HostEvent("runtime", {"runtime": {"marimo_version": version}}),)

    monkeypatch.setattr(HostClient, "capabilities", capabilities)
    monkeypatch.setattr(HostClient, "snapshot", snapshot)
    async with HostClient(
        "http://127.0.0.1:9/api/marimo/v1", "token", access_token="editor", name=name
    ) as client:
        return await resolve_drivers(
            client,
            NOTEBOOK,
            snapshot=CATALOG,
            adapters=(StudioAdapter(),),
            include_entry_points=False,
        )


async def test_engine_version_does_not_enable_python_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drivers = await drivers_for(
        monkeypatch, offered=NATIVE, permitted=NATIVE, name="mori-sql", version="v1.4.1"
    )
    with pytest.raises(HostError) as raised:
        require_driver(drivers.values, "read values")
    assert raised.value.code == "unsupported-operation"


async def test_a_host_without_a_record_reads_through_its_marimo_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drivers = await drivers_for(
        monkeypatch, offered=NATIVE, permitted=NATIVE, name=None, version="0.26.0"
    )

    assert isinstance(drivers.values, PythonScratchValueReader)


async def test_a_host_without_a_record_or_a_marimo_runtime_reads_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drivers = await drivers_for(
        monkeypatch, offered=NATIVE, permitted=NATIVE, name=None
    )

    assert drivers.values is None


async def test_permitted_studio_operations_bind_studio_drivers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drivers = await drivers_for(
        monkeypatch, offered=NATIVE | STUDIO, permitted=NATIVE | STUDIO
    )

    assert isinstance(drivers.values, StudioValueReader)
    assert isinstance(drivers.inputs, MarimoWidgetDriver)
    assert isinstance(drivers.inputs.channel, StudioWidgetChannel)


async def test_a_host_without_studio_operations_keeps_marimo_s_drivers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drivers = await drivers_for(monkeypatch, offered=NATIVE, permitted=NATIVE)

    assert isinstance(drivers.values, PythonScratchValueReader)
    assert isinstance(drivers.inputs, MarimoWidgetDriver)
    assert not isinstance(drivers.inputs.channel, StudioWidgetChannel)


async def test_a_host_discovery_does_not_name_marimo_binds_studio_s_drivers_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drivers = await drivers_for(
        monkeypatch, offered=NATIVE | STUDIO, permitted=NATIVE | STUDIO, name=None
    )

    assert isinstance(drivers.values, StudioValueReader)
    assert drivers.resources is None


@pytest.mark.parametrize(
    "denied",
    [{operations.VALUE_READ}, {operations.WIDGET_READ, operations.WIDGET_SEND}],
    ids=["value read", "widgets"],
)
async def test_a_denied_studio_operation_stays_denied(
    monkeypatch: pytest.MonkeyPatch, denied: set[str]
) -> None:
    drivers = await drivers_for(
        monkeypatch, offered=NATIVE | STUDIO, permitted=NATIVE | (STUDIO - denied)
    )

    with pytest.raises(HostError) as raised:
        if operations.VALUE_READ in denied:
            assert isinstance(drivers.values, DeniedDriver)
            await drivers.values.read(NOTEBOOK, "v-1")
        else:
            assert isinstance(drivers.inputs, DeniedDriver)
            await drivers.inputs.read_state(NOTEBOOK)
    assert (raised.value.code, raised.value.status) == ("forbidden", 403)


async def test_a_notebook_that_permits_widget_reads_alone_refuses_sends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drivers = await drivers_for(
        monkeypatch,
        offered=NATIVE | STUDIO,
        permitted=NATIVE | (STUDIO - {operations.WIDGET_SEND}),
    )

    assert isinstance(drivers.inputs, MarimoWidgetDriver)
    assert isinstance(drivers.inputs.channel, StudioWidgetChannel)
    with pytest.raises(HostError) as raised:
        await drivers.inputs.channel.send(
            NOTEBOOK, {"kind": "set_values", "values": {}}, key="k-1"
        )
    assert (raised.value.code, raised.value.status) == ("forbidden", 403)


async def test_only_offered_widget_send_names_widget_send_when_denied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drivers = await drivers_for(
        monkeypatch,
        offered=NATIVE | {operations.WIDGET_SEND},
        permitted=NATIVE,
    )

    assert isinstance(drivers.inputs, DeniedDriver)
    with pytest.raises(HostError, match="studio\\.widget\\.send") as raised:
        await drivers.inputs.read_state(NOTEBOOK)
    assert (raised.value.code, raised.value.status) == ("forbidden", 403)


@pytest.mark.parametrize(
    ("error", "expect_submitted"),
    [
        (HostError("forbidden", "Denied.", status=403), False),
        (HostError("conflict", "Conflict.", status=409), False),
        (HostError("closed", "Client closed."), False),
        (HostError("server-error", "Internal error.", status=500), True),
        (HostError("timeout", "Timed out."), True),
    ],
    ids=["403", "409", "closed", "500", "timeout"],
)
async def test_widget_channel_send_only_marks_submitted_when_outcome_is_not_refused(
    monkeypatch: pytest.MonkeyPatch, error: HostError, expect_submitted: bool
) -> None:
    async def fail_request(*_args: object, **_kwargs: object) -> object:
        raise error

    async with HostClient(
        "http://127.0.0.1:9/api/marimo/v1", "token", access_token="editor"
    ) as client:
        monkeypatch.setattr(client, "request", fail_request)
        channel = StudioWidgetChannel(client, HostCapabilities(STUDIO, STUDIO))
        marked = False

        def on_submitted() -> None:
            nonlocal marked
            marked = True

        with pytest.raises(HostError):
            await channel.send(
                NOTEBOOK,
                {"kind": "set_values", "values": {"c-1": 1}},
                key="k-1",
                submitted=on_submitted,
            )
    assert marked is expect_submitted


@pytest.mark.parametrize(
    ("mimetype", "data", "max_bytes"),
    [
        ("text/plain", "12345", 4),
        ("application/json", '"éé"', 4),
    ],
    ids=["ascii-text", "utf8-json"],
)
async def test_value_reader_enforces_utf8_byte_limit_on_inline_text_media(
    monkeypatch: pytest.MonkeyPatch, mimetype: str, data: str, max_bytes: int
) -> None:
    async def fake_request(*_args: object, **_kwargs: object) -> object:
        return {
            "variable_id": "v-1",
            "revision": {"execution_id": "e-1", "update": 0},
            "accepted": mimetype,
            "value": {
                "kind": "media",
                "media": {"mimetype": mimetype, "data": data},
            },
        }

    async with HostClient(
        "http://127.0.0.1:9/api/marimo/v1", "token", access_token="editor"
    ) as client:
        monkeypatch.setattr(client, "request", fake_request)
        reader = StudioValueReader(client)
        with pytest.raises(HostError) as raised:
            await reader.read(
                NOTEBOOK, "v-1", variable_name="metrics", max_bytes=max_bytes
            )
    assert raised.value.code == "too-large"


COUNTS = ReadSpec(
    "orders", "/rows", Transform("lambda rows: len(rows)"), ("application/json",)
)
RULES = Rules("def register(rules):\n    pass\n")
VIEW = Values({"order-counts": Declared(COUNTS)}, (RULES,))
"""A view that declares `order-counts` and reads with `RULES`."""


async def reads_through(
    monkeypatch: pytest.MonkeyPatch, reader_of, **read: object
) -> list[tuple[str, dict[str, str]]]:
    """The paths and query parameters a `StudioValueReader` requests for one read."""
    requested: list[tuple[str, dict[str, str]]] = []

    async def fake_request(
        _method: str, path: str, *, params: dict[str, str] | None = None, **_: object
    ) -> object:
        requested.append((path, dict(params or {})))
        accepted = (params or {}).get("accept", "*/*").split(",")[0]
        return {
            "variable_id": "v-1",
            "revision": {"execution_id": "e-1", "update": 0},
            "accepted": accepted,
            "value": {
                "kind": "media",
                "media": {
                    "mimetype": "text/plain" if accepted == "*/*" else accepted,
                    "data": "3" if accepted in {"*/*", "application/json"} else "AA==",
                },
            },
        }

    async with HostClient("http://127.0.0.1:9/api/marimo/v1", "token") as client:
        monkeypatch.setattr(client, "request", fake_request)
        await reader_of(client).read(NOTEBOOK, "v-1", **read)
    return requested


async def test_native_read_sends_the_observed_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    [(_, query)] = await reads_through(
        monkeypatch,
        StudioValueReader,
        variable_name="price",
        revision=Revision("e-1", 0),
    )
    assert query == {"execution_id": "e-1", "update": "0"}


async def test_a_value_reader_asks_for_a_declared_read_by_its_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested = await reads_through(
        monkeypatch,
        lambda client: StudioValueReader(client, VIEW),
        variable_name="orders",
        pointer="/rows",
        transform=COUNTS.transform,
        accept=("application/json",),
        rules=(RULES,),
    )

    assert requested == [
        (
            f"notebooks/{NOTEBOOK}/studio/values/order-counts",
            {"accept": "application/json"},
        )
    ]


@pytest.mark.parametrize(
    ("accept", "name"),
    [
        (
            ("application/vnd.apache.arrow.stream", "application/json"),
            "report.rows%5B0%5D%5B%22a%2Fb%22%5D",
        ),
        ((), "report.rows%5B0%5D%5B%22a%2Fb%22%5D%40display"),
        (("image/png",), "report.rows%5B0%5D%5B%22a%2Fb%22%5D%40image%2Fpng"),
    ],
    ids=["data", "display", "image"],
)
async def test_a_value_reader_asks_for_a_plain_read_by_its_host_name(
    monkeypatch: pytest.MonkeyPatch, accept: tuple[str, ...], name: str
) -> None:
    requested = await reads_through(
        monkeypatch,
        StudioValueReader,
        variable_name="report",
        pointer="/rows/0/a~1b",
        accept=accept,
    )

    assert [path for path, _query in requested] == [
        f"notebooks/{NOTEBOOK}/studio/values/{name}"
    ]


async def test_a_value_reader_runs_only_the_transforms_its_view_declares(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(HostError) as raised:
        await reads_through(
            monkeypatch,
            StudioValueReader,
            variable_name="orders",
            transform=Transform("lambda rows: rows"),
        )

    assert raised.value.code == "unsupported-operation"


async def test_a_recording_refuses_an_undeclared_transform_before_inputs_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    requested: list[tuple[str, str]] = []

    async def capabilities(client: HostClient, notebook_id: str) -> HostCapabilities:
        return HostCapabilities(NATIVE | STUDIO, NATIVE | STUDIO)

    async def snapshot(client: HostClient, *_args: object, **_kwargs: object):
        return CATALOG

    async def request(_client: HostClient, method: str, path: str, **_: object):
        requested.append((method, path))
        raise AssertionError(f"The recorder reached the host: {method} {path}")

    monkeypatch.setattr(HostClient, "capabilities", capabilities)
    monkeypatch.setattr(HostClient, "snapshot", snapshot)
    monkeypatch.setattr(HostClient, "request", request)
    undeclared = ReadSpec(
        "orders", "/rows", Transform("lambda rows: rows[:1]"), ("application/json",)
    )

    async with HostClient("http://127.0.0.1:9/api/marimo/v1", "token") as client:
        with pytest.raises(HostError) as raised:
            await record(
                client,
                NOTEBOOK,
                tmp_path / "recording",
                states=StateSpace(
                    default_state="three", states={"three": {"slider": 3}}
                ),
                reads={"order-counts": COUNTS, "first-order": undeclared},
                rules=(RULES,),
                adapters=(StudioAdapter(VIEW),),
                widgets=False,
            )

    assert raised.value.code == "unsupported-operation"
    assert "first-order" in str(raised.value)
    assert requested == []


@pytest.mark.parametrize(
    ("reads", "rules"),
    [
        ({"order-counts": COUNTS}, (Rules("def register(rules):\n    return\n"),)),
        ({"order-counts": COUNTS}, ()),
        ({"sized": ReadSpec("chart", size=Size(400, 300))}, (RULES,)),
    ],
    ids=["other rules", "no rules", "drawing size"],
)
def test_a_value_reader_refuses_reads_its_route_cannot_serve(
    reads: dict[str, ReadSpec], rules: tuple[Rules, ...]
) -> None:
    reader = StudioValueReader(
        HostClient("http://127.0.0.1:9/api/marimo/v1", "token"),
        Values(VIEW.declared, VIEW.rules, any_selector=True),
    )

    with pytest.raises(HostError) as raised:
        reader.check(reads, rules)

    assert raised.value.code == "unsupported-operation"


def test_a_value_reader_refuses_a_selector_its_grant_does_not_allow() -> None:
    reader = StudioValueReader(
        HostClient("http://127.0.0.1:9/api/marimo/v1", "token"), VIEW
    )

    with pytest.raises(HostError) as raised:
        reader.check({"total": ReadSpec("report", "/total")}, (RULES,))

    assert raised.value.code == "forbidden"
    assert "report.total" in str(raised.value)


def test_a_value_reader_serves_its_view_s_declared_reads_and_granted_selectors() -> (
    None
):
    reader = StudioValueReader(
        HostClient("http://127.0.0.1:9/api/marimo/v1", "token"),
        Values(VIEW.declared, VIEW.rules, any_selector=True),
    )

    reader.check(
        {
            "order-counts": COUNTS,
            "total": ReadSpec("report", "/total"),
            "far": ReadSpec("report", "/999999999999999999"),
        },
        (RULES,),
    )
