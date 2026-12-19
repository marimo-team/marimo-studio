"""The development loop builds and serves a notebook's views as their
sources change.

The views are real Vanilla projects in a notebook's workspace. The tests
drive changes with `refresh`, as the watcher does after a write.
"""

from __future__ import annotations

import errno
import os
import sys
import threading
from collections.abc import AsyncIterator, Callable
from functools import partial
from pathlib import Path
from typing import Any

import anyio
import pytest

import marimo_studio._artifacts.publication as publication_module
from marimo_studio._artifacts.retention import (
    ArtifactLease,
    artifact_exclusion_guard,
)
from marimo_studio._filesystem.errors import ConcurrentChangeError
from marimo_studio._protocol import workspace
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._views.build import publish_view
from marimo_studio._views.create import prepare_view
from marimo_studio._views.publication_hold import (
    acquire_publication_hold,
    publication_hold_path,
)
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.project_manifest import CatalogProject
from marimo_studio._workspace_api import development as development_module
from marimo_studio._workspace_api import watcher as watcher_module
from marimo_studio._workspace_api.changes import ProjectWatchPlan
from marimo_studio._workspace_api.development import Development
from marimo_studio._workspace_api.port import Published
from marimo_studio._workspace_api.watcher import Watcher
from marimo_studio.view_providers import (
    BuildProfile,
    BuildRequest,
    BuildResult,
    InspectionRequest,
    ProjectInspection,
)

from ..app_helpers import created_one_view
from ..process_test_support import kill_survivors, wait_until_dead
from .support import Event, build_completed, opening, until

pytestmark = pytest.mark.anyio

BROKEN = '<script type="module" src="./missing.js"></script>'


def entry(notebook: Path, view: str = "dashboard") -> Path:
    return load_studio(notebook).views[view].root / "index.html"


def edit(path: Path, marker: str) -> None:
    path.write_text(
        path.read_text(encoding="utf-8").replace("</body>", f"{marker}</body>"),
        encoding="utf-8",
    )


@pytest.fixture
async def development(notebook_path: Path) -> AsyncIterator[Development]:
    created_one_view(notebook_path)
    async with Development(notebook_path) as development:
        yield development


async def test_entering_builds_and_serves_a_view_without_a_publication(
    development: Development,
) -> None:
    (view,) = development.views()
    (build,) = development.builds()

    served = development.served("dashboard")
    assert isinstance(served, Published)
    assert view.revision == served.artifact.artifact_revision
    assert isinstance(build.state, workspace.BuildCompleted)
    assert isinstance(build.state.outcome, workspace.BuildSucceeded)


async def test_a_changed_build_input_publishes_a_new_revision(
    development: Development, notebook_path: Path
) -> None:
    before = development.views()[0].revision
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        edit(entry(notebook_path), "<p>Revenue</p>")
        await development.refresh()
        events = await until(stream, build_completed("dashboard"))

    after = development.views()[0].revision
    assert after is not None and after != before
    assert [event.event for event in events] == [
        "document",
        "build.removed",
        "build",
        "view",
        "build",
    ]
    assert events[0].data["document"]["path"] == "index.html"
    assert events[3].data["view"]["revision"] == after
    assert events[4].data["build"]["state"]["outcome"] == {
        "kind": "succeeded",
        "revision": after,
    }


async def test_a_failed_build_keeps_the_last_revision_and_reports_why(
    development: Development, notebook_path: Path
) -> None:
    before = development.views()[0].revision
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        edit(entry(notebook_path), BROKEN)
        await development.refresh()
        events = await until(stream, build_completed("dashboard"))

    state = events[-1].data["build"]["state"]
    assert state["outcome"] == {"kind": "failed"}
    assert any(item["severity"] == "error" for item in state["diagnostics"])
    assert not any(event.event == "view" for event in events)
    assert development.views()[0].revision == before
    assert isinstance(development.served("dashboard"), Published)


