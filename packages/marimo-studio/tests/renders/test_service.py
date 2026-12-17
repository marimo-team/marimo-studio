"""`Renders` over the development loop: sessions follow the revision a view
serves, and a rebuilt template renders in the session of the new revision."""

from __future__ import annotations

import json
import threading
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import anyio
import pytest

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._protocol import workspace
from marimo_studio._providers.builtin.typst import provider
from marimo_studio._renders.service import Renders, Session
from marimo_studio._views.create import prepare_view
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace_api.development import Development

from ..capabilities.values_support import FakeValueReader
from ..upstream.support import FakeHost
from .support import DEADLINE, Notebook

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        not provider.availability().available,
        reason="marimo-studio[typst] is unavailable",
    ),
]

MAIN = """#import "marimo.typ": marimo_value
= {title}
Total: #marimo_value("report.total", default: 0)
"""


@dataclass(frozen=True)
class Served:
    development: Development
    renders: Renders
    notebook: Notebook
    main: Path


@pytest.fixture
async def served(notebook_path: Path, tmp_path: Path) -> AsyncIterator[Served]:
    prepare_view(notebook_path, "paper", starter="marimo-studio/typst:default")
    main = load_studio(notebook_path).views["paper"].root / "main.typ"
    main.write_text(MAIN.format(title="First"), encoding="utf-8")
    async with (
        Development(notebook_path) as development,
        FakeHost(tmp_path) as host,
    ):
        notebook = Notebook(host, FakeValueReader())
        async with Renders(
            host, notebook.reader, notebook.id, development, notebook_path
        ) as renders:
            await notebook.start()
            await notebook.produce(1)
            yield Served(development, renders, notebook, main)


async def ready(development: Development, session: Session) -> str:
    """The bundle id of the session's first ready render."""
    async with development.feed.subscribe(
        None, session.records, session.carries
    ) as subscription:
        frames = list(subscription.opening)
        with anyio.fail_after(DEADLINE):
            while True:
                for frame in frames:
                    lines = dict(
                        line.split(": ", 1)
                        for line in frame.decode().splitlines()
                        if line
                    )
                    if lines.get("event") != "render":
                        continue
                    render = json.loads(lines["data"])["render"]
                    if render["state"]["status"] == "ready":
                        return render["bundle"]["id"]
                frames = [await subscription.live.receive()]


async def rebuilt(development: Development, revision: str) -> None:
    """Refresh the development loop and wait until view `paper` serves a
    revision other than `revision`."""
    async with development.feed.subscribe(
        development.feed.position,
        list,
        lambda change: isinstance(change, workspace.View) and change.name == "paper",
    ) as subscription:
        await development.refresh()
        with anyio.fail_after(DEADLINE):
            while True:
                frame = await subscription.live.receive()
                data = json.loads(frame.decode().split("data: ", 1)[1])
                if data["view"]["revision"] not in (None, revision):
                    return


async def test_a_rebuilt_template_renders_in_the_session_of_the_new_revision(
    served: Served,
) -> None:
    async with served.renders.acquire("paper") as first:
        assert first is not None
        before = await ready(served.development, first)

        served.main.write_text(MAIN.format(title="Second"), encoding="utf-8")
        await rebuilt(served.development, first.revision)
        # The first session's watcher runs once every task waits again.
        await anyio.wait_all_tasks_blocked()
        assert first.scope.cancel_called

        async with served.renders.acquire("paper") as second:
            assert second is not None
            after = await ready(served.development, second)

    assert second.revision != first.revision
    assert after != before


async def test_pages_of_one_revision_share_its_session(served: Served) -> None:
    async with (
        served.renders.acquire("paper") as first,
        served.renders.acquire("paper") as second,
    ):
        assert first is second


async def test_a_view_without_renders_has_no_session(
    served: Served, notebook_path: Path
) -> None:
    async with served.renders.acquire("missing") as session:
        assert session is None


async def test_a_page_that_joins_as_the_last_page_leaves_gets_a_live_session(
    served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The joining page leases first, finds the session another page
    started, and releases its own lease while that page leaves."""
    leased = anyio.Event()
    joining = anyio.Event()
    releasing = threading.Event()
    left = threading.Event()
    lease = served.development.lease

    async def gated(name: str) -> ArtifactLease | None:
        held = await lease(name)
        if held is None or leased.is_set():
            return held
        leased.set()
        await joining.wait()
        close = held.close

        def slow_close() -> None:
            releasing.set()
            left.wait()
            close()

        monkeypatch.setattr(held, "close", slow_close)
        return held

    monkeypatch.setattr(served.development, "lease", gated)
    leave = anyio.Event()
    stopped: list[bool] = []

    async def first() -> None:
        async with served.renders.acquire("paper") as session:
            assert session is not None
            joining.set()
            await leave.wait()

    async def second() -> None:
        async with served.renders.acquire("paper") as session:
            assert session is not None
            stopped.append(session.scope.cancel_called)

    with anyio.fail_after(DEADLINE):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(second)
            await leased.wait()
            tasks.start_soon(first)
            await anyio.to_thread.run_sync(releasing.wait)
            leave.set()
            await anyio.wait_all_tasks_blocked()
            left.set()

    assert stopped == [False]
