"""`FrameReader` reads the same frames however the bytes are chunked and
whichever line ending the host writes."""

from __future__ import annotations

import itertools
from dataclasses import dataclass

from hypothesis import given
from hypothesis import strategies as st

from marimo_studio._upstream.port import FrameReader

ENDINGS = st.sampled_from([b"\n", b"\r\n", b"\r"])
TEXT = st.text(
    st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n\0"),
    max_size=12,
).map(str.encode)
NAMES = st.text("abcdefghijklmnopqrstuvwxyz.", min_size=1, max_size=10)


@dataclass(frozen=True)
class Sent:
    event: str
    id: str | None
    data: tuple[bytes, ...]


@st.composite
def streams(draw: st.DrawFn) -> tuple[list[Sent], bytes]:
    """Frames and their bytes, with comments between lines and one line
    ending for the whole stream. Mixed endings are ambiguous: a CR, then
    an empty line ending in LF, reads as one CRLF."""
    sent = draw(
        st.lists(
            st.builds(
                Sent,
                NAMES,
                st.none() | NAMES,
                st.lists(TEXT, min_size=1, max_size=3).map(tuple),
            ),
            max_size=5,
        )
    )
    ending = draw(ENDINGS)
    wire = bytearray()
    for frame in sent:
        lines = [b"event: " + frame.event.encode()]
        if frame.id is not None:
            lines.append(b"id: " + frame.id.encode())
        lines += [b"data: " + line for line in frame.data]
        if draw(st.booleans()):
            lines.insert(draw(st.integers(0, len(lines))), b": keep-alive")
        for line in [*lines, b""]:
            wire += line + ending
    # A final LF: a trailing CR alone cannot tell the reader its line ended.
    return sent, bytes(wire) + b"\n"


@st.composite
def chunked(draw: st.DrawFn, wire: bytes) -> list[bytes]:
    cuts = sorted(draw(st.sets(st.integers(0, len(wire)), max_size=8)))
    bounds = [0, *cuts, len(wire)]
    return [wire[start:end] for start, end in itertools.pairwise(bounds)]


def read(chunks: list[bytes]) -> list[tuple[str, str | None, bytes]]:
    reader = FrameReader()
    return [
        (frame.event, frame.id, frame.data)
        for chunk in chunks
        for frame in reader.feed(chunk)
    ]


@given(st.data())
def test_every_chunking_reads_the_frames_the_host_sent(data: st.DataObject) -> None:
    sent, wire = data.draw(streams())
    chunks = data.draw(chunked(wire))

    expected = [(frame.event, frame.id, b"\n".join(frame.data)) for frame in sent]
    assert read(chunks) == expected
