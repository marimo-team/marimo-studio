"""Inspect the notebooks of a workspace and the running ones it could add."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import anyio
import msgspec

from marimo_studio._host import operations
from marimo_studio._host.errors import Conflict, HostError
from marimo_studio._host.keys import new_shared_key
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._protocol import protocol, workspace
from marimo_studio._upstream.discovery import Listing, Locator, names, select
from marimo_studio._upstream.inventory import inventory
from marimo_studio._upstream.port import (
    SelectionError,
    Snapshot,
    Target,
    UpstreamHost,
)

Connection = tuple[UpstreamHost, protocol.NotebookId]


@dataclass(frozen=True)
class Input:
    """A notebook of the workspace, by its `name` there. `reference` finds it
    among the running hosts, `path` is its file, and `views` read it. `active`
    is the connection Studio holds to it, which it reads whatever discovery
    finds. `running` tells that Studio is running it on a host it started, and
    `limits` what pages cannot do with it because of its host. `here` marks the
    notebook whose editor frames the shell."""

    name: str | None
    reference: Path | NotebookRef | None
    path: Path | None = None
    views: tuple[str, ...] = ()
    active: Connection | None = None
    running: bool = False
    limits: str | None = None
    here: bool = False


def _running(
    target: Target, locator: Locator, folder: Path
) -> workspace.RunningNotebook:
    return workspace.RunningNotebook(
        attach=str(target.ref),
        name=target.name,
        path=str(target.path) if target.path else None,
        saved=target.ref.host is not None
        or (target.path is not None and target.path.is_relative_to(folder)),
    )


def _find(source: Input, listed: Listing) -> Target | None:
    return (
        None
        if source.reference is None
        else select(listed, source.reference, file=source.path)
    )


def _is_named(reference: Path | NotebookRef | None) -> bool:
    """Whether the workspace names the host of `reference`."""
    return isinstance(reference, NotebookRef) and reference.host is not None


Results = Literal["none", "running", "live", "saved"]


def _results(snapshot: Snapshot) -> Results:
    if snapshot.has_live_results:
        return "live"
    if snapshot.busy:
        return "running"
    return "saved" if snapshot.has_results else "none"


Editor = Literal["here", "open", "closed", "unavailable"]


def _editor(
    snapshot: Snapshot, notebook_id: protocol.NotebookId, *, named: bool
) -> Editor:
    """Where the editor is for the notebook. A marimo on this machine shows a
    notebook that has a file. A `named` host may keep its notebooks elsewhere."""
    if snapshot.in_editor:
        return "open"
    shows = any(
        message.notebook.id == notebook_id
        and (named or message.notebook.path is not None)
        and operations.NOTEBOOK_OPEN in message.notebook.operations
        for message in snapshot.messages("notebook", protocol.NotebookMessage)
    )
    return "closed" if shows else "unavailable"


async def open_source(source: Input, locator: Locator) -> str | None:
    """Ask the host of `source` to show its notebook in its editor. Returns the
    page for the author to open, or None when the host opened it for them.

    Raises `Conflict` when no host, or more than one, serves the notebook, and
    what the host refuses.
    """
    if source.active is not None:
        host, notebook_id = source.active
        shown = await host.open_notebook(notebook_id, new_shared_key())
        return locator.page(source.reference, shown)
    if source.reference is None:
        raise Conflict("This notebook is not running.")
    try:
        async with locator.locate(source.reference, file=source.path) as found:
            if found is None:
                raise Conflict("This notebook is not running.")
            shown = await found.host.open_notebook(found.notebook, new_shared_key())
            return locator.page(source.reference, shown)
    except SelectionError as error:
        raise Conflict(str(error)) from error


async def inspect_sources(
    inputs: Sequence[Input],
    locator: Locator,
    folder: Path,
    *,
    snippets: Sequence[workspace.Snippets] = (),
) -> workspace.SourceList:
    """The results each input has, the other running notebooks a workspace in
    `folder` could add, and the `snippets` that show a result. It reads
    snapshots and runs nothing."""
    async with locator.probe() as (listed, hosts):
        records: dict[str | None, workspace.NotebookSource] = {}
        used: set[Target] = set()

        async def read(source: Input) -> None:
            selected = None
            status: Literal["connected", "offline", "ambiguous", "unavailable"] = (
                "offline"
            )
            items: tuple[workspace.SourceItem, ...] = ()
            results: Results = "running" if source.running else "none"
            editor: Editor = "here" if source.here else "unavailable"
            reason = None
            try:
                selected = await anyio.to_thread.run_sync(_find, source, listed)
            except SelectionError as error:
                assert source.reference is not None
                if error.choices:
                    status = "ambiguous"
                elif _is_named(source.reference) or any(
                    names(source.reference, target) for target in listed.targets
                ):
                    reason = str(error)
            connection = source.active
            if selected is not None:
                used.add(selected)
                if connection is None:
                    connection = (
                        hosts[selected.host_id][0],
                        protocol.NotebookId(selected.ref.notebook_id),
                    )
            if connection is not None:
                try:
                    with anyio.fail_after(5):
                        snapshot = await connection[0].notebook(connection[1])
                    rows = inventory(snapshot, connection[1])
                    items = msgspec.convert(rows, type=tuple[workspace.SourceItem, ...])
                    if not source.running:
                        results = _results(snapshot)
                    if not source.here:
                        editor = _editor(
                            snapshot, connection[1], named=_is_named(source.reference)
                        )
                    status, reason = "connected", None
                except (HostError, TimeoutError, msgspec.DecodeError, OSError) as error:
                    status = "unavailable"
                    reason = locator.refusal(source.reference, error)
            records[source.name] = workspace.NotebookSource(
                name=source.name,
                path=str(source.path) if source.path else None,
                views=source.views,
                items=items,
                editor=editor,
                running=_running(selected, locator, folder) if selected else None,
                status=status,
                results=results,
                reason=reason,
                limits=source.limits,
            )

        async with anyio.create_task_group() as tasks:
            for source in inputs:
                tasks.start_soon(read, source)
        return workspace.SourceList(
            sources=tuple(records[source.name] for source in inputs),
            snippets=tuple(snippets),
            available=tuple(
                _running(target, locator, folder)
                for target in listed.targets
                if not target.relayed and target not in used
            ),
            unanswered=tuple(
                workspace.UnansweredHost(name=name, reason=reason)
                for name in locator.hosts
                if (reason := listed.refusal(name)) is not None
            ),
        )
