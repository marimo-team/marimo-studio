"""Define the notebook-populated Svelte application starter."""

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

_HOSTS_MARKER = "STARTER_NOTEBOOK_CELL_HOSTS_SVELTE"
_DOCUMENTS = (
    PurePosixPath("AGENTS.md"),
    PurePosixPath("src/App.svelte"),
    PurePosixPath("src/app.d.ts"),
    PAGE_API,
    PurePosixPath("src/lib/notebook-value.ts"),
    PurePosixPath("src/main.ts"),
    PurePosixPath("src/index.html"),
    PurePosixPath("src/style.css"),
    PurePosixPath("src/vite-env.d.ts"),
    PurePosixPath("package.json"),
    PurePosixPath("deno.json"),
    PurePosixPath("vite.config.ts"),
    PurePosixPath("svelte.config.js"),
    PurePosixPath("tsconfig.json"),
    PurePosixPath("deno.lock"),
)


def _markers(context: StarterContext) -> StarterMarkers:
    targets = context.output_cells
    hosts = (
        "{#each "
        + typescript_string_array(
            tuple(target.target for target in targets),
            indent="      ",
        )
        + " as name}\n"
        + "        <marimo-cell {name}></marimo-cell>\n"
        + "      {/each}"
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
        title="Svelte",
        summary=(
            "A TypeScript Svelte app with every notebook output in place, plus "
            "a store that reads live notebook values."
        ),
        documents=_DOCUMENTS,
        homepage="https://svelte.dev",
        format="Web app",
        icon=resources.files(__name__).joinpath("icon.svg").read_text("utf-8"),
        preview=resources.files(__name__).joinpath("preview.webp").read_bytes(),
        capabilities=("run", "controls", "values"),
    ),
    package=__name__,
    shared=page_api(),
    markers=_markers,
)
