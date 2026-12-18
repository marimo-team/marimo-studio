"""Run the upstream contract kit on `FakeHost`, and check its scripting."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import msgspec
import pytest

from marimo_studio._host.errors import Rejected
from marimo_studio._host.keys import new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Forward, UpstreamHost

from ..upstream.support import (
    Credentials,
    FakeHost,
    UpstreamHostContract,
    until_ready,
)


class TestFakeHost(UpstreamHostContract):
    @pytest.fixture
    def notebook(self, tmp_path: Path) -> Path:
        return tmp_path / "small.py"

    @pytest.fixture
    async def upstream(self, notebook: Path) -> AsyncIterator[UpstreamHost]:
        async with FakeHost(notebook.parent) as host:
            host.add_notebook(notebook.name, ("answer",))
            yield host


@pytest.fixture
def fake(tmp_path: Path) -> FakeHost:
    return FakeHost(tmp_path, credentials=Credentials.EDITOR)


@pytest.mark.anyio
async def test_a_published_event_reaches_open_streams(fake: FakeHost) -> None:
    notebook_id = fake.add_notebook("small.py", ("answer",))

    async with fake.events(notebook_id, kinds=("marimo",)) as frames:
        await until_ready(frames)
        sent = fake.publish(notebook_id, "marimo", b'{"op": "completed-run"}')
        received = await frames.__anext__()

    assert received == sent
    assert received.id


@pytest.mark.anyio
async def test_a_scripted_rejection_answers_the_next_call(fake: FakeHost) -> None:
    notebook_id = fake.add_notebook("small.py", ("answer",))
    fake.reject("runtime.start", protocol.ForbiddenProblem(detail="read only"))

    with pytest.raises(Rejected) as rejected:
        await fake.start_runtime(notebook_id, protocol.StartRuntimeRequest(), new_key())
    runtime = (
        await fake.start_runtime(notebook_id, protocol.StartRuntimeRequest(), new_key())
    ).runtime

    assert isinstance(rejected.value.problem, protocol.ForbiddenProblem)
    assert runtime.notebook_id == notebook_id


@pytest.mark.anyio
async def test_a_scripted_reply_answers_forwarded_requests(fake: FakeHost) -> None:
    fake.reply("POST", "/notebooks/nb/save", 200, b'{"saved": true}')
    request = Forward("POST", "/notebooks/nb/save", body=b"{}")

    async with fake.forward(request) as reply:
        body = b"".join([chunk async for chunk in reply.body])

    assert (reply.status, body) == (200, b'{"saved": true}')
    assert fake.forwarded == [request]


@pytest.mark.anyio
async def test_a_run_reports_each_state_on_the_stream(fake: FakeHost) -> None:
    notebook_id = fake.add_notebook("small.py", ("answer",))
    await fake.start_runtime(notebook_id, protocol.StartRuntimeRequest(), new_key())
    key = new_key()

    async with fake.events(notebook_id, kinds=("run",)) as frames:
        await until_ready(frames)
        await fake.execute(notebook_id, protocol.ExecuteRequest(code="1"), key)
        messages = [
            msgspec.json.decode(
                (await frames.__anext__()).data, type=protocol.RunMessage
            )
            for _ in range(3)
        ]

    assert [message.run.state.__class__ for message in messages] == [
        protocol.RunQueued,
        protocol.RunRunning,
        protocol.RunCompleted,
    ]
    assert {message.request_id for message in messages} == {key}
