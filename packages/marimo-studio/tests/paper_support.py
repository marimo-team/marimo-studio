"""A workspace whose `paper` view renders a Typst document from source `lab`."""

from __future__ import annotations

from pathlib import Path

from marimo_studio._providers.builtin.typst import provider

from .provider_test_support import provider_starter_context


def paper_workspace(
    root: Path, notebook: str, main: str, *, lab: str = "", theory: str | None = None
) -> Path:
    """Write a workspace to `root` with the views `paper` and `plain`.

    Both read `notebook`, saved as `lab.py`, through source `lab`, to which
    `lab` adds settings. `main` is the paper's Typst source, and `plain`
    shows the cell `answer` and renders nothing. `theory`, when given, adds
    settings to a second source of the paper, a copy of the same notebook
    saved as `theory.py`.
    """
    root.mkdir(parents=True, exist_ok=True)
    second = ""
    if theory is not None:
        second = f'[sources.theory]\nnotebook = "theory.py"\n{theory}'
        (root / "theory.py").write_text(notebook, encoding="utf-8")
    (root / "studio.toml").write_text(
        f'title = "Lab"\ndefault = "paper"\n[sources.lab]\nnotebook = "lab.py"\n{lab}'
        f"{second}",
        encoding="utf-8",
    )
    (root / "lab.py").write_text(notebook, encoding="utf-8")
    starter = provider.starters()[0]
    paper = root / "views" / "paper"
    plan = provider.create(
        starter, provider_starter_context(root, view_name="paper", starter=starter)
    )
    for relative, content in plan.files.items():
        path = paper.joinpath(*relative.parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (paper / "main.typ").write_text(main, encoding="utf-8")
    _manifest(paper, "marimo-studio/typst", "[]")
    if theory is not None:
        with (paper / "view.toml").open("a", encoding="utf-8") as manifest:
            manifest.write("[sources.theory]\ncapabilities = []\n")
    plain = root / "views" / "plain"
    plain.mkdir(parents=True)
    _manifest(plain, "marimo-studio/vanilla", '["values"]')
    (plain / "index.html").write_text(
        "<!doctype html><html><head><title>Plain</title></head>"
        '<body><main id="app-shell"><marimo-cell name="answer"></marimo-cell>'
        '<span mo-value="value"></span></main></body></html>',
        encoding="utf-8",
    )
    return root


def _manifest(page: Path, provider_id: str, capabilities: str) -> None:
    (page / "view.toml").write_text(
        f'schema = 2\nprovider = "{provider_id}"\n'
        f"[sources.lab]\ncapabilities = {capabilities}\n",
        encoding="utf-8",
    )
