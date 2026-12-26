"""`EditorStudio`: Studio inside one marimo server.

marimo writes a discovery record for its host shortly after its server
starts. `EditorStudio` waits for the record of its own process, then
composes Studio for each notebook a page of marimo's editor asks for. A
page asks with a page key that `issue` drew for it when marimo served the
page, and `exchange` answers that key with where Studio stands for the
page's notebook: `Opening`, `Opened` with a link that opens the Studio shell,
`Unavailable` with the reason, or `Absent` for a page that shows no
notebook, such as the file list of a folder. An exchange that answers
`Opened` or `Absent` spends the key.
"""

from __future__ import annotations

import secrets
from collections import OrderedDict
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

import anyio
import msgspec
from marimo_export.host import HostRecord

from marimo_studio._composition import Attached
from marimo_studio._gateway.mounted import Mounted
from marimo_studio._marimo_server.registry import (
    Closed,
    Compositions,
    Ending,
    Failed,
    Ready,
    Starting,
)

RECORD_DEADLINE = 30.0
"""Seconds Studio waits for marimo's record of this server."""
RECORD_POLL = 0.1
PAGE_LIMIT = 64
"""Page keys kept unspent. Drawing one more forgets the oldest."""


class Opening(msgspec.Struct, frozen=True, tag="starting", tag_field="state"):
    """Studio is starting for the page's notebook."""


class Opened(msgspec.Struct, frozen=True, tag="ready", tag_field="state"):
    """`shell` opens the Studio shell: once, on a loopback origin, or
    relative to the exchange's URL on marimo's origin."""

    shell: str


class Unavailable(msgspec.Struct, frozen=True, tag="failed", tag_field="state"):
    """Studio cannot open the page's notebook, and `message` says why."""

    message: str


class Absent(msgspec.Struct, frozen=True, tag="absent", tag_field="state"):
    """The page shows no notebook."""


Answer: TypeAlias = Opening | Opened | Unavailable | Absent


@dataclass(frozen=True)
class Found:
    record: HostRecord


@dataclass(frozen=True)
class Missing:
    message: str


@dataclass
class _Page:
    """A page of marimo's editor: its `file` query value, and the notebook
    it shows once resolved."""

    file: str | None
    notebook: Path | None = None


Compose: TypeAlias = Callable[[HostRecord, Path], AbstractAsyncContextManager[Attached]]
Resolve: TypeAlias = Callable[[HostRecord, str | None], Awaitable[Path | None]]


class EditorStudio:
    """Studio for the notebooks of the marimo server in this process.

    `find` reads this process's host record, None until marimo writes it,
    and is asked every `poll` seconds for `deadline` seconds. `resolve`
    names the notebook a page's `file` query value shows. `compose` serves
    Studio for one notebook. `report` receives a message for each failure,
    once.

    Owner: Studio's lifespan in marimo's server. Leaving closes every
    composition and stops waiting for the record. `issue` answers None once
    leaving has begun.
    """

    def __init__(
        self,
        *,
        find: Callable[[], Awaitable[HostRecord | None]],
        resolve: Resolve,
        compose: Compose,
        report: Callable[[str], None],
        deadline: float = RECORD_DEADLINE,
        poll: float = RECORD_POLL,
    ) -> None:
        self._find = find
        self._resolve = resolve
        self._compose = compose
        self._report = report
        self._deadline = deadline
        self._poll = poll
        self._host: Found | Missing | None = None
        self._found = anyio.Event()
        self._pages: OrderedDict[str, _Page] = OrderedDict()
        self._compositions: Compositions[Path, Attached] = Compositions(
            self._composed, report=self._failed
        )
        self._closing = False
        self._stack = AsyncExitStack()

    async def __aenter__(self) -> EditorStudio:
        tasks = await self._stack.enter_async_context(anyio.create_task_group())
        self._stack.callback(tasks.cancel_scope.cancel)
        await self._stack.enter_async_context(self._compositions)
        tasks.start_soon(self._wait_for_record)
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self._closing = True
        await self._stack.aclose()

    def issue(self, file: str | None) -> str | None:
        """Draw the key of a page whose `file` query value is `file`, or
        None when Studio is stopping."""
        if self._closing:
            return None
        key = secrets.token_urlsafe(32)
        self._pages[key] = _Page(file)
        while len(self._pages) > PAGE_LIMIT:
            self._pages.popitem(last=False)
        return key

    def mounted(self, below: str) -> Mounted | None:
        """The Studio served on marimo's origin whose token `below`, a raw
        path below `/_studio/`, names, or None when no Studio that serves
        now holds it."""
        for attached in self._compositions.ready():
            if attached.mounted is not None and attached.mounted.serves(below):
                return attached.mounted
        return None

    async def exchange(self, key: str, at: str, wait: float) -> Answer | None:
        """Where Studio stands for the notebook of the page with `key`, or
        None for a key never drawn or already spent. A ready Studio answers
        a shell link at loopback name `at`. A Studio that stopped by itself
        opens again. The answer waits up to `wait` seconds for Studio to
        leave `Opening`."""
        page = self._pages.get(key)
        if page is None:
            return None
        with anyio.move_on_after(wait):
            await self._found.wait()
        host = self._host
        if host is None:
            return Opening()
        if isinstance(host, Missing):
            return Unavailable(host.message)
        if page.notebook is None:
            try:
                page.notebook = await self._resolve(host.record, page.file)
            except Exception as error:
                return Unavailable(f"Studio could not read marimo's notebooks: {error}")
            # A concurrent exchange of the same key may have spent it during
            # an await, so only the exchange that pops the page answers.
            if page.notebook is None:
                return Absent() if self._pages.pop(key, None) else None
        phase = self._compositions.request(page.notebook)
        if isinstance(phase, (Starting, Ending)):
            with anyio.move_on_after(wait):
                phase = await self._compositions.settled(page.notebook)
        if isinstance(phase, Ready):
            return (
                Opened(phase.value.launch(at)) if self._pages.pop(key, None) else None
            )
        if isinstance(phase, Failed):
            return Unavailable(phase.message)
        if isinstance(phase, Closed):
            return Unavailable("Studio stopped with marimo's server")
        return Opening()

    async def _wait_for_record(self) -> None:
        host: Found | Missing = Missing(
            "marimo published no host record for this server, so Studio "
            "cannot reach its notebooks"
        )
        try:
            with anyio.move_on_after(self._deadline):
                while (record := await self._find()) is None:
                    await anyio.sleep(self._poll)
                host = Found(record)
        except Exception as error:
            host = Missing(f"Studio could not read marimo's host record: {error}")
        self._host = host
        if isinstance(host, Missing):
            self._report(host.message)
        self._found.set()

    @asynccontextmanager
    async def _composed(self, notebook: Path) -> AsyncGenerator[Attached]:
        assert isinstance(self._host, Found)
        async with self._compose(self._host.record, notebook) as attached:
            yield attached

    def _failed(self, notebook: Path, message: str) -> None:
        self._report(f"Studio could not serve {notebook.name}: {message}")
