"""The workspace feed: a snapshot, `ready`, then live changes, per subscriber."""

from __future__ import annotations

from datetime import datetime, timezone

import anyio
import pytest

from marimo_studio._protocol import workspace
from marimo_studio._workspace_api.feed import Feed, Removed

from .support import opening, parse

pytestmark = pytest.mark.anyio

TIME = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)
WORKSPACE = workspace.Workspace(
    notebook="/notebooks/sales.py",
    editor=None,
    etag=workspace.Etag("e1"),
    default_view=workspace.ViewName("report"),
    view_root="studio/sales",
)


def view(name: str, revision: str | None = None) -> workspace.View:
    return workspace.View(
        name=workspace.ViewName(name),
        etag=workspace.Etag(f"{name}-etag"),
        provider=workspace.ProviderKey("vanilla"),
        default=name == "report",
        url=f"/{name}/",
        revision=None if revision is None else workspace.ViewRevision(revision),
    )


def snapshot() -> list[workspace.Workspace | workspace.View]:
    return [WORKSPACE, view("report", "r1")]


async def test_a_new_subscriber_receives_the_snapshot_then_ready() -> None:
    feed = Feed(now=lambda: TIME)

    async with feed.subscribe(None, snapshot) as subscription:
        events = opening(subscription)

    assert [(event.event, event.id) for event in events] == [
        ("workspace", None),
        ("view", None),
        ("ready", feed.position),
    ]
    assert events[1].data == {
        "view": {
            "name": "report",
            "etag": "report-etag",
            "provider": "vanilla",
            "default": True,
            "url": "/report/",
            "revision": "r1",
        }
    }


async def test_live_changes_carry_cursors_and_times() -> None:
    feed = Feed(now=lambda: TIME)

    async with feed.subscribe(None, snapshot) as subscription:
        feed.publish([view("report", "r2"), Removed("view", "draft")])
        changed = parse(subscription.live.receive_nowait())
        removed = parse(subscription.live.receive_nowait())

    assert changed.id is not None and removed.id is not None
    assert changed.id != removed.id
    assert changed.data["view"]["revision"] == "r2"
    assert changed.data["time"] == "2026-11-23T12:00:00Z"
    assert (removed.event, removed.data) == (
        "view.removed",
        {"id": "draft", "time": "2026-11-23T12:00:00Z"},
    )


async def test_a_subscriber_at_the_current_position_receives_ready_alone() -> None:
    feed = Feed()
    feed.publish([view("report", "r2")])

    async with feed.subscribe(feed.position, snapshot) as subscription:
        events = opening(subscription)

    assert [(event.event, event.id) for event in events] == [("ready", feed.position)]


async def test_a_subscriber_behind_the_feed_is_reset() -> None:
    feed = Feed()
    async with feed.subscribe(None, snapshot) as first:
        cursor = opening(first)[-1].id
    feed.publish([view("report", "r2")])

    async with feed.subscribe(cursor, snapshot) as subscription:
        events = opening(subscription)

    assert [event.event for event in events] == ["reset", "workspace", "view", "ready"]
    assert events[0].id is None


async def test_a_cursor_from_another_process_is_reset() -> None:
    async with Feed().subscribe("0f0f0f0f-3", snapshot) as subscription:
        events = opening(subscription)

    assert events[0].event == "reset"


async def test_a_subscriber_that_falls_behind_loses_its_stream() -> None:
    feed = Feed(buffer=2)

    async with feed.subscribe(None, snapshot) as slow:
        feed.publish([view("report", f"r{index}") for index in range(3)])
        received = [parse(frame) async for frame in slow.live]

    assert [event.data["view"]["revision"] for event in received] == ["r0", "r1"]


async def test_a_filter_applies_to_the_snapshot_and_live_changes() -> None:
    feed = Feed()

    def mine(change: object) -> bool:
        return isinstance(change, workspace.View) and change.name == "report"

    async with feed.subscribe(None, snapshot, mine) as subscription:
        events = opening(subscription)
        feed.publish([view("draft", "d1"), view("report", "r2")])
        live = parse(subscription.live.receive_nowait())
        with pytest.raises(anyio.WouldBlock):
            subscription.live.receive_nowait()

    assert [event.event for event in events] == ["view", "ready"]
    assert live.data["view"]["name"] == "report"
