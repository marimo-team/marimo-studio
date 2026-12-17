"""Define the LaTeX article starter."""

from __future__ import annotations

from importlib import resources
from pathlib import PurePosixPath

from marimo_studio._providers.builtin.latex._inputs import latex_text
from marimo_studio.view_providers import (
    PackagedStarter,
    ProviderStarter,
    SettingChoice,
    StarterContext,
    StarterMarkers,
    StarterSetting,
)

# The geometry package's names for the paper sizes the starter offers.
_GEOMETRY_PAPER = {"a4": "a4paper", "us-letter": "letterpaper"}


def _markers(context: StarterContext) -> StarterMarkers:
    return StarterMarkers(
        values={
            "STARTER_NOTEBOOK_LABEL_TEX": latex_text(context.notebook_label),
            "STARTER_VIEW_TITLE_TEX": latex_text(context.title),
            "STARTER_PAPER_TEX": _GEOMETRY_PAPER[str(context.settings["paper"])],
        },
        cell_targets=(),
    )


starter = PackagedStarter(
    info=ProviderStarter(
        key="default",
        title="LaTeX article",
        summary=(
            "A LaTeX article typeset to PDF that places notebook values and "
            "figures and renders again when the notebook changes."
        ),
        documents=(
            PurePosixPath("main.tex"),
            PurePosixPath("marimo.sty"),
            PurePosixPath("AGENTS.md"),
        ),
        homepage="https://www.latex-project.org",
        settings=(
            StarterSetting(
                key="paper",
                label="Paper size",
                help=(
                    "The page size of the PDF. main.tex passes it to the "
                    "geometry package."
                ),
                default="a4",
                choices=(
                    SettingChoice("a4", "A4"),
                    SettingChoice("us-letter", "US Letter"),
                ),
            ),
        ),
        format="PDF",
        icon=resources.files(__name__).joinpath("icon.svg").read_text("utf-8"),
        preview=resources.files(__name__).joinpath("preview.webp").read_bytes(),
        capabilities=("run", "values"),
    ),
    package=__name__,
    markers=_markers,
)