async def test_undoing_a_broken_edit_clears_the_error(
    development: Development, notebook_path: Path
) -> None:
    path = entry(notebook_path)
    original = path.read_bytes()
    revision = development.views()[0].revision
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        edit(path, BROKEN)
        await development.refresh()
        failed = await until(stream, build_completed("dashboard"))
        assert failed[-1].data["build"]["state"]["outcome"]["kind"] == "failed"
        path.write_bytes(original)
        await development.refresh()
        restored = await until(stream, build_completed("dashboard"))
    assert restored[-1].data["build"]["state"]["outcome"] == {
        "kind": "succeeded",
        "revision": revision,
    }
    assert development.views()[0].revision == revision


async def test_a_new_states_file_builds_the_view_again(
    development: Development, notebook_path: Path
) -> None:
    states = entry(notebook_path).parent / "states.yaml"
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        states.write_text(
            "default_state: matrix-000000\nmatrix:\n  level: [1, 2]\n",
            encoding="utf-8",
        )
        await development.refresh()
        events = await until(stream, build_completed("dashboard"))

    assert events[-1].data["build"]["state"]["outcome"]["kind"] == "succeeded"


@pytest.mark.parametrize(
    ("plan", "message", "line"),
    [
        (
            "default_state: matrix-000000\nmatrix:\n  level: [1, 1]\n",
            "duplicate",
            1,
        ),
        (
            "default_state: alternative\nstates:\n  alternative: {level: 2}\n"
            "ordinary: [level]\n",
            "Replace ordinary overrides with marimo controls",
            4,
        ),
    ],
)
async def test_an_invalid_states_file_fails_the_build_where_it_is_wrong(
    development: Development,
    notebook_path: Path,
    plan: str,
    message: str,
    line: int,
) -> None:
    before = development.views()[0].revision
    states = entry(notebook_path).parent / "states.yaml"
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        states.write_text(plan, encoding="utf-8")
        await development.refresh()
        events = await until(stream, build_completed("dashboard"))

    state = events[-1].data["build"]["state"]
    assert state["outcome"] == {"kind": "failed"}
    (diagnostic,) = state["diagnostics"]
    assert diagnostic["code"] == "recorded-states-invalid"
    assert message in diagnostic["message"]
    assert diagnostic["source"] == {"path": "states.yaml", "line": line, "column": 1}
    assert development.views()[0].revision == before


