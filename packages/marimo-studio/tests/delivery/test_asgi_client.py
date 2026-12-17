"""An httpx client that drives an ASGI application in process."""

from __future__ import annotations

from pathlib import Path

import anyio
import pytest
from marimo_export.host import HostClient

from marimo_studio._delivery.asgi_client import StreamingASGI
from marimo_studio._gateway.app import Gateway
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.grant import Grant

from ..upstream.support import FakeHost

pytestmark = pytest.mark.anyio

PORT = 49231
TOKEN = "asgi-client-token"


async def test_a_host_client_reads_ready_from_an_open_event_stream(
    tmp_path: Path,
) -> None:
    async with FakeHost(tmp_path) as upstream:
        notebook_id = upstream.add_notebook("small.py", ("answer",))
        gateway = Gateway(
            upstream,
            offered=upstream.project.operations,
            capabilities=(),
            grant=Grant(serves(())),
            token=TOKEN,
            port=PORT,
        )
        async with anyio.create_task_group() as tasks:
            transport = StreamingASGI(gateway, tasks, client=("127.0.0.1", 50000))
            async with HostClient(
                f"http://127.0.0.1:{PORT}/api/marimo/v1", TOKEN, transport=transport
            ) as client:
                # The gateway keeps the stream open after `ready`, so a
                # transport that waits for the application to finish never
                # returns the snapshot.
                with anyio.fail_after(10):
                    snapshot = await client.snapshot(notebook_id)
                assert snapshot[-1].kind == "ready"
                assert any(event.kind == "notebook" for event in snapshot)
            tasks.cancel_scope.cancel()
