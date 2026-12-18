"""Publish a site's pages and their scoped notebook recordings together."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath

import anyio

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery.export import (
    ENTRY,
    recorded_files,
    recording_directory,
    site_destination,
    stage_files,
    write_export,
)
from marimo_studio._delivery.pages.assets import (
    ASSETS_PATH,
    browser_assets_path,
    page_assets,
)
from marimo_studio._delivery.pages.html import site_document
from marimo_studio._delivery.published import grant_for
from marimo_studio._delivery.recording import Snapshot, record_source
from marimo_studio._filesystem.files import FileTree
from marimo_studio._workspace.site import Site
from marimo_studio.errors import ExportError

ASSETS = PurePosixPath(ASSETS_PATH.lstrip("/"))
PROVENANCE = PurePosixPath("_studio/provenance.json")
SOURCES = PurePosixPath("sources")


@dataclass(frozen=True)
class _InputRevision:
    path: str
    sha256: str
    identity: tuple[int, int, int, int]

    def provenance(self) -> dict[str, str]:
        return {"path": self.path, "sha256": self.sha256}


@dataclass(frozen=True)
class _SourceRevision:
    notebook: _InputRevision
    plan: _InputRevision | None


@dataclass(frozen=True)
class SiteExportResult:
    """One committed site export: where it is, each page's artifact
    revision, and what the folder holds. Its fields match `ExportResult`
    where they mean the same thing."""

    site: Path
    output: Path
    pages: Mapping[str, str]
    files: int
    size: int

    @property
    def entrypoint(self) -> Path:
        return self.output / ENTRY

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "site": str(self.site),
            "output": str(self.output),
            "entrypoint": str(self.entrypoint),
            "pages": [
                {"page": page, "revision": revision}
                for page, revision in self.pages.items()
            ],
            "files": self.files,
            "bytes": self.size,
            "warnings": [],
        }


async def export_site(
    site: Site,
    leases: Mapping[str, ArtifactLease],
    output: Path,
    *,
    force: bool,
    open_snapshot: Callable[[str, str], AbstractAsyncContextManager[Snapshot]],
) -> SiteExportResult:
    """Record each page's sources sequentially and publish the complete site."""
    target = await anyio.to_thread.run_sync(
        partial(site_destination, output, site, force=force)
    )
    aliases = sorted(
        {alias for lease in leases.values() for alias in lease.artifact.sources}
    )
    revisions = await anyio.to_thread.run_sync(_source_revisions, site, aliases)
    document_etags: dict[str, str] = {}
    pages: dict[str, object] = {}
    staging = recording_directory(target.path)
    await anyio.to_thread.run_sync(partial(staging.mkdir, parents=True))
    try:
        for page in site.pages:
            lease = leases[page]
            recordings = {}
            for alias in lease.artifact.sources:
                root = page / SOURCES / alias
                destination = staging / root
                await anyio.to_thread.run_sync(
                    partial(destination.parent.mkdir, parents=True, exist_ok=True)
                )
                async with open_snapshot(page, alias) as snapshot:
                    recorded = await record_source(
                        lease.artifact, page, alias, snapshot, destination
                    )
                recording = recorded.recording
                etag = recording.provenance.document_etag
                if etag is None:
                    raise ExportError(
                        f"Source {alias!r} has no recorded document revision"
                    )
                if document_etags.setdefault(alias, etag) != etag:
                    raise _changed(alias, "notebook document")
                await anyio.to_thread.run_sync(
                    stage_files,
                    staging,
                    ((root / path, data) for path, data in recorded_files(recording)),
                )
                recordings[alias] = {
                    "path": f"{root}/",
                    "states": len(recording.states),
                }
            pages[page] = {
                "artifact_revision": lease.artifact.artifact_revision,
                "recordings": recordings,
            }

        def files() -> Iterator[tuple[PurePosixPath, bytes]]:
            yield from _site_files(site, leases)
            current = _source_revisions(site, aliases)
            for alias, revision in revisions.items():
                if revision.notebook != current[alias].notebook:
                    raise _changed(alias, revision.notebook.path)
                if revision.plan != current[alias].plan:
                    raise _changed(alias, f"states.{alias}.yaml")
            provenance = {
                "schema": 1,
                "default_page": site.default_view,
                "sources": {
                    alias: {
                        "notebook": revision.notebook.provenance(),
                        "plan": None
                        if revision.plan is None
                        else revision.plan.provenance(),
                        "document_etag": document_etags[alias],
                    }
                    for alias, revision in revisions.items()
                },
                "pages": pages,
            }
            yield PROVENANCE, (json.dumps(provenance, indent=2) + "\n").encode()

        count, size = await anyio.to_thread.run_sync(
            partial(write_export, target, files(), staging=staging)
        )
        return SiteExportResult(
            site=site.root,
            output=target.path,
            pages={
                page: leases[page].artifact.artifact_revision for page in site.pages
            },
            files=count,
            size=size,
        )
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(
                partial(shutil.rmtree, staging, ignore_errors=True)
            )


