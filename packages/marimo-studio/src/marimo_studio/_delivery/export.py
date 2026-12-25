"""Write one view as a folder of static files.

`write_export` lays out the folder an export commits. A `snapshot` host
answers the page from the marimo-export recording at the folder's root:

```text
recording.json                      the recording's manifest
states/<sha256>.json                one recorded state
media/<sha256>                      recorded values, files, and rendered files
index.html                          the entry document, see `snapshot_document`
<artifact files>                    the view's public files, at their paths
_marimo-studio/assets/...           the page runtime and marimo's renderer
@file/..., public/...               the files recorded outputs reference
```

marimo's renderer loads a widget's module only from a `./@file/` path, so
the files the recording holds by digest are also copied to their paths.

A `browser` host runs the notebook in the page:

```text
index.html                         the entry document, see `browser_document`
<artifact files>                   the view's public files, at their paths
_marimo-studio/assets/...          the page runtime, its worker, marimo's renderer
_marimo-studio/assets/wheels/...   the marimo wheel the worker installs
_marimo-studio/browser/...         the configuration: notebook source and grant
```

Every URL in it is relative, so the folder works below any path prefix of
any static file server. The folder is written to a staging directory beside
the destination and renamed into place, so a failed export leaves the
previous folder as it was. A `snapshot` export's staging directory is the one
marimo-export's recorder published, `recording_directory`.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from marimo_export.recording import Recording

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery.pages.assets import browser_assets_path, page_assets
from marimo_studio._delivery.pages.browser import BrowserWheel
from marimo_studio._delivery.pages.html import (
    BROWSER_CONFIGURATION,
    EXPORT_ASSETS,
    browser_document,
    snapshot_document,
)
from marimo_studio._delivery.recording import ExportWarning
from marimo_studio._filesystem.errors import UnsafePathError
from marimo_studio._filesystem.files import ConditionalWriteError, FileTree, Version
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace.site import Site
from marimo_studio.errors import ExportError

ENTRY = PurePosixPath("index.html")


@dataclass(frozen=True)
class ExportResult:
    """One committed export: where it is, what it holds, and the parts of
    the page that show a problem, as the live page showed them."""

    notebook: Path
    view: str
    revision: str
    output: Path
    files: int
    size: int
    warnings: tuple[ExportWarning, ...]

    @property
    def entrypoint(self) -> Path:
        return self.output / ENTRY

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "notebook": str(self.notebook),
            "view": self.view,
            "revision": self.revision,
            "output": str(self.output),
            "entrypoint": str(self.entrypoint),
            "files": self.files,
            "bytes": self.size,
            "warnings": [warning.to_dict() for warning in self.warnings],
        }


@dataclass(frozen=True)
class ExportDestination:
    path: Path
    force: bool
    empty: Version | None


def destination(
    output: Path, studio: StudioWorkspace, *, force: bool
) -> ExportDestination:
    """The resolved directory an export of `studio`'s view may replace."""
    return _destination(
        output,
        force,
        (
            studio.notebook,
            studio.view_root,
            *(project.root for project in studio.views.values()),
        ),
    )


def site_destination(output: Path, site: Site, *, force: bool) -> ExportDestination:
    """The resolved directory an export of `site` may replace."""
    return _destination(
        output,
        force,
        (
            site.root,
            *(project.root for project in site.views.values()),
        ),
    )


def _destination(
    output: Path, force: bool, protected: Iterable[Path]
) -> ExportDestination:
    """Resolve an export directory that replaces no source.

    Raises `ExportError` for a symlink, a filesystem root, the home
    directory, a path that contains or sits within an export source, a file,
    and a non-empty directory unless `force` is set.
    """
    expanded = output.expanduser()
    if expanded.is_symlink():
        raise ExportError(f"The export destination is a symlink: {expanded}")
    resolved = expanded.resolve()
    if resolved == Path(resolved.anchor) or resolved == Path.home().resolve():
        raise ExportError(f"Choose a dedicated export directory, not {resolved}")
    for source in (*protected, browser_assets_path()):
        source = source.resolve()
        if source == resolved or source.is_relative_to(resolved):
            raise ExportError(f"The export destination contains {source}")
        if resolved.is_relative_to(source):
            raise ExportError(
                f"The export destination is inside {source}",
                hint=(
                    f"Choose an output directory outside {source}, because the "
                    "export copies that folder's files and would copy itself."
                ),
            )
    if resolved.exists() and not resolved.is_dir():
        raise ExportError(f"The export destination is not a directory: {resolved}")
    empty = None
    if resolved.is_dir() and not force:
        tree = FileTree(resolved.parent)
        empty = tree.version(resolved)
        if any(resolved.iterdir()):
            raise ExportError(
                f"The export destination is not empty: {resolved}",
                hint="Pass --force to replace it, or choose an empty directory.",
            )
    return ExportDestination(resolved, force, empty)


