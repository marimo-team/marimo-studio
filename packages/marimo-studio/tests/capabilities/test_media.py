"""`HeldMedia` keeps handles within its budget and per variable revision."""

from __future__ import annotations

import pytest

from marimo_studio._capabilities.media.held import HeldMedia
from marimo_studio._host.errors import Conflict
from marimo_studio._host.media import Origin
from marimo_studio._protocol import protocol


def origin(
    variable: str = "v-1", execution: str = "e1", update: int = 0, surface: str = "host"
) -> Origin:
    return Origin(
        surface,
        protocol.NotebookId("nb-1"),
        protocol.ItemId(variable),
        protocol.Revision(execution_id=protocol.ExecutionId(execution), update=update),
    )


def test_a_handle_returns_its_bytes_and_type() -> None:
    media = HeldMedia()

    media_id = media.put(origin(), "image/png", b"png")
    held = media.get(media_id)

    assert held is not None
    assert (held.mimetype, held.data, held.size, held.origin) == (
        "image/png",
        b"png",
        3,
        origin(),
    )


def test_media_ids_are_distinct() -> None:
    media = HeldMedia()

    assert media.put(origin(), "image/png", b"a") != media.put(
        origin(), "image/png", b"a"
    )


def test_the_oldest_handles_make_room_for_new_bytes() -> None:
    media = HeldMedia(budget=10)
    first = media.put(origin("v-1"), "image/png", b"x" * 4)
    second = media.put(origin("v-2"), "image/png", b"x" * 4)

    third = media.put(origin("v-3"), "image/png", b"x" * 4)

    assert media.get(first) is None
    assert media.get(second) is not None
    assert media.get(third) is not None
    assert media.size == 8


def test_the_store_holds_a_bounded_number_of_handles() -> None:
    media = HeldMedia(count=2)
    first = media.put(origin("v-1"), "image/png", b"")
    media.put(origin("v-2"), "image/png", b"")
    media.put(origin("v-3"), "image/png", b"")

    assert media.get(first) is None


def test_a_new_revision_releases_the_variable_s_older_handles() -> None:
    media = HeldMedia()
    old = media.put(origin(update=0), "image/png", b"old")
    same = media.put(origin(update=0), "image/png", b"same")
    other = media.put(origin(update=0, surface="view:report"), "image/png", b"view")

    new = media.put(origin(update=1), "image/png", b"new")

    assert media.get(old) is None
    assert media.get(same) is None
    assert media.get(other) is not None
    assert media.get(new) is not None


def test_handles_of_one_revision_stay_together() -> None:
    media = HeldMedia()
    rows = media.put(origin(), "application/vnd.apache.arrow.stream", b"rows")

    media.put(origin(), "application/vnd.apache.arrow.stream", b"columns")

    assert media.get(rows) is not None


def test_bytes_larger_than_the_budget_are_refused() -> None:
    media = HeldMedia(budget=4)
    kept = media.put(origin("v-1"), "image/png", b"x")

    with pytest.raises(Conflict):
        media.put(origin("v-2"), "image/png", b"x" * 5)

    assert media.get(kept) is not None


def test_a_released_handle_is_gone() -> None:
    media = HeldMedia()
    media_id = media.put(origin(), "image/png", b"png")

    media.release(media_id)
    media.release(media_id)

    assert media.get(media_id) is None
    assert media.size == 0


def test_clearing_releases_every_handle() -> None:
    media = HeldMedia()
    media_id = media.put(origin(), "image/png", b"png")

    media.clear()

    assert media.get(media_id) is None
    assert media.size == 0
