from __future__ import annotations

import os
import re
from collections.abc import Callable, MutableMapping
from pathlib import Path
from typing import Any

from marimo_studio._workspace.locations import CatalogLocations
from marimo_studio._workspace.project_manifest import (
    CatalogProject,
    ViewSource,
    load_view_project,
)
from marimo_studio.view_providers import ViewProject


def script_metadata(toml: str) -> str:
    """The PEP 723 ``script`` block that declares ``toml``.

    A block written at column 0 of a string literal is, to tools that read PEP
    723 metadata, the test module's own, so tests build the block here.
    """
    lines = (f"# {line}" if line else "#" for line in toml.splitlines())
    return "\n".join(("# /// script", *lines, "# ///")) + "\n"


def link_directory(target: Path, link: Path) -> None:
    """Point ``link`` at ``target`` as a symlink, or as a junction on Windows.

    Creating a junction needs no Windows privilege, unlike a symlink.
    """
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
        return
    link.symlink_to(target, target_is_directory=True)


def replace_app_shell(document: str, content: str) -> str:
    """Replace the authored contents of the single application shell."""
    opening = re.search(
        r'<main\b[^>]*\bid=["\']app-shell["\'][^>]*>',
        document,
    )
    if opening is None:
        raise AssertionError("Document has no #app-shell main element")
    closing = document.find("</main>", opening.end())
    if closing < 0:
        raise AssertionError("Document has no closing #app-shell tag")
    return (
        document[: opening.start()]
        + f'<main id="app-shell">{content}</main>'
        + document[closing + len("</main>") :]
    )


def empty_notebook_source() -> str:
    return (
        "import marimo\n"
        "\n"
        '__generated_with = "0.0.0"\n'
        "app = marimo.App()\n"
        "\n"
        "\n"
        'if __name__ == "__main__":\n'
        "    app.run()\n"
    )


def no_display_notebook_source() -> str:
    return (
        "import marimo\n"
        "\n"
        '__generated_with = "0.0.0"\n'
        'app = marimo.App(app_title="No display results")\n'
        "\n"
        "\n"
        "@app.cell\n"
        "def producer():\n"
        "    value = 1\n"
        "    return (value,)\n"
        "\n"
        "\n"
        "@app.cell\n"
        "def consumer(value):\n"
        "    hidden = value * 2\n"
        "    hidden;\n"
        "    return (hidden,)\n"
        "\n"
        "\n"
        "@app.cell(disabled=True)\n"
        "def disabled_output():\n"
        '    "Disabled output"\n'
        "    return\n"
        "\n"
        "\n"
        'if __name__ == "__main__":\n'
        "    app.run()\n"
    )


def notebook_source(marker: Path, *, dependencies: tuple[str, ...] = ()) -> str:
    metadata = ""
    if dependencies:
        values = ", ".join(f'"{dependency}"' for dependency in dependencies)
        metadata = (
            "# /// script\n"
            '# requires-python = ">=3.10"\n'
            f"# dependencies = [{values}]\n"
            "# ///\n"
        )
    return (
        f"{metadata}"
        "import marimo\n"
        "\n"
        '__generated_with = "0.0.0"\n'
        "app = marimo.App()\n"
        "\n"
        "\n"
        "@app.cell\n"
        "def _():\n"
        "    from pathlib import Path\n"
        f'    marker = Path(r"{marker}")\n'
        '    marker.write_text("executed", encoding="utf-8")\n'
        "    x = 2\n"
        "    return (x,)\n"
        "\n"
        "\n"
        "@app.cell\n"
        "def result(x):\n"
        "    doubled = x * 2\n"
        "    doubled\n"
        "    return (doubled,)\n"
        "\n"
        "\n"
        'if __name__ == "__main__":\n'
        "    app.run()\n"
    )


def update_notebook_config(
    path: Path,
    update: Callable[[MutableMapping[str, Any]], None],
) -> None:
    """Rewrite the notebook-local marimo-studio table with an atomic save."""
    from marimo_studio._workspace.metadata import updated_notebook_config_source

    source = path.read_text(encoding="utf-8")
    temporary = path.with_name(f".{path.name}.edit")
    temporary.write_text(
        updated_notebook_config_source(path, source, update), encoding="utf-8"
    )
    os.replace(temporary, path)


def load_standalone_project(root: Path) -> CatalogProject:
    """Load a view project outside any catalog with its state inside it."""
    return load_view_project(
        root,
        locations=CatalogLocations.inside_views(
            root.parent / "notebook.py", root.parent
        ),
    )


def catalog_project(project: ViewProject) -> CatalogProject:
    """Give a provider-facing project record state inside its directory."""
    return CatalogProject(
        project.name,
        project.root,
        project.manifest,
        project.provider,
        project.options,
        locations=CatalogLocations.inside_views(
            project.root.parent / "notebook.py", project.root.parent
        ),
        sources={None: ViewSource(())},
        title=project.name,
    )
