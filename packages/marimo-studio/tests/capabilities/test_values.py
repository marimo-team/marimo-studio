"""The values contract kit on the fake reader and on the host client in front
of a Studio gateway."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest
from marimo_export import ReadSpec, Transform
from marimo_export.host import HostClient

from marimo_studio._capabilities.media.held import HeldMedia
from marimo_studio._capabilities.values.client import ClientValueReader
from marimo_studio._capabilities.values.port import ValueReader
from marimo_studio._capabilities.values.routes import routes
from marimo_studio._delivery.asgi_client import client_for
from marimo_studio._gateway.app import Gateway
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.adapter import StudioAdapter
from marimo_studio._host.capability import Capability
from marimo_studio._host.errors import (
    NoRuntime,
    NotFound,
    Rejected,
    Unsupported,
    ValueProblem,
)
from marimo_studio._host.grant import Grant
from marimo_studio._host.values import Declared, Values
from marimo_studio._upstream.marimo import MarimoHost

from ..capabilities.values_support import (
    KIT_CELLS,
    FakeValueReader,
    Kit,
    TransformContract,
    ValueReaderContract,
)
from ..upstream.support import FakeHost

PORT = 49241
TOKEN = "values-test-token"


class TestFakeValueReader(TransformContract):
    @pytest.fixture
    def fake(self) -> FakeValueReader:
        return FakeValueReader()

    @pytest.fixture
    def kit(self, fake: FakeValueReader) -> Kit:
        return fake.run(KIT_CELLS)

    @pytest.fixture
    async def reader(self, fake: FakeValueReader) -> AsyncIterator[ValueReader]:
        yield fake


@pytest.fixture
def fake() -> FakeValueReader:
    return FakeValueReader()


@pytest.fixture
async def upstream(tmp_path: Path) -> AsyncIterator[FakeHost]:
    async with FakeHost(tmp_path) as upstream:
        yield upstream


def hosted_kit(fake: FakeValueReader, upstream: FakeHost) -> Kit:
    """The kit's notebook on `upstream`, whose snapshot binds its variables."""
    kit = fake.run(KIT_CELLS, upstream.add_notebook("values.py", ()))
    for variable in kit.variables.values():
        upstream.bind(kit.notebook_id, variable)
    return kit


@pytest.fixture
async def through_gateway(
    fake: FakeValueReader, upstream: FakeHost
) -> AsyncIterator[ValueReader]:
    """A client reading through a gateway in front of the fake reader, whose
    host surface reads any selector."""
    values = Capability(routes(fake, HeldMedia()))
    gateway = Gateway(
        upstream,
        offered=upstream.project.operations,
        capabilities=[values],
        grant=Grant(serves(values.operations), Values(any_selector=True)),
        token=TOKEN,
        port=PORT,
    )
    async with (
        client_for(gateway, port=PORT) as (_, transport),
        MarimoHost.connect(
            f"http://127.0.0.1:{PORT}/api/marimo/v1", TOKEN, transport=transport
        ) as host,
    ):
        yield ClientValueReader(host.client)


class TestClientValueReaderThroughStudio(ValueReaderContract):
    """The host client in front of a host that serves `studio.value.read`
    itself: it reads each value by the selector its variable and pointer
    spell."""

    @pytest.fixture
    def kit(self, fake: FakeValueReader, upstream: FakeHost) -> Kit:
        return hosted_kit(fake, upstream)

    @pytest.fixture
    async def reader(self, through_gateway: ValueReader) -> AsyncIterator[ValueReader]:
        yield through_gateway


@pytest.mark.anyio
async def test_a_studio_host_runs_no_transform_a_client_sends(
    fake: FakeValueReader, upstream: FakeHost, through_gateway: ValueReader
) -> None:
    kit = hosted_kit(fake, upstream)

    with pytest.raises(Unsupported):
        await through_gateway.read(
            kit.notebook_id,
            ReadSpec("metrics", "/rows", Transform("lambda rows: sum(rows)")),
        )
    assert fake.reads == []


@pytest.mark.anyio
async def test_a_pointer_past_the_selector_index_range_reads_as_a_key(
    fake: FakeValueReader, upstream: FakeHost, through_gateway: ValueReader
) -> None:
    kit = hosted_kit(fake, upstream)

    with pytest.raises(NotFound):
        await through_gateway.read(
            kit.notebook_id, ReadSpec("metrics", "/999999999999999999")
        )
    assert [spec.pointer for _, spec, _ in fake.reads] == ["/999999999999999999"]


@pytest.mark.anyio
async def test_a_studio_host_s_not_acceptable_answer_keeps_the_types_it_has(
    fake: FakeValueReader, upstream: FakeHost
) -> None:
    kit = hosted_kit(fake, upstream)
    totals = ReadSpec("metrics", "/total", accept=("application/json",))
    values = Capability(routes(fake, HeldMedia()))
    gateway = Gateway(
        upstream,
        offered=upstream.project.operations,
        capabilities=[values],
        grant=Grant(
            serves(values.operations),
            Values({"totals": Declared(totals, fixed_accept=True)}),
        ),
        token=TOKEN,
        port=PORT,
    )
    async with (
        client_for(gateway, port=PORT) as (_, transport),
        HostClient(
            f"http://127.0.0.1:{PORT}/api/marimo/v1",
            TOKEN,
            transport=transport,
            adapters=(
                StudioAdapter(
                    Values({"totals": Declared(replace(totals, accept=("text/csv",)))})
                ),
            ),
        ) as client,
    ):
        with pytest.raises(Rejected) as raised:
            await ClientValueReader(client).read(
                kit.notebook_id, replace(totals, accept=("text/csv",))
            )

    problem = raised.value.problem
    assert isinstance(problem, ValueProblem)
    assert (problem.type, problem.status) == (
        "urn:marimo-studio:problem:not-acceptable",
        406,
    )
    assert problem.available == ("application/json",)
    assert fake.reads == []


@pytest.mark.anyio
async def test_a_stopped_runtime_has_no_values() -> None:
    fake = FakeValueReader()
    kit = fake.run(KIT_CELLS)
    fake.stop(kit.notebook_id)

    with pytest.raises(NoRuntime):
        await fake.read(kit.notebook_id, ReadSpec("metrics"))


def test_a_rebinding_gives_the_name_a_new_item() -> None:
    fake = FakeValueReader()
    first = fake.run(KIT_CELLS).variables["metrics"]
    second = fake.run((("metrics = 1", ("metrics",)),)).variables["metrics"]

    assert second.id != first.id
    assert second.revision != first.revision
