"""Serve the public files of a view's artifact and Studio's browser assets.

An artifact file is served only when the artifact's manifest lists it, so
authored sources, build inputs, and render templates never reach a browser.
Rendered files are served by content, with byte ranges.
Its bytes are verified against the manifest's digest as they stream. A file
that fails verification marks the publication stale and answers `404`.

Responses carry the file's digest as `ETag` and `Cache-Control: no-cache`:
a view's URLs name no revision, so a browser revalidates each file. A browser
asset whose name carries a hash of its content is cached as immutable. The
others, such as `runtime.js`, carry their digest as `ETag` and revalidate.
"""

from __future__ import annotations

import hashlib
import mimetypes
import re
from collections.abc import Iterator
from contextlib import suppress
from functools import partial
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Literal

import anyio

from marimo_studio._artifacts.paths import normalized_artifact_path
from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._artifacts.retention import (
    ArtifactIntegrityError,
    ArtifactLease,
    LeasedArtifactFile,
)
from marimo_studio._delivery.pages.assets import hashed_assets
from marimo_studio._host.capability import Scope, Send, header
from marimo_studio.errors import ConfigurationError

Headers = list[tuple[bytes, bytes]]

_SECURITY: Headers = [
    (b"x-content-type-options", b"nosniff"),
    (b"cross-origin-resource-policy", b"same-origin"),
]
FILE_HEADERS: Headers = [(b"cache-control", b"no-cache"), *_SECURITY]
IMMUTABLE = b"public, max-age=31536000, immutable"


def media_type(path: PurePosixPath) -> str:
    if path.suffix.lower() in {".js", ".mjs"}:
        return "text/javascript"
    guessed = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return f"{guessed}; charset=utf-8" if guessed.startswith("text/") else guessed


def artifact_path(artifact: ViewArtifact, relative: str) -> PurePosixPath | None:
    """The public file a request path below the view root names, or None.

    The empty path names the entry document, and a path ending in `/` names
    that directory's `index.html`.
    """
    if relative == "":
        return artifact.document
    if relative.endswith("/"):
        relative += "index.html"
    try:
        path = normalized_artifact_path(relative, "Artifact request path")
    except ConfigurationError:
        return None
    if path.as_posix() != relative:
        return None
    return path if any(item.path == path for item in artifact.files) else None


def matches(if_none_match: str | None, etag: str) -> bool:
    if if_none_match is None:
        return False
    given = {item.strip() for item in if_none_match.split(",")}
    return "*" in given or etag in given or f"W/{etag}" in given


async def send_artifact_file(
    lease: ArtifactLease, path: PurePosixPath, scope: Scope, send: Send
) -> bool:
    """Stream one manifest-listed file. False when it fails verification."""
    shared = await anyio.to_thread.run_sync(lease.share)
    opened = None
    try:
        try:
            opened = await anyio.to_thread.run_sync(shared.open_file, path)
        except ArtifactIntegrityError as error:
            with suppress(OSError, ConfigurationError):
                await anyio.to_thread.run_sync(shared.record_corruption, error)
            return False
        etag = f'"sha256:{opened.sha256}"'
        headers: Headers = [
            *FILE_HEADERS,
            (b"etag", etag.encode()),
            (b"content-type", media_type(path).encode()),
        ]
        if matches(header(scope, b"if-none-match"), etag):
            await send(
                {"type": "http.response.start", "status": 304, "headers": headers}
            )
            await send({"type": "http.response.body", "body": b""})
            return True
        headers.append((b"content-length", str(opened.size).encode()))
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        if scope["method"] != "HEAD":
            await _stream(opened, send)
        await send({"type": "http.response.body", "body": b""})
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(
                shared.close if opened is None else opened.close
            )
    return True


async def _stream(opened: LeasedArtifactFile, send: Send) -> None:
    chunks: Iterator[bytes] = opened.iter_bytes()
    while True:
        chunk = await anyio.to_thread.run_sync(next, chunks, None)
        if chunk is None:
            return
        await send({"type": "http.response.body", "body": chunk, "more_body": True})


def asset_file(root: Path, relative: str) -> Path | None:
    """The file below `root` that `relative` names, or None.

    A path that leaves `root`, passes through a symbolic link, or names
    anything but a regular file names nothing.
    """
    root = root.resolve()
    unresolved = root / relative
    try:
        unresolved.relative_to(root)
        current = unresolved
        while current != root:
            if current.is_symlink():
                return None
            current = current.parent
        candidate = unresolved.resolve()
        candidate.relative_to(root)
    except (OSError, ValueError):
        return None
    return candidate if candidate.is_file() else None


