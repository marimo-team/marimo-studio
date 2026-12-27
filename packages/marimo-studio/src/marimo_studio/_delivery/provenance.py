"""What a folder of every view was made from, for `provenance.json`.

Each view's recordings come from the notebooks and recording plans as they were
when the export started. A file that changes before the folder is complete, or
a running notebook edited between the recordings of two views, fails the
export.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TypeAlias

from marimo_export.recording import Recording

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery.pages.html import EXPORT_ROOT
from marimo_studio._filesystem.files import FileTree
from marimo_studio._views.plan import plan_path
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import ExportError

PROVENANCE = PurePosixPath(EXPORT_ROOT) / "provenance.json"

Files: TypeAlias = Mapping[str | None, Path]
"""The notebook file of each source an export runs, by source."""


@dataclass(frozen=True)
class _File:
    path: str
    sha256: str
    identity: tuple[int, int, int, int]

    @classmethod
    def read(cls, root: Path, path: Path) -> _File | None:
        tree = FileTree(root)
        digest = hashlib.sha256()
        try:
            with tree.reader(path) as (stream, stat):
                for chunk in iter(partial(stream.read, 1024 * 1024), b""):
                    digest.update(chunk)
        except FileNotFoundError:
            return None
        except OSError as error:
            raise ExportError(f"Could not verify {path}: {error}") from error
        return cls(
            path.relative_to(tree.root).as_posix(),
            digest.hexdigest(),
            (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns),
        )


def _record(file: _File | None) -> dict[str, str] | None:
    return None if file is None else {"path": file.path, "sha256": file.sha256}


@dataclass(frozen=True)
class _Inputs:
    notebooks: Mapping[str | None, _File | None]
    plans: Mapping[tuple[str, str | None], _File | None]

    @classmethod
    def read(
        cls, studio: StudioWorkspace, leases: Mapping[str, ArtifactLease], files: Files
    ) -> _Inputs:
        return cls(
            {source: _File.read(studio.root, file) for source, file in files.items()},
            {
                (view, source): _File.read(root, root / plan_path(source))
                for view, lease in leases.items()
                for root in (studio.views[view].root,)
                for source in lease.artifact.sources
            },
        )


@dataclass
class Provenance:
    """The record of one export of every view. Construct it before the first
    recording. Reads files, so call it from a worker thread."""

    studio: StudioWorkspace
    leases: Mapping[str, ArtifactLease]
    files: Files
    _inputs: _Inputs = field(init=False)
    _etags: dict[str | None, str] = field(default_factory=dict, init=False)
    _recordings: dict[str, dict[str, object]] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        self._inputs = _Inputs.read(self.studio, self.leases, self.files)

    def recorded(
        self, view: str, source: str | None, path: PurePosixPath, recording: Recording
    ) -> None:
        """Add a view's recording of `source`, which the folder holds at
        `path`. Raises `ExportError` when another view recorded a different
        document."""
        etag = recording.provenance.document_etag
        if etag is None:
            raise ExportError(f"{_named(source)} has no recorded document revision")
        if self._etags.setdefault(source, etag) != etag:
            raise _changed(source, "notebook document")
        self._recordings.setdefault(view, {})[source or ""] = {
            "path": f"{path}/",
            "states": len(recording.states),
            "plan": _record(self._inputs.plans[view, source]),
        }

    def encode(self) -> bytes:
        """The file's bytes. Raises `ExportError` when a notebook or a plan
        changed since the export started."""
        current = _Inputs.read(self.studio, self.leases, self.files)
        for source, file in self._inputs.notebooks.items():
            if file != current.notebooks[source]:
                raise _changed(source, str(self.files[source].name))
        for (view, source), file in self._inputs.plans.items():
            if file != current.plans[view, source]:
                raise _changed(source, f"{plan_path(source)} of {view}")
        document = {
            "schema": 1,
            "default_view": self.studio.default_view,
            "sources": {
                source or "": {
                    "notebook": _record(self._inputs.notebooks.get(source)),
                    "document_etag": etag,
                }
                for source, etag in self._etags.items()
            },
            "views": {
                view: {
                    "artifact_revision": lease.artifact.artifact_revision,
                    "recordings": self._recordings.get(view, {}),
                }
                for view, lease in self.leases.items()
            },
        }
        return (json.dumps(document, indent=2) + "\n").encode()


def _named(source: str | None) -> str:
    return "The notebook" if source is None else f"Notebook {source!r}"


def _changed(source: str | None, what: str) -> ExportError:
    return ExportError(
        f"{_named(source)} changed during the export: {what}",
        hint="Wait for edits to finish, then export again.",
    )