async def test_changes_during_a_build_run_it_again_as_one_build(
    development: Development,
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    release = threading.Event()
    runs: list[int] = []
    build = development_module.build_view_project_sync

    def held(project: CatalogProject, *, profile: BuildProfile) -> ArtifactLease:
        runs.append(len(runs))
        started.set()
        assert release.wait(timeout=30)
        return build(project, profile=profile)

    monkeypatch.setattr(development_module, "build_view_project_sync", held)
    index = entry(notebook_path)
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        edit(index, "<p>one</p>")
        await development.refresh()
        assert await anyio.to_thread.run_sync(started.wait, 30)
        edit(index, "<p>two</p>")
        await development.refresh()
        edit(index, "<p>three</p>")
        await development.refresh()
        release.set()
        events = await until(stream, build_completed("dashboard"))

    builds = {event.data["build"]["id"] for event in events if event.event == "build"}
    assert len(runs) == 2
    assert len(builds) == 1
    assert "three" in await anyio.to_thread.run_sync(index.read_text)
    (completed,) = development.builds()
    assert isinstance(completed.state, workspace.BuildCompleted)
    assert isinstance(completed.state.outcome, workspace.BuildSucceeded)


def _served_text(development: Development) -> str:
    served = development.served("dashboard")
    assert isinstance(served, Published)
    return (served.artifact.root / "index.html").read_text(encoding="utf-8")


def _outcomes(events: list[Event]) -> list[str]:
    return [
        event.data["build"]["state"]["outcome"]["kind"]
        for event in events
        if event.event == "build"
        and event.data["build"]["state"]["status"] != "running"
    ]


async def test_a_change_during_a_build_publishes_the_earlier_state_then_the_later(
    development: Development,
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    index = entry(notebook_path)
    provider = provider_registry().get(
        load_studio(notebook_path).views["dashboard"].provider
    )
    build = provider.build
    changes: list[str] = []

    def change_while_building(request: BuildRequest) -> BuildResult:
        report = build(request)
        if not changes:
            changes.append("second-edit")
            edit(index, "<p>second-edit</p>")
        return report

    monkeypatch.setattr(provider, "build", change_while_building)
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        edit(index, "<p>first-edit</p>")
        await development.refresh()
        first = await until(stream, build_completed("dashboard"))
        earlier = await anyio.to_thread.run_sync(_served_text, development)
        await development.refresh()
        second = await until(stream, build_completed("dashboard"))
        later = await anyio.to_thread.run_sync(_served_text, development)

    assert "first-edit" in earlier and "second-edit" not in earlier
    assert "second-edit" in later
    assert _outcomes([*first, *second]) == ["succeeded", "succeeded"]


async def test_a_build_shows_when_its_provider_downloads_dependencies(
    development: Development,
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = provider_registry().get(
        load_studio(notebook_path).views["dashboard"].provider
    )
    build = provider.build

    def download_then_build(request: BuildRequest) -> BuildResult:
        request.runner.run(
            [sys.executable, "-c", "pass"], cwd=request.project.root, downloads=True
        )
        return build(request)

    monkeypatch.setattr(provider, "build", download_then_build)
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        edit(entry(notebook_path), "<p>Revenue</p>")
        await development.refresh()
        events = await until(stream, build_completed("dashboard"))

    states = [
        event.data["build"]["state"] for event in events if event.event == "build"
    ]
    assert [state.get("activity", state["status"]) for state in states] == [
        "building",
        "downloading",
        "building",
        "completed",
    ]
    assert states[-1]["outcome"]["kind"] == "succeeded"


@pytest.mark.native_process
async def test_closing_while_a_view_inspects_stops_its_command(
    notebook_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created_one_view(notebook_path)
    provider = provider_registry().get(
        load_studio(notebook_path).views["dashboard"].provider
    )
    inspect = provider.inspect
    marker = tmp_path / "pids"

    def downloading_inspection(request: InspectionRequest) -> ProjectInspection:
        request.runner.run(
            [
                sys.executable,
                "-c",
                "import pathlib, psutil, time\n"
                "process = psutil.Process()\n"
                f"pathlib.Path({str(marker)!r}).write_text("
                "f'{process.pid}_{process.create_time()!r}\\n')\n"
                "time.sleep(30)\n",
            ],
            cwd=request.project.root,
            downloads=True,
        )
        return inspect(request)

    monkeypatch.setattr(provider, "inspect", downloading_inspection)
    processes: tuple[str, ...] = ()
    try:
        with anyio.fail_after(15):
            async with anyio.create_task_group() as group:

                async def serve() -> None:
                    async with Development(notebook_path):
                        await anyio.sleep_forever()

                group.start_soon(serve)
                while (
                    not marker.read_text(encoding="utf-8").endswith("\n")
                    if marker.exists()
                    else True
                ):
                    await anyio.sleep(0.05)
                processes = tuple(marker.read_text(encoding="utf-8").splitlines())
                group.cancel_scope.cancel()
        wait_until_dead(processes)
    finally:
        kill_survivors(processes)


async def test_a_build_that_finds_the_project_changing_builds_again(
    development: Development,
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = publication_module.snapshot_project
    attempts = 0

    def changing(*args: Any, **kwargs: Any) -> Any:
        nonlocal attempts
        attempts += 1
        if attempts <= publication_module.CAPTURE_ATTEMPTS:
            raise ConcurrentChangeError("index.html changed while it was read")
        return snapshot(*args, **kwargs)

    monkeypatch.setattr(publication_module, "snapshot_project", changing)
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        edit(entry(notebook_path), "<p>settled</p>")
        await development.refresh()
        events = await until(stream, build_completed("dashboard"))

    assert attempts == publication_module.CAPTURE_ATTEMPTS + 1
    assert _outcomes(events) == ["succeeded"]
    assert "settled" in await anyio.to_thread.run_sync(_served_text, development)


async def test_the_build_record_follows_a_notebook_change_that_strands_a_target(
    development: Development, notebook_path: Path
) -> None:
    def warnings(events: list[Event]) -> list[str]:
        state = events[-1].data["build"]["state"]
        return [item["message"] for item in state["diagnostics"]]

    def rename(before: str, after: str) -> None:
        source = notebook_path.read_text(encoding="utf-8")
        notebook_path.write_text(source.replace(before, after), encoding="utf-8")

    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        index = entry(notebook_path)
        page = index.read_text(encoding="utf-8")
        host = '<marimo-cell name="result"></marimo-cell></main>'
        index.write_text(page.replace("</main>", host, 1), encoding="utf-8")
        await development.refresh()
        assert warnings(await until(stream, build_completed("dashboard"))) == []

        await anyio.to_thread.run_sync(rename, "def result(", "def outcome(")
        await development.refresh()
        stranded = warnings(await until(stream, build_completed("dashboard")))
        await anyio.to_thread.run_sync(rename, "def outcome(", "def result(")
        await development.refresh()
        restored = warnings(await until(stream, build_completed("dashboard")))

    assert set(stranded) == {
        "The notebook has no cell named 'result': give a cell that name."
    }
    assert restored == []


async def test_a_change_while_a_build_resolves_its_targets_builds_again(
    development: Development,
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolving = threading.Event()
    release = threading.Event()
    unresolved = development_module._unresolved

    def held(*args: Any) -> tuple[workspace.Diagnostic, ...]:
        resolving.set()
        assert release.wait(timeout=30)
        return unresolved(*args)

    index = entry(notebook_path)
    monkeypatch.setattr(development_module, "_unresolved", held)
    try:
        async with development.feed.subscribe(None, development.snapshot) as stream:
            opening(stream)
            edit(index, "<p>first-edit</p>")
            await development.refresh()
            assert await anyio.to_thread.run_sync(resolving.wait, 30)
            edit(index, "<p>second-edit</p>")
            await development.refresh()
            release.set()
            events = await until(stream, build_completed("dashboard"))
    finally:
        release.set()

    assert _outcomes(events) == ["succeeded"]
    assert "second-edit" in await anyio.to_thread.run_sync(_served_text, development)


async def test_a_build_cancelled_by_a_failed_commit_leaves_no_running_build(
    development: Development,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    release = threading.Event()
    build = development_module.build_view_project_sync

    def held(project: CatalogProject, *, profile: BuildProfile) -> ArtifactLease:
        started.set()
        assert release.wait(timeout=30)
        return build(project, profile=profile)

    monkeypatch.setattr(development_module, "build_view_project_sync", held)
    # The sources match the publication, so recovery starts no other build.
    development.request_build("dashboard")
    assert await anyio.to_thread.run_sync(started.wait, 30)

    async def commit() -> None:
        with pytest.raises(OSError):
            async with development.retiring("dashboard"):
                raise OSError("the rename failed")

    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(commit)
            # Retiring cancels the build before its first await, then waits
            # for the provider thread to return.
            await anyio.lowlevel.checkpoint()
            release.set()
    finally:
        release.set()

    states = [type(build.state) for build in development.builds()]
    assert workspace.BuildRunning not in states
    assert isinstance(development.served("dashboard"), Published)
    snapshot = [
        record
        for record in development.snapshot()
        if isinstance(record, workspace.Build)
    ]
    assert [type(record.state) for record in snapshot] == states


async def test_a_commit_that_interrupts_a_build_as_it_publishes_closes_its_leases(
    development: Development,
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build = development_module.build_view_project_sync
    run = development_module.run_provider_operation
    leases: list[ArtifactLease] = []
    returned = anyio.Event()

    def recorded(project: CatalogProject, *, profile: BuildProfile) -> ArtifactLease:
        leases.append(build(project, profile=profile))
        return leases[-1]

    async def interrupted(operation: Any, **options: Any) -> Any:
        built = await run(operation, **options)
        returned.set()
        # The commit cancels the build before the build takes its result.
        with anyio.CancelScope(shield=True):
            await anyio.wait_all_tasks_blocked()
        return built

    monkeypatch.setattr(development_module, "build_view_project_sync", recorded)
    index = entry(notebook_path)
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        edit(index, "<p>first-edit</p>")
        await development.refresh()
        await until(stream, build_completed("dashboard"))

    monkeypatch.setattr(development_module, "run_provider_operation", interrupted)
    edit(index, "<p>second-edit</p>")
    development.request_build("dashboard")
    with anyio.fail_after(30):
        await returned.wait()
        async with development.retiring("dashboard"):
            assert [lease.closed for lease in leases] == [True, True]


async def test_a_view_retires_after_the_catalog_reload_that_adds_it(
    development: Development,
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def published(notebook: Path) -> None:
        prepare_view(notebook, "summary")
        publish_view(load_studio(notebook).views["summary"], "development").close()

    await anyio.to_thread.run_sync(published, notebook_path)
    leasing = threading.Event()
    release = threading.Event()
    lease = development_module._published

    def held(project: CatalogProject) -> ArtifactLease | None:
        if project.name == "summary":
            leasing.set()
            assert release.wait(timeout=30)
        return lease(project)

    def exclusive(notebook: Path) -> None:
        with artifact_exclusion_guard(load_studio(notebook).views["summary"]):
            pass

    monkeypatch.setattr(development_module, "_published", held)
    refreshed = anyio.Event()
    committing = anyio.Event()

    async def refresh() -> None:
        await development.refresh()
        refreshed.set()

    async def commit() -> None:
        async with development.retiring("summary"):
            committing.set()
            await refreshed.wait()
            await anyio.to_thread.run_sync(exclusive, notebook_path)

    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(refresh)
            assert await anyio.to_thread.run_sync(leasing.wait, 30)
            tasks.start_soon(commit)
            await anyio.wait_all_tasks_blocked()
            release.set()
    finally:
        release.set()

    assert committing.is_set()


async def test_a_refresh_that_fails_leaves_its_changes_for_the_next_refresh(
    development: Development,
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = development_module.workspace_of

    def unreadable(*args: object) -> workspace.Workspace:
        monkeypatch.setattr(development_module, "workspace_of", record)
        raise OSError("the notebook is unreadable")

    before = development.views()[0].revision
    await anyio.to_thread.run_sync(edit, entry(notebook_path), "<p>Revenue</p>")
    await anyio.to_thread.run_sync(prepare_view, notebook_path, "summary")
    monkeypatch.setattr(development_module, "workspace_of", unreadable)
    with pytest.raises(OSError, match="unreadable"):
        await development.refresh()

    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        await development.refresh()
        completed: set[str] = set()

        def both(event: Event) -> bool:
            for view in ("dashboard", "summary"):
                if build_completed(view)(event):
                    completed.add(view)
            return completed == {"dashboard", "summary"}

        await until(stream, both)

    assert [view.name for view in development.views()] == ["dashboard", "summary"]
    assert development.views()[0].revision not in (None, before)


async def test_a_view_that_cannot_be_polled_leaves_the_other_views_building(
    development: Development, notebook_path: Path
) -> None:
    await anyio.to_thread.run_sync(prepare_view, notebook_path, "summary")
    await development.refresh()
    await anyio.wait_all_tasks_blocked()
    before = development.view("dashboard")
    assert before is not None
    summary = load_studio(notebook_path).views["summary"].root
    hold = publication_hold_path(summary)
    hold.parent.mkdir(exist_ok=True)
    hold.write_text("{}", encoding="utf-8")
    await anyio.to_thread.run_sync(edit, entry(notebook_path), "<p>Revenue</p>")

    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        await development.refresh()
        events = await until(stream, build_completed("dashboard"))

    assert events[-1].data["build"]["state"]["outcome"]["kind"] == "succeeded"
    assert development.view("dashboard") != before


async def test_a_build_held_from_publication_runs_again_when_the_hold_expires(
    development: Development, notebook_path: Path
) -> None:
    before = development.views()[0].revision
    root = load_studio(notebook_path).views["dashboard"].root
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        await anyio.to_thread.run_sync(
            partial(acquire_publication_hold, root, owner="agent", ttl=2.0)
        )
        edit(entry(notebook_path), "<p>Revenue</p>")
        await development.refresh()
        held = await until(stream, build_completed("dashboard"))
        expired = await until(stream, build_completed("dashboard"))

    (diagnostic,) = held[-1].data["build"]["state"]["diagnostics"]
    assert diagnostic["code"] == "publication-held"
    assert expired[-1].data["build"]["state"]["outcome"]["kind"] == "succeeded"
    assert development.views()[0].revision not in (None, before)


async def test_a_view_created_outside_studio_is_served_after_a_refresh(
    development: Development, notebook_path: Path
) -> None:
    async with development.feed.subscribe(None, development.snapshot) as stream:
        opening(stream)
        await anyio.to_thread.run_sync(prepare_view, notebook_path, "summary")
        await development.refresh()
        events = await until(stream, build_completed("summary"))

    assert [view.name for view in development.views()] == ["dashboard", "summary"]
    assert ("view", "summary") in [
        (event.event, event.data.get("view", {}).get("name")) for event in events
    ]
    assert isinstance(development.served("summary"), Published)


async def test_every_workspace_record_links_the_editor_it_was_given(
    notebook_path: Path,
) -> None:
    editor = "http://127.0.0.1:2718/?access_token=t"
    created_one_view(notebook_path)
    async with (
        Development(notebook_path, editor=editor) as development,
        development.feed.subscribe(None, development.snapshot) as stream,
    ):
        opened = opening(stream)
        await anyio.to_thread.run_sync(prepare_view, notebook_path, "summary")
        await development.refresh()
        changed = await until(stream, lambda event: event.event == "workspace")

    records = [
        event.data["workspace"]
        for event in [*opened, *changed]
        if event.event == "workspace"
    ]
    assert [record["editor"] for record in records] == [editor, editor]


async def test_leaving_releases_every_lease(notebook_path: Path) -> None:
    created_one_view(notebook_path)
    async with Development(notebook_path) as development:
        served = development.served("dashboard")
        assert isinstance(served, Published)
        pins = served.artifact.root.parents[1] / "pins"

    assert not any(path.is_file() for path in pins.rglob("*"))


async def test_the_watcher_rebuilds_a_view_its_editor_saved(
    notebook_path: Path,
) -> None:
    created_one_view(notebook_path)
    async with Development(notebook_path, watching=Watcher) as development:
        before = development.views()[0].revision
        async with development.feed.subscribe(None, development.snapshot) as stream:
            opening(stream)
            await anyio.to_thread.run_sync(edit, entry(notebook_path), "<p>saved</p>")
            await until(stream, build_completed("dashboard"))

        assert development.views()[0].revision != before


async def test_one_signal_rebuilds_after_a_transient_read_error(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created_one_view(notebook_path)
    signals: list[Callable[[], None]] = []

    class Manual(Watcher):
        async def replace(self, plan: ProjectWatchPlan) -> None:
            pass

    def watch(changed: Callable[[], None]) -> Watcher:
        signals.append(changed)
        return Manual(changed)

    documents = development_module._documents

    def unreadable(*args: object) -> None:
        monkeypatch.setattr(development_module, "_documents", documents)
        raise OSError("view temporarily unavailable")

    async with Development(notebook_path, watching=watch) as development:
        before = development.views()[0].revision
        async with development.feed.subscribe(None, development.snapshot) as stream:
            opening(stream)
            await anyio.to_thread.run_sync(edit, entry(notebook_path), "<p>saved</p>")
            monkeypatch.setattr(development_module, "_documents", unreadable)
            signals[0]()
            await until(stream, build_completed("dashboard"))
        assert development.views()[0].revision != before


class _Unobserved:
    """An observer that reports nothing, as one started after every write."""

    def stop(self) -> None:
        return


async def test_the_watcher_follows_an_edit_made_before_it_watches_a_new_view(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created_one_view(notebook_path)
    summary = entry(notebook_path).parent.parent / "summary" / "index.html"
    built: list[str] = []
    first_built = threading.Event()
    edited = threading.Event()
    build = development_module.build_view_project_sync

    def recorded(project: CatalogProject, *, profile: BuildProfile) -> ArtifactLease:
        lease = build(project, profile=profile)
        if project.name == "summary":
            built.append(lease.artifact.artifact_revision)
            first_built.set()
        return lease

    def late(plan: ProjectWatchPlan, _notify: Callable[[], None]) -> _Unobserved:
        # The edit lands after the new view's first build read its sources,
        # and before an observer of the plan that names them starts.
        root = summary.parent.absolute()
        if not edited.is_set() and any(
            path == root or root in path.parents for path in plan.files
        ):
            assert first_built.wait(timeout=30)
            edit(summary, "<p>Revenue</p>")
            edited.set()
        return _Unobserved()

    def rebuilt(event: Event) -> bool:
        if not build_completed("summary")(event):
            return False
        return event.data["build"]["state"]["outcome"].get("revision") not in (
            None,
            built[0],
        )

    monkeypatch.setattr(development_module, "build_view_project_sync", recorded)
    monkeypatch.setattr(watcher_module, "_watchdog_owner", late)
    async with Development(notebook_path, watching=Watcher) as development:
        async with development.feed.subscribe(None, development.snapshot) as stream:
            opening(stream)
            await anyio.to_thread.run_sync(prepare_view, notebook_path, "summary")
            await development.refresh()
            events = await until(stream, rebuilt)
        served = development.view("summary")

    revision = events[-1].data["build"]["state"]["outcome"]["revision"]
    assert served is not None and served.revision == revision


async def test_a_watcher_left_before_a_new_plan_starts_no_observer(
    tmp_path: Path,
) -> None:
    def observers() -> set[threading.Thread]:
        return {
            thread
            for thread in threading.enumerate()
            if type(thread).__module__.startswith("watchdog.")
        }

    before = observers()
    watcher = Watcher(lambda: None)
    async with watcher:
        pass

    await watcher.replace(ProjectWatchPlan((), (tmp_path,)))

    assert observers() - before == set()


async def test_a_directory_that_vanishes_while_the_watcher_starts_reports_a_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    changes: list[None] = []

    def vanished(plan: ProjectWatchPlan, _notify: Callable[[], None]) -> None:
        # inotify refuses a watch on a directory that no longer exists.
        inputs.rmdir()
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(inputs))

    monkeypatch.setattr(watcher_module, "_watchdog_owner", vanished)
    async with Watcher(lambda: changes.append(None)) as watcher:
        with pytest.raises(FileNotFoundError):
            await watcher.replace(ProjectWatchPlan((), (inputs,)))

    assert changes == [None]


async def test_a_watcher_that_cannot_start_on_an_unchanged_plan_reports_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changes: list[None] = []

    def exhausted(plan: ProjectWatchPlan, _notify: Callable[[], None]) -> None:
        raise OSError(errno.ENOSPC, "inotify watch limit reached")

    monkeypatch.setattr(watcher_module, "_watchdog_owner", exhausted)
    async with Watcher(lambda: changes.append(None)) as watcher:
        with pytest.raises(OSError, match="limit"):
            await watcher.replace(ProjectWatchPlan((), (tmp_path,)))

    assert changes == []