def _source_revisions(site: Site, aliases: list[str]) -> dict[str, _SourceRevision]:
    tree = FileTree(site.root)
    revisions = {}
    for alias in aliases:
        notebook = site.sources[alias].notebook
        if notebook is None:
            raise ExportError(f"Source {alias!r} needs a notebook file for site export")
        plan = site.root / f"states.{alias}.yaml"
        try:
            notebook_revision = _input_revision(tree, notebook)
            try:
                plan_revision = _input_revision(tree, plan)
            except FileNotFoundError:
                plan_revision = None
        except OSError as error:
            raise ExportError(
                f"Could not verify the files for source {alias!r}: {error}"
            ) from error
        revisions[alias] = _SourceRevision(notebook_revision, plan_revision)
    return revisions


def _input_revision(tree: FileTree, path: Path) -> _InputRevision:
    digest = hashlib.sha256()
    with tree.reader(path) as (stream, stat):
        for chunk in iter(partial(stream.read, 1024 * 1024), b""):
            digest.update(chunk)
    return _InputRevision(
        path.relative_to(tree.root).as_posix(),
        digest.hexdigest(),
        (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns),
    )


def _changed(alias: str, what: str) -> ExportError:
    return ExportError(
        f"Source {alias!r} changed during site export: {what}",
        hint="Wait for edits to finish, then export the site again.",
    )


def _site_files(
    site: Site, leases: Mapping[str, ArtifactLease]
) -> Iterator[tuple[PurePosixPath, bytes]]:
    assets = browser_assets_path()
    for path in page_assets(assets):
        yield ASSETS / path, (assets / path).read_bytes()
    for page in site.pages:
        lease = leases[page]
        artifact = lease.artifact
        root = PurePosixPath(page)
        for item in artifact.files:
            if item.path == artifact.document:
                continue
            if item.path == ENTRY or item.path.is_relative_to(SOURCES):
                raise ExportError(
                    f"Page {page!r} uses a reserved export path: {item.path}"
                )
            yield root / item.path, lease.read_bytes(item.path)
        sources = {}
        for alias in artifact.sources:
            metadata: dict[str, object] = {"snapshot": f"./{SOURCES / alias}/"}
            variables = grant_for(artifact, alias).values.variables
            if variables:
                metadata["values"] = variables
            sources[alias] = metadata
        yield (
            root / ENTRY,
            site_document(
                lease.read_text(artifact.document),
                site=site,
                page=page,
                root="./",
                sources=sources,
            ).encode(),
        )
    yield ENTRY, _redirect(site.default_view)


def _redirect(default_view: str) -> bytes:
    target = f"./{default_view}/"
    return (
        "<!doctype html>\n"
        '<html><head><meta charset="utf-8">'
        f'<meta http-equiv="refresh" content="0; url={target}">'
        f'<link rel="canonical" href="{target}">'
        f"<title>Redirecting to {target}</title></head>"
        f'<body><a href="{target}">Open the site</a></body></html>\n'
    ).encode()
