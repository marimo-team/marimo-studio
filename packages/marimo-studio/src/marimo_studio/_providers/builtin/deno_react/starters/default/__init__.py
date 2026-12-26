"""Define the notebook-populated React application starter."""

from __future__ import annotations

from importlib import resources
from pathlib import PurePosixPath

from marimo_studio._providers.builtin._deno.starters import (
    PAGE_API,
    page_api,
    typescript_string_array,
)
from marimo_studio.view_providers import (
    PackagedStarter,
    ProviderStarter,
    StarterContext,
    StarterMarkers,
)

_HOSTS_MARKER = "STARTER_NOTEBOOK_CELL_HOSTS_TSX"
_DOCUMENTS = (
    PurePosixPath("AGENTS.md"),
    PurePosixPath("src/App.tsx"),
    PurePosixPath("src/marimo-studio.d.ts"),
    PAGE_API,
    PurePosixPath("src/lib/use-notebook-value.ts"),
    PurePosixPath("src/main.tsx"),
    PurePosixPath("src/index.html"),
    PurePosixPath("src/style.css"),
    PurePosixPath("deno.json"),
    PurePosixPath("deno.lock"),
)


def _markers(context: StarterContext) -> StarterMarkers:
    targets = context.output_cells
    hosts = (
        "{"
        + typescript_string_array(
            tuple(target.target for target in targets),
            indent="      ",
        )
        + ".map((name) => <marimo-cell key={name} name={name} />)}"
        if targets
        else ""
    )
    return StarterMarkers(
        values={
            _HOSTS_MARKER: hosts,
        },
        cell_targets=targets,
    )


starter = PackagedStarter(
    info=ProviderStarter(
        key="default",
        title="React",
        summary=(
            "A TypeScript React app with every notebook output in place, plus a "
            "hook that reads live notebook values."
        ),
        documents=_DOCUMENTS,
        homepage="https://react.dev",
        format="Web app",
        icon=resources.files(__name__).joinpath("icon.svg").read_text("utf-8"),
        preview=resources.files(__name__).joinpath("preview.webp").read_bytes(),
        capabilities=("run", "controls", "values"),
    ),
    package=__name__,
    shared=page_api(),
    markers=_markers,
)
