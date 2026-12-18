"""Read workspace stream frames in tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import anyio

from marimo_studio._workspace_api.feed import Subscription

DEADLINE = 30.0


@dataclass(frozen=True)
class Event:
    event: str
    id: str | None
    data: dict[str, Any]


def parse(frame: bytes) -> Event:
    fields = dict(line.split(": ", 1) for line in frame.decode().strip().splitlines())
    return Event(fields["event"], fields.get("id"), json.loads(fields["data"]))


def opening(subscription: Subscription) -> list[Event]:
    return [parse(frame) for frame in subscription.opening]


async def until(
    subscription: Subscription, done: Callable[[Event], bool]
) -> list[Event]:
    """The live events up to and including the first that `done` accepts."""
    seen: list[Event] = []
    with anyio.fail_after(DEADLINE):
        while True:
            event = parse(await subscription.live.receive())
            seen.append(event)
            if done(event):
                return seen


def build_completed(view: str) -> Callable[[Event], bool]:
    def done(event: Event) -> bool:
        if event.event != "build":
            return False
        build = event.data["build"]
        return build["view"] == view and build["state"]["status"] == "completed"

    return done
