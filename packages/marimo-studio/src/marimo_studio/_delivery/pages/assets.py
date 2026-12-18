"""Locate and validate the packaged browser assets.

The gateway serves the files of `browser_assets_path()` below `ASSETS_PATH`.
The browser build writes three entries there: `SHELL_ENTRY`, the Studio
shell, with its stylesheet `SHELL_STYLES`, `RUNTIME_ENTRY`, the page runtime
every view's entry document loads, and `DOCK_ENTRY`, the dock that marimo's
editor page loads when Studio runs inside marimo's server.
`RUNTIME_TYPES` beside it declares the page API that page code imports as
`marimo-studio`. `RENDERER_ENTRY` and `RENDERER_STYLES` are marimo's output
renderer, which the page runtime loads from `renderer/` the first time a page
shows output that needs it, with the chunks and fonts below that directory.
"""

from __future__ import annotations

import hashlib
import json
import re
from importlib.resources import files
from pathlib import Path, PurePosixPath
from typing import TypeGuard

from marimo_studio.errors import ProtocolError

ASSETS_PATH = "/_studio/assets"
SHELL_ENTRY = "studio.js"
SHELL_STYLES = "studio.css"
RUNTIME_ENTRY = "runtime.js"
DOCK_ENTRY = "dock.js"
RUNTIME_TYPES = "runtime.d.ts"
RENDERER_ENTRY = "renderer/renderer.js"
RENDERER_STYLES = "renderer/renderer.css"
BROWSER_ASSETS = (
    SHELL_ENTRY,
    SHELL_STYLES,
    RUNTIME_ENTRY,
    RUNTIME_TYPES,
    DOCK_ENTRY,
    RENDERER_ENTRY,
    RENDERER_STYLES,
)
MANIFESTS = (
    "runtime-manifest.json",
    "studio-manifest.json",
    "dock-manifest.json",
    "renderer/manifest.json",
)
"""The build manifests below the asset directory, each naming the files of
one build relative to its own directory. The page runtime, the shell, and
the dock build separately because they load on different origins."""
_BUILD_SOURCES = "build-sources.json"
_SHA256 = re.compile(r"[0-9a-f]{64}")


def browser_assets_path() -> Path:
    return Path(str(files("marimo_studio").joinpath("_static").joinpath("browser")))


def hashed_assets(root: Path) -> frozenset[str]:
    """The files below `root` whose names carry a hash of their content.

    These are the chunks, stylesheets, and assets each build manifest lists,
    apart from its entries and `BROWSER_ASSETS`, which keep stable names that
    pages import. Paths are relative to `root`, in POSIX form. A missing
    manifest lists nothing.
    """
    hashed: set[str] = set()
    for manifest in MANIFESTS:
        path = root / manifest
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as error:
            raise ProtocolError(f"Invalid browser build manifest at {path}") from error
        base = PurePosixPath(manifest).parent
        for record in records.values() if isinstance(records, dict) else ():
            entry = record.get("isEntry") is True
            names = list(record.get("assets", []))
            if not entry:
                names += [record.get("file"), *record.get("css", [])]
            hashed.update(
                (base / name).as_posix() for name in names if _is_relative_posix(name)
            )
    return frozenset(hashed) - frozenset(BROWSER_ASSETS)


def page_assets(root: Path) -> tuple[PurePosixPath, ...]:
    """The files below `root` a view's page loads: the page runtime and
    marimo's renderer, with every chunk, stylesheet, and asset their build
    manifests list, in sorted order. The shell and its build stay out.

    Raises `ProtocolError` when a manifest is missing or invalid.
    """
    files = {RUNTIME_ENTRY, RENDERER_ENTRY, RENDERER_STYLES}
    for manifest in ("runtime-manifest.json", "renderer/manifest.json"):
        path = root / manifest
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ProtocolError(
                f"Invalid browser build manifest at {path}. Run `pnpm build`."
            ) from error
        base = PurePosixPath(manifest).parent
        for record in records.values() if isinstance(records, dict) else ():
            names = [
                record.get("file"),
                *record.get("css", []),
                *record.get("assets", []),
            ]
            files.update(
                (base / name).as_posix() for name in names if _is_relative_posix(name)
            )
    return tuple(PurePosixPath(name) for name in sorted(files))


def validate_browser_sources() -> None:
    """Reject a source checkout's browser assets once their sources changed.

    The browser build records digests of the files that shaped it in
    ``build-sources.json`` beside the served asset directory, together with
    that directory's path in the workspace. Assets elsewhere, such as an
    installed package, are not compared. Digests cover content with LF line
    endings, so assets built on one platform match a checkout that Git
    converted to CRLF.
    """
    root = browser_assets_path()
    path = root.parent / _BUILD_SOURCES
    invalid = ProtocolError(
        f"Invalid browser build sources at {path}. Run `pnpm build` to rewrite them."
    )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (OSError, ValueError) as error:
        raise invalid from error
    output = payload.get("output") if isinstance(payload, dict) else None
    if not _is_relative_posix(output):
        raise invalid
    browser = root.resolve()
    parts = PurePosixPath(output).parts
    if browser.parts[-len(parts) :] != parts:
        return
    workspace = browser.parents[len(parts) - 1]
    if not (workspace / "pnpm-workspace.yaml").is_file():
        return
    sources = payload.get("files")
    if not (
        type(payload.get("schema")) is int
        and payload["schema"] == 1
        and isinstance(sources, dict)
        and all(
            _is_relative_posix(source)
            and isinstance(digest, str)
            and _SHA256.fullmatch(digest) is not None
            for source, digest in sources.items()
        )
    ):
        raise invalid
    changed = [
        source
        for source, digest in sources.items()
        if _file_sha256(workspace / source) != digest
    ]
    if changed:
        others = len(changed) - 1
        files = changed[0] + (
            ""
            if others == 0
            else f" and {others} other file{'s' if others > 1 else ''}"
        )
        raise ProtocolError(
            "Studio's browser assets do not match this checkout: "
            f"{files} changed since the last build. "
            f"Run `pnpm build` in {workspace} to rebuild them."
        )


def _is_relative_posix(value: object) -> TypeGuard[str]:
    if not isinstance(value, str) or not value or "\\" in value:
        return False
    path = PurePosixPath(value)
    return (
        not path.is_absolute()
        and path.as_posix() == value
        and all(part not in {".", ".."} for part in path.parts)
    )


def _file_sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    except OSError:
        return None