def _page_files(
    lease: ArtifactLease, document: Callable[[str, str, Mapping[str, str]], str]
) -> Iterable[tuple[PurePosixPath, bytes]]:
    """The artifact's public files, its entry document as `document` writes
    it, and the page assets.

    Raises `ExportError` when the artifact has an `index.html` that is not
    its entry document, since the entry document takes that path.
    """
    artifact = lease.artifact
    for item in artifact.files:
        if item.path == artifact.document:
            continue
        if item.path == ENTRY:
            raise ExportError(
                f"The view's entry document is {artifact.document}, and its "
                f"{ENTRY} would take the entry document's place in the export"
            )
        yield item.path, lease.read_bytes(item.path)
    entry = document(
        lease.read_text(artifact.document),
        artifact.artifact_revision,
        artifact.declared.variables,
    )
    yield ENTRY, entry.encode()
    assets = browser_assets_path()
    for path in page_assets(assets):
        yield PurePosixPath(EXPORT_ASSETS) / path, (assets / path).read_bytes()


def browser_files(
    lease: ArtifactLease, configuration: bytes, marimo: BrowserWheel
) -> Iterable[tuple[PurePosixPath, bytes]]:
    """Each file of the export folder of a view whose notebook runs in the
    browser, with `configuration` encoded and the wheel `marimo` names."""
    yield from _page_files(lease, browser_document)
    wheel = PurePosixPath(EXPORT_ASSETS) / marimo.path
    yield wheel, (browser_assets_path() / marimo.path).read_bytes()
    yield PurePosixPath(BROWSER_CONFIGURATION), configuration


def snapshot_files(lease: ArtifactLease) -> Iterable[tuple[PurePosixPath, bytes]]:
    """Each file of a `snapshot` export folder beside its recording."""
    return _page_files(lease, snapshot_document)


def recorded_files(recording: Recording) -> Iterator[tuple[PurePosixPath, bytes]]:
    """Each file the outputs of `recording`'s states reference, at its path
    relative to the entry document, such as `@file/1024-chart.png`.

    Raises `ExportError` when two states hold different bytes at one path.
    """
    held: dict[str, bytes] = {}
    for entry in recording.states:
        state = recording.state(entry.names[0])
        for path in state.file_paths:
            data = state.file(path).bytes
            digest = hashlib.sha256(data).digest()
            seen = held.get(path)
            if seen is None:
                held[path] = digest
                yield PurePosixPath(path), data
            elif seen != digest:
                raise ExportError(
                    f"Two recorded states hold different bytes at {path}, which "
                    "one export folder cannot serve",
                    hint="Give the file a name that differs by state.",
                )


def recording_directory(output: Path) -> Path:
    """A new path beside `output` for the recorder to publish a recording
    to, which `write_export` then completes and renames into place."""
    return output.parent / f".{output.name}.{secrets.token_hex(6)}.recording"


def stage_files(staging: Path, files: Iterable[tuple[PurePosixPath, bytes]]) -> None:
    """Add files to an export's staging directory, preserving occupied paths."""
    for path, data in files:
        target = staging.joinpath(*path.parts)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(data)
        except (FileExistsError, NotADirectoryError) as error:
            raise ExportError(
                f"The export path {path} is already occupied",
                hint="Rename the view's file or give the recorded file another name.",
            ) from error


