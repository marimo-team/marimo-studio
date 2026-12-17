"""Split a host's server-sent event bytes into frames."""

from __future__ import annotations

import pytest

from marimo_studio._upstream.port import Frame, FrameReader

SNAPSHOT = (
    b'event: host\ndata: {"host":{"operations":[]}}\n\n'
    b"id: 5327cfde-20\nevent: ready\ndata: {}\n\n"
)


def frames(*chunks: bytes) -> list[Frame]:
    reader = FrameReader()
    return [frame for chunk in chunks for frame in reader.feed(chunk)]


def test_a_snapshot_splits_into_named_frames_with_cursors() -> None:
    parsed = frames(SNAPSHOT)

    assert [(frame.event, frame.id, frame.data) for frame in parsed] == [
        ("host", None, b'{"host":{"operations":[]}}'),
        ("ready", "5327cfde-20", b"{}"),
    ]


def test_each_frame_keeps_its_bytes_as_received() -> None:
    assert b"".join(frame.raw for frame in frames(SNAPSHOT)) == SNAPSHOT


@pytest.mark.parametrize("size", [1, 2, 3, 7, 16])
def test_frames_split_across_chunks_parse_the_same(size: int) -> None:
    chunks = [SNAPSHOT[start : start + size] for start in range(0, len(SNAPSHOT), size)]

    assert frames(*chunks) == frames(SNAPSHOT)


def test_comments_are_skipped_and_left_out_of_the_frame_bytes() -> None:
    parsed = frames(b": ping\n\nevent: run\n: ping\ndata: {}\n\n")

    assert [(frame.event, frame.raw) for frame in parsed] == [
        ("run", b"event: run\ndata: {}\n\n")
    ]


def test_data_lines_join_with_newlines() -> None:
    (frame,) = frames(b"event: custom\ndata: first\ndata:second\ndata: \n\n")

    assert frame.data == b"first\nsecond\n"


@pytest.mark.parametrize("newline", [b"\r\n", b"\r"])
def test_carriage_return_line_endings_parse_like_newlines(newline: bytes) -> None:
    stream = SNAPSHOT.replace(b"\n", newline)

    # A trailing CR may start a CRLF, so the next byte, here a ping, ends it.
    parsed = frames(*(stream[index : index + 1] for index in range(len(stream))), b":")

    assert [(frame.event, frame.id, frame.data) for frame in parsed] == [
        (frame.event, frame.id, frame.data) for frame in frames(SNAPSHOT)
    ]
    assert b"".join(frame.raw for frame in parsed) == stream


def test_reset_is_a_frame_without_a_cursor() -> None:
    (frame,) = frames(b"event: reset\ndata: {}\n\n")

    assert (frame.event, frame.id) == ("reset", None)


def test_a_frame_without_an_event_name_is_a_message() -> None:
    (frame,) = frames(b"data: hello\n\n")

    assert frame.event == "message"


def test_a_frame_without_data_is_not_dispatched() -> None:
    assert (
        frames(b"event: run\nid: 1\n\nevent: ready\ndata: {}\n\n")[0].event == "ready"
    )


def test_an_unterminated_frame_is_not_dispatched() -> None:
    assert frames(b"event: run\ndata: {}\n") == []


def test_a_leading_byte_order_mark_is_ignored() -> None:
    (frame,) = frames(b"\xef\xbb", b"\xbfevent: ready\ndata: {}\n\n")

    assert frame.event == "ready"


def test_a_built_frame_parses_back_to_itself() -> None:
    built = Frame.of("custom", b'{"a":\n1}', "epoch-3")

    assert frames(built.raw) == [built]
