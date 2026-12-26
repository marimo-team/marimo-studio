"""Run every built-in provider through the public provider check."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from importlib.metadata import EntryPoint, entry_points
from pathlib import PurePosixPath

import pytest

from marimo_studio._providers.host.identity import BUILTIN_PROVIDER_REQUIREMENTS
from marimo_studio._providers.host.registry import (
    ENTRY_POINT_GROUP,
    ProviderCandidate,
    ProviderRegistry,
    provider_registry,
    selected_registry,
)
from marimo_studio.view_providers.testing import check_provider

# Selects the test profile that installs each provider's external tool.
_PROFILES = {
    "latex": pytest.mark.pixi,
    "notebook-kit": pytest.mark.deno,
    "quarto": pytest.mark.pixi,
    "react": pytest.mark.deno,
    "svelte": pytest.mark.deno,
}
_BUILTIN = {
    point.name: point
    for point in entry_points(group=ENTRY_POINT_GROUP)
    if point.dist is not None and point.dist.name == "marimo-studio"
}


@contextmanager
def _separate_distribution(point: EntryPoint) -> Generator[str]:
    """Load ``point`` from another distribution, in an isolated worker process."""
    candidate = ProviderCandidate(point.name, "acme-split", "1.0.0", point)
    with selected_registry(ProviderRegistry((candidate,), isolate_operations=True)):
        yield candidate.key


def _cases() -> list[object]:
    return [
        pytest.param(
            name,
            placement,
            id=f"{name}-{placement}",
            marks=[
                *([_PROFILES[name]] if name in _PROFILES else []),
                pytest.mark.native_process,
                pytest.mark.xdist_group("builtin-contract"),
            ],
        )
        for name in sorted(_BUILTIN)
        for placement in ("builtin", "separate")
    ]


def test_every_builtin_provider_declares_its_requirement() -> None:
    assert set(BUILTIN_PROVIDER_REQUIREMENTS) == {
        f"marimo-studio/{name}" for name in _BUILTIN
    }


_DOCUMENT_ENTRIES = {
    "latex": PurePosixPath("main.tex"),
    "typst": PurePosixPath("main.typ"),
}


@pytest.mark.parametrize(("name", "placement"), _cases())
def test_builtin_provider_passes_the_provider_check(name: str, placement: str) -> None:
    availability = provider_registry().get(f"marimo-studio/{name}").availability()
    if not availability.available:
        pytest.skip(f"{name} is unavailable: {availability.reason}")
    selected = (
        _separate_distribution(_BUILTIN[name])
        if placement == "separate"
        else nullcontext(f"marimo-studio/{name}")
    )

    with selected as key:
        views = check_provider(key, values={"report": {"total": 7}, "metric": 7})

    for view in views:
        assert view.published, view.starter
        assert view.warnings == (), view.starter
        for render in view.renders.values():
            assert render.files[render.main][:5] in {b"%PDF-", b"<svg ", b"\x89PNG\r"}
        if name in _DOCUMENT_ENTRIES:
            document = view.renders[_DOCUMENT_ENTRIES[name]]
            assert document.main == PurePosixPath("main.pdf")
            assert document.media_types[document.main] == "application/pdf"


HOSTS = """<span mo-value="report.total"></span>
<span mo-value="lab:report.total"></span>
<marimo-output value='lab:report["a:b"]'></marimo-output>
<marimo-cell name="summary"></marimo-cell>
<marimo-cell name="lab:summary"></marimo-cell>"""
JSX = HOSTS.replace("'lab:report[\"a:b\"]'", "{'lab:report[\"a:b\"]'}")
# A document of each provider that reads one name from both notebooks.
_BOTH = {
    "latex": {
        "main.tex": r"""\documentclass{article}
\usepackage[french]{babel}
\usepackage{marimo}
\newcommand{\strong}[1]{\textbf{\marimonum{#1}}}
\begin{document}
\marimoregion{report.total}{\marimonum{report.total}}
\marimoregion{lab:report.total}{\marimovalue{lab:report.total}}
\strong{lab:report.total}
\begin{tabular}{l}
\marimorows{lab:report.rows}{\marimovalue{#1.name} \\}
\end{tabular}
\end{document}
"""
    },
    "notebook-kit": {
        "src/index.html": "<!doctype html>\n<notebook><title>Both</title>\n"
        f'<script id="1" type="text/html">{HOSTS}</script>\n</notebook>\n'
    },
    "quarto": {
        "index.qmd": '---\ntitle: Both\n---\n\n{{< marimo value="report.total" >}} and '
        '{{< marimo value="lab:report.total" >}}\n\n{{< marimo cell="lab:summary" >}}\n'
    },
    "react": {
        "src/App.tsx": '/// <reference path="./marimo-studio.d.ts" />\n'
        "export const App = () => (\n"
        f'<main id="app-shell">{JSX}</main>\n);\nexport default App;\n'
    },
    "svelte": {"src/App.svelte": f'<main id="app-shell">{HOSTS}</main>\n'},
    "typst": {
        "main.typ": """#import "marimo.typ": marimo_region, marimo_value
#marimo_region("report.total")[#marimo_value("report.total")]
#marimo_region("lab:report.total")[#marimo_value("lab:report.total")]
#marimo_value("lab:report.rows", default: ((name: "none"),)).first().name
"""
    },
    "vanilla": {
        "index.html": "<!doctype html><html><head><title>Both</title></head>"
        f'<body><main id="app-shell">{HOSTS}</main></body></html>'
    },
}


def test_every_builtin_provider_has_a_document_that_reads_two_notebooks() -> None:
    assert _BOTH.keys() == _BUILTIN.keys()


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(
            name,
            marks=[
                *([_PROFILES[name]] if name in _PROFILES else []),
                pytest.mark.native_process,
                pytest.mark.xdist_group("builtin-contract"),
            ],
        )
        for name in sorted(_BUILTIN)
    ],
)
def test_a_builtin_provider_reads_one_name_from_two_notebooks(name: str) -> None:
    availability = provider_registry().get(f"marimo-studio/{name}").availability()
    if not availability.available:
        pytest.skip(f"{name} is unavailable: {availability.reason}")

    (view, *_) = check_provider(
        f"marimo-studio/{name}",
        sources=["lab"],
        files=_BOTH[name],
        values={
            "report": {"total": 7},
            "report.total": 7,
            "lab:report.total": 8,
            "lab:report.rows": [{"name": "north"}],
        },
    )

    assert view.warnings == ()
    if view.renders:
        (render,) = view.renders.values()
        assert render.files[render.main][:5] == b"%PDF-"
        assert render.warnings == ()
        assert {read for region in render.regions for read in region.reads} >= {
            "report.total",
            "lab:report.total",
        }
    else:
        page = b"".join(view.published.values())
        assert b"lab:report.total" in page
        assert b"lab:summary" in page