def write_export(
    destination: ExportDestination,
    files: Iterable[tuple[PurePosixPath, bytes]],
    *,
    staging: Path | None = None,
) -> tuple[int, int]:
    """Write `files` to a staging directory beside `destination`, then rename it
    into place, replacing a directory there. `staging`, when given, is a
    directory beside `output` that already holds part of the folder, which
    `files` may not overwrite. Returns the number of files in the folder and
    their bytes. On failure, `destination` keeps what it held and the staging
    directory is removed.

    Raises `ExportError` for a file at a path the recording holds or a
    destination that conflicts with publication. Force permits replacing a
    directory.
    """
    output = destination.path
    output.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(6)
    if staging is None:
        staging = output.parent / f".{output.name}.{token}.staging"
        staging.mkdir()
    try:
        stage_files(staging, files)
        count = size = 0
        for item in staging.rglob("*"):
            if item.is_file():
                count += 1
                size += item.stat().st_size
        if destination.force:
            _replace(staging, output, token)
        else:
            _publish(staging, destination)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return count, size


def _publish(staging: Path, destination: ExportDestination) -> None:
    output = destination.path
    tree = FileTree(output.parent, anchored=True)
    removed = False
    try:
        if destination.empty is not None:
            tree.remove(output, expect=destination.empty)
            removed = True
        try:
            tree.publish(staging, output)
        except BaseException:
            if removed:
                with suppress(OSError):
                    tree.create_directory(output)
            raise
    except (ConditionalWriteError, FileExistsError) as error:
        hint = "Pass --force to replace it, or choose an empty directory."
        if isinstance(error, ConditionalWriteError) and error.recovery is not None:
            hint = f"Recover the previous folder at {error.recovery}."
        raise ExportError(
            f"The export destination changed during export: {output}",
            hint=hint,
        ) from error


def _replace(staging: Path, output: Path, token: str) -> None:
    tree = FileTree(output.parent, anchored=True)
    try:
        original = tree.stat(output)
    except UnsafePathError as error:
        raise ExportError(f"The export destination is a symlink: {output}") from error
    if original is None:
        try:
            tree.publish(staging, output)
        except FileExistsError as error:
            raise ExportError(
                f"The export destination changed during export: {output}"
            ) from error
        return
    if not stat.S_ISDIR(original.st_mode):
        raise ExportError(f"The export destination is not a directory: {output}")

    previous = output.parent / f".{output.name}.{token}.previous"
    # The caller always cleans staging. Keep the old tree at a separate
    # recovery path until we have checked the identity of the swapped entry.
    incoming = staging.stat()
    tree.publish(staging, previous)
    try:
        exchanged = tree.exchange(previous, output)
    except OSError as error:
        tree.remove(previous)
        raise ExportError(
            f"Could not replace the export at {output}: {error}"
        ) from error
    if exchanged:
        try:
            moved = tree.stat(previous)
        except UnsafePathError:
            moved = None
        if moved is not None and os.path.samestat(original, moved):
            tree.remove(previous)
            return
        changed = f"The export destination changed during export: {output}"
        try:
            current = tree.stat(output)
            if (
                current is not None
                and os.path.samestat(current, incoming)
                and tree.exchange(previous, output)
            ):
                recovered = tree.stat(previous)
                if recovered is not None and os.path.samestat(recovered, incoming):
                    tree.remove(previous)
                    raise ExportError(changed)
        except OSError as error:
            raise ExportError(
                changed, hint=f"Recover the previous entry at {previous}."
            ) from error
        raise ExportError(changed, hint=f"Recover the previous entry at {previous}.")

    tree.publish(previous, staging)
    try:
        tree.publish(output, previous)
    except (FileNotFoundError, FileExistsError) as error:
        raise ExportError(
            f"The export destination changed during export: {output}"
        ) from error
    try:
        moved = tree.stat(previous)
        if (
            moved is None
            or not stat.S_ISDIR(moved.st_mode)
            or not os.path.samestat(original, moved)
        ):
            raise ExportError(f"The export destination changed during export: {output}")
        tree.publish(staging, output)
    except (OSError, ExportError) as error:
        try:
            tree.publish(previous, output)
        except OSError as recovery:
            raise ExportError(
                f"The export destination changed during export: {output}",
                hint=f"Recover the previous entry at {previous}.",
            ) from recovery
        if isinstance(error, ExportError):
            raise
        raise ExportError(
            f"Studio could not publish the export to {output}: {error}"
        ) from error
    tree.remove(previous)
