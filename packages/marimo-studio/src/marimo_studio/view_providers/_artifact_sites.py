"""Derive artifact sites from provider projection sites and render reads."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from marimo_studio._host.references import WILDCARD, bind
from marimo_studio._host.values import DATA_ACCEPT, DISPLAY_ACCEPT
from marimo_studio.view_providers._records import (
    ProjectInspection,
    ProjectionKind,
    ProjectionSite,
    Render,
    Size,
    SourceLocation,
)

SITE_ATTRIBUTE = "data-marimo-studio-site"
# A render reads each value as JSON, with tables as rows and dates as text.
JSON_ACCEPT = ("application/json",)


@dataclass(frozen=True)
class ArtifactSite:
    """One artifact-local projection site with its Studio-assigned identity.

    A page element's site has no ``render``. A render read's site names the source
    of its render, such as ``main.typ``, and reads its one target on its own
    terms: an output in the first of ``accept`` the value supports, drawn at
    ``size`` when the build measured one, and a value as ``JSON_ACCEPT``, with
    tables as rows. A page output site with ``accept`` reads an image, and
    without it marimo's native output. ``targets`` holds references, or, for an
    element that selects its target at runtime, the wildcard that bounds it.
    """

    id: str
    kind: ProjectionKind
    source: SourceLocation
    targets: tuple[str, ...] | str
    accept: tuple[str, ...] = ()
    size: Size | None = None
    render: PurePosixPath | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "source": self.source.to_dict(),
            "targets": (
                self.targets if isinstance(self.targets, str) else list(self.targets)
            ),
            "accept": list(self.accept),
            "size": (
                {"width": self.size.width, "height": self.size.height}
                if self.size is not None
                else None
            ),
            "render": self.render.as_posix() if self.render is not None else None,
        }


def _site_id(*identity: object) -> str:
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":"))
    return f"site-{hashlib.sha256(encoded.encode()).hexdigest()}"


def artifact_sites(
    sites: tuple[ProjectionSite, ...],
) -> tuple[ArtifactSite, ...]:
    """Assign stable IDs to sites in the order the provider reported them.

    The identity omits the source position, so an element keeps its ID when it
    moves inside its file. Elements sharing a path, kind, and target set are
    numbered by their position in that file.
    """
    ordered = sorted(
        range(len(sites)),
        key=lambda index: (
            sites[index].source.path.as_posix(),
            sites[index].offset,
        ),
    )
    occurrences: dict[
        tuple[PurePosixPath, ProjectionKind, tuple[str, ...] | str], int
    ] = {}
    identities: dict[int, str] = {}
    for index in ordered:
        site = sites[index]
        targets = (
            site.targets
            if isinstance(site.targets, str)
            else tuple(sorted(site.targets))
        )
        key = (site.source.path, site.kind, targets)
        occurrence = occurrences.get(key, 0)
        occurrences[key] = occurrence + 1
        identities[index] = _site_id(
            "host",
            site.source.path.as_posix(),
            site.kind,
            targets,
            occurrence,
        )
    return tuple(
        ArtifactSite(
            id=identities[index],
            kind=site.kind,
            source=site.source,
            targets=site.targets,
            accept=site.accept,
        )
        for index, site in enumerate(sites)
    )


def render_sites(
    renders: tuple[Render, ...],
    output_sizes: Mapping[PurePosixPath, Mapping[str, Size]] | None = None,
) -> tuple[ArtifactSite, ...]:
    """Return one site per target each render reads, at its first read.

    Values read as JSON, and each output reads at the size the build measured
    for its render. Read IDs use their own namespace per render, so they
    never match a projection site's or another render's.
    """
    sites: dict[tuple[PurePosixPath, ProjectionKind, str], ArtifactSite] = {}

    def add(
        render: Render,
        kind: ProjectionKind,
        target: str,
        source: SourceLocation,
        accept: tuple[str, ...],
        size: Size | None = None,
    ) -> None:
        name = render.source
        if (name, kind, target) not in sites:
            sites[name, kind, target] = ArtifactSite(
                id=_site_id("read", name.as_posix(), kind, target),
                kind=kind,
                source=source,
                targets=(target,),
                accept=accept,
                size=size,
                render=name,
            )

    for render in renders:
        sizes = (output_sizes or {}).get(render.source, {})
        for value in render.values:
            add(render, "value", value.target, value.source, JSON_ACCEPT)
        for output in render.outputs:
            add(
                render,
                "output",
                output.target,
                output.source,
                output.accept,
                sizes.get(output.target),
            )
        for cell in render.cells:
            add(render, "cell", cell.target, cell.source, cell.accept)
    return tuple(sites.values())


def literal_targets(site: ArtifactSite) -> tuple[str, ...]:
    """The targets the page names, or none when it selects them at runtime."""
    return () if isinstance(site.targets, str) else site.targets


def source_sites(
    sites: Iterable[ArtifactSite],
    source: str | None,
    sources: Collection[str | None],
) -> tuple[ArtifactSite, ...]:
    """The sites that read ``source``, with its targets named as it names them.

    ``sources`` holds every source of the view, or ``None`` alone for a view
    over its own notebook. Code that works on one notebook takes these sites,
    so it handles local targets and never sees another notebook's.
    """
    narrowed: list[ArtifactSite] = []
    for site in sites:
        if isinstance(site.targets, str):
            if bind(site.targets, sources).source == source:
                narrowed.append(replace(site, targets=WILDCARD))
            continue
        bound = (bind(target, sources) for target in site.targets)
        targets = tuple(
            dict.fromkeys(item.target for item in bound if item.source == source)
        )
        if targets:
            narrowed.append(replace(site, targets=targets))
    return tuple(narrowed)


def page_sites(sites: Iterable[ArtifactSite]) -> tuple[ArtifactSite, ...]:
    """Return the sites of the page's own elements, without render reads."""
    return tuple(site for site in sites if site.render is None)


def read_sites(
    sites: Iterable[ArtifactSite], render: PurePosixPath
) -> tuple[ArtifactSite, ...]:
    """Return the sites the render of ``render`` reads, in declaration order."""
    return tuple(site for site in sites if site.render == render)


def read_accept(site: ArtifactSite) -> tuple[str, ...]:
    """The media types ``site`` reads its targets in, in order: a render read
    its own list, a page value element ``DATA_ACCEPT``, and a page output element
    its ``accept`` or ``DISPLAY_ACCEPT``."""
    if site.render is not None:
        return site.accept
    if site.kind == "value":
        return DATA_ACCEPT
    return site.accept or DISPLAY_ACCEPT


def output_accept(sites: Iterable[ArtifactSite]) -> dict[str, tuple[str, ...]]:
    """Return the image types a page reads each literal output target in.

    Inspection gives every literal page output element of a target the same list,
    and an element that selects its target at runtime declares none. An empty list
    reads marimo's native output. Render reads keep their own lists.
    """
    accept: dict[str, tuple[str, ...]] = {}
    for site in page_sites(sites):
        if site.kind == "output":
            for target in literal_targets(site):
                accept.setdefault(target, site.accept)
    return accept


def inspection_sites(inspection: ProjectInspection) -> tuple[ArtifactSite, ...]:
    """Return the sites a view built from this inspection publishes."""
    return (*artifact_sites(inspection.sites), *render_sites(inspection.renders))