async def send_asset(path: Path, scope: Scope, send: Send, *, immutable: bool) -> None:
    """Answer with one packaged browser asset. An `immutable` asset is cached
    for a year. Any other carries its digest as `ETag` and revalidates."""
    body = await anyio.to_thread.run_sync(path.read_bytes)
    headers: Headers = [
        *_SECURITY,
        (b"content-type", media_type(PurePosixPath(path.name)).encode()),
    ]
    if immutable:
        headers.append((b"cache-control", IMMUTABLE))
    else:
        etag = f'"sha256:{hashlib.sha256(body).hexdigest()}"'
        headers += [(b"cache-control", b"no-cache"), (b"etag", etag.encode())]
        if matches(header(scope, b"if-none-match"), etag):
            await send(
                {"type": "http.response.start", "status": 304, "headers": headers}
            )
            await send({"type": "http.response.body", "body": b""})
            return
    headers.append((b"content-length", str(len(body)).encode()))
    await send({"type": "http.response.start", "status": 200, "headers": headers})
    await send(
        {
            "type": "http.response.body",
            "body": b"" if scope["method"] == "HEAD" else body,
        }
    )


class Assets:
    """Studio's packaged browser assets in `directory`, which each origin
    serves below a path of its own.

    Owner: the gateway. It reads the build manifests once, on the first
    request, to learn which assets are immutable.
    """

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._hashed: frozenset[str] | None = None

    async def send(self, name: str, scope: Scope, send: Send) -> bool:
        """Answer with the asset at `name` below the directory. False when
        it names no asset."""
        relative = name.lstrip("/")
        path = await anyio.to_thread.run_sync(asset_file, self._directory, relative)
        if path is None:
            return False
        if self._hashed is None:
            self._hashed = await anyio.to_thread.run_sync(
                hashed_assets, self._directory
            )
        await send_asset(path, scope, send, immutable=relative in self._hashed)
        return True


# Media types a browser can run scripts in.
_ACTIVE = re.compile(r"(?:^text/html|xml)(?:$|;)", re.IGNORECASE)
_RANGE = re.compile(r"bytes=(?P<start>[0-9]*)-(?P<end>[0-9]*)")
_CHUNK = 1024 * 1024


def byte_range(value: str | None, size: int) -> tuple[int, int] | Literal[False] | None:
    """The inclusive byte range a `Range` header selects in a file of `size`
    bytes. None answers the whole file: no header, a header in another
    unit, or several ranges. False means the range is unsatisfiable."""
    if value is None:
        return None
    matched = _RANGE.fullmatch(value.strip())
    if matched is None:
        return None
    first, last = matched["start"], matched["end"]
    if first == "":
        if last == "" or int(last) == 0:
            return False
        return max(0, size - int(last)), size - 1
    start = int(first)
    end = size - 1 if last == "" else min(int(last), size - 1)
    if start >= size or end < start:
        return False
    return start, end


async def send_rendered_file(
    reader: BinaryIO, media_type: str, sha256: str, size: int, scope: Scope, send: Send
) -> None:
    """Answer with one rendered file, with byte ranges for media seeking.

    A rendered file's URL names its bundle by content, so the browser caches
    it for good. Rendered HTML, SVG, and XML carry notebook data, so they run
    in an opaque origin even when opened on their own. Other types stay
    outside the sandbox, which would block the browser's PDF viewer.
    """
    etag = f'"sha256:{sha256}"'
    headers: Headers = [
        *_SECURITY,
        (b"cache-control", b"private, max-age=31536000, immutable"),
        (b"etag", etag.encode()),
        (b"accept-ranges", b"bytes"),
        (b"content-type", media_type.encode("latin-1")),
    ]
    if _ACTIVE.search(media_type):
        headers.append((b"content-security-policy", b"sandbox allow-scripts"))
    if matches(header(scope, b"if-none-match"), etag):
        await send({"type": "http.response.start", "status": 304, "headers": headers})
        await send({"type": "http.response.body", "body": b""})
        return
    if_range = header(scope, b"if-range")
    selected = (
        byte_range(header(scope, b"range"), size)
        if if_range is None or if_range.strip() == etag
        else None
    )
    if selected is False:
        await send(
            {
                "type": "http.response.start",
                "status": 416,
                "headers": [*headers, (b"content-range", f"bytes */{size}".encode())],
            }
        )
        await send({"type": "http.response.body", "body": b""})
        return
    start, end = (0, size - 1) if selected is None else selected
    status = 200 if selected is None else 206
    if selected is not None:
        headers.append((b"content-range", f"bytes {start}-{end}/{size}".encode()))
    length = max(0, end - start + 1)
    headers.append((b"content-length", str(length).encode()))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    if scope["method"] != "HEAD" and length > 0:
        await anyio.to_thread.run_sync(reader.seek, start)
        remaining = length
        while remaining > 0:
            chunk = await anyio.to_thread.run_sync(
                partial(reader.read, min(_CHUNK, remaining))
            )
            if not chunk:
                break
            remaining -= len(chunk)
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
    await send({"type": "http.response.body", "body": b""})
