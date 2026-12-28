from __future__ import annotations

import compileall
import importlib
import sys
from dataclasses import replace
from importlib import resources
from pathlib import Path, PurePosixPath

import pytest

from marimo_studio import inspect_notebook
from marimo_studio._providers.builtin.deno_react import provider as react_provider
from marimo_studio._providers.builtin.vanilla import provider as vanilla_provider
from marimo_studio._views.catalog import starters as installed_starters
from marimo_studio._views.creation_plan import starter_context
from marimo_studio.view_providers import (
    PackagedStarter,
    ProviderStarter,
    StarterMarkers,
    create_starter,
)

from ..provider_test_support import provider_starter_context


def _fixture_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, str | bytes],
) -> str:
    package = tmp_path / "builtin_starter_fixture"
    package.mkdir()
    package.joinpath("__init__.py").write_text("", encoding="utf-8")
    for relative, content in files.items():
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    for module in tuple(sys.modules):
        if module == package.name or module.startswith(f"{package.name}."):
            sys.modules.pop(module)
    importlib.invalidate_caches()
    return f"{package.name}.default"


def _starter() -> ProviderStarter:
    return ProviderStarter(
        key="default",
        title="Fixture",
        summary="A packaged starter fixture.",
        documents=(PurePosixPath("index.html"),),
    )


def test_builtin_starter_reads_resources_from_its_leaf_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package = _fixture_package(
        tmp_path,
        monkeypatch,
        {
            "other/files/ignored.txt": "ignored",
            "default/__init__.py": "",
            "default/files/index.html": "default",
        },
    )
    info = _starter()
    starter = PackagedStarter(
        info=info,
        package=package,
        markers=lambda _context: StarterMarkers({}, ()),
    )

    plan = create_starter(
        (starter,),
        info,
        provider_starter_context(tmp_path),
    )

    assert plan.files == {PurePosixPath("index.html"): b"default"}


def test_starters_place_a_shared_file_in_the_new_view(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package = _fixture_package(
        tmp_path,
        monkeypatch,
        {"default/__init__.py": "", "default/files/index.html": "default"},
    )
    types = PurePosixPath("src/types.d.ts")
    info = replace(_starter(), documents=(PurePosixPath("index.html"), types))
    text = "STARTER_VIEW_TITLE_HTML stays as written\n"
    starter = PackagedStarter(info=info, package=package, shared={types: text})

    plan = create_starter((starter,), info, provider_starter_context(tmp_path))

    assert plan.files[types] == text.encode()


def test_builtin_starter_preserves_binary_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = b"\x89PNG\r\n\x1a\n\xff"
    package = _fixture_package(
        tmp_path,
        monkeypatch,
        {
            "default/__init__.py": "",
            "default/files/index.html": '<main id="app-shell"></main>',
            "default/files/public/mark.png": image,
        },
    )
    info = _starter()
    starter = PackagedStarter(
        info=info,
        package=package,
        markers=lambda _context: StarterMarkers({}, ()),
    )

    plan = create_starter(
        (starter,),
        info,
        provider_starter_context(tmp_path),
    )

    assert plan.files[PurePosixPath("public/mark.png")] == image


def test_packaged_starter_preserves_authored_files_after_bytecode_compilation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package = _fixture_package(
        tmp_path,
        monkeypatch,
        {
            "default/__init__.py": "",
            "default/files/index.html": "<p>hello</p>\n",
            "default/files/main.py": 'print("hello")\n',
            "default/files/helpers/scene.py": "value = 1\n",
        },
    )
    root = resources.files(package).joinpath("files")
    assert compileall.compile_dir(str(root), quiet=1)
    assert root.joinpath("__pycache__").is_dir()
    assert root.joinpath("helpers").joinpath("__pycache__").is_dir()
    info = _starter()

    plan = create_starter(
        (PackagedStarter(info=info, package=package),),
        info,
        provider_starter_context(tmp_path),
    )

    assert plan.files == {
        PurePosixPath("index.html"): b"<p>hello</p>\n",
        PurePosixPath("main.py"): b'print("hello")\n',
        PurePosixPath("helpers/scene.py"): b"value = 1\n",
    }


def test_builtin_starter_matches_replacement_line_endings_to_its_resource(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package = _fixture_package(
        tmp_path,
        monkeypatch,
        {
            "default/__init__.py": "",
            "default/files/index.html": b"<main>\r\nSTARTER_BODY\r\n</main>\r\n",
        },
    )
    info = _starter()
    starter = PackagedStarter(
        info=info,
        package=package,
        markers=lambda _context: StarterMarkers(
            {"STARTER_BODY": "first\nsecond"},
            (),
        ),
    )

    plan = create_starter(
        (starter,),
        info,
        provider_starter_context(tmp_path),
    )

    assert plan.files[PurePosixPath("index.html")] == (
        b"<main>\r\nfirst\r\nsecond\r\n</main>\r\n"
    )


def test_starter_markers_replace_whole_words(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package = _fixture_package(
        tmp_path,
        monkeypatch,
        {
            "default/__init__.py": "",
            "default/files/index.html": (
                "STARTER_PAPER STARTER_PAPER_TEX {STARTER_PAPER} "
                "STARTER_PAPER_TEXT xSTARTER_PAPER caféSTARTER_PAPER STARTER_PAPER$x\n"
            ).encode(),
        },
    )
    info = _starter()
    starter = PackagedStarter(
        info=info,
        package=package,
        markers=lambda _context: StarterMarkers(
            {"STARTER_PAPER": "a4", "STARTER_PAPER_TEX": "a4paper"}, ()
        ),
    )

    plan = create_starter((starter,), info, provider_starter_context(tmp_path))

    assert (
        plan.files[PurePosixPath("index.html")]
        == (
            "a4 a4paper {a4} STARTER_PAPER_TEXT xSTARTER_PAPER caféSTARTER_PAPER "
            "STARTER_PAPER$x\n"
        ).encode()
    )


@pytest.mark.parametrize("marker", ("__CELLS__", "STARTER_", "STARTER_cells"))
def test_starter_markers_outside_the_marker_form_raise(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker: str,
) -> None:
    package = _fixture_package(
        tmp_path,
        monkeypatch,
        {"default/__init__.py": "", "default/files/index.html": b"<main></main>"},
    )
    info = _starter()
    starter = PackagedStarter(
        info=info,
        package=package,
        markers=lambda _context: StarterMarkers({marker: "value"}, ()),
    )

    with pytest.raises(ValueError, match="Name markers like STARTER_CELLS"):
        create_starter((starter,), info, provider_starter_context(tmp_path))


def test_reveal_starter_uses_markdown_title_and_notebook_cells(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "research_notes.py"
    notebook.write_text(
        '''\
import marimo

__generated_with = "0.0.0"
app = marimo.App()

@app.cell
def _():
    import marimo as mo
    return (mo,)

@app.cell
def introduction(mo):
    mo.md(r"""
    ````
    # Fenced example
    ```
    ````

    # **Evidence** C#

    Current results.
    """)
    return

if __name__ == "__main__":
    app.run()
''',
        encoding="utf-8",
    )
    context = starter_context(
        inspect_notebook(notebook, include_code=True),
        "slides",
    )
    starter = next(item for item in react_provider.starters() if item.key == "reveal")

    plan = react_provider.create(starter, context)

    source = plan.files[PurePosixPath("src/App.tsx")].decode()
    assert '"Evidence C#"' in source
    assert [target.target for target in plan.cell_targets] == ["introduction"]


def test_reveal_starter_titles_slides_with_cell_names_in_sentence_case(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "sales.py"
    notebook.write_text(
        """\
import marimo

__generated_with = "0.0.0"
app = marimo.App()

@app.cell
def revenue_chart():
    "chart"
    return

@app.cell
def KPIs():
    "numbers"
    return

if __name__ == "__main__":
    app.run()
""",
        encoding="utf-8",
    )
    context = starter_context(inspect_notebook(notebook, include_code=True), "deck")
    starter = next(item for item in react_provider.starters() if item.key == "reveal")

    source = react_provider.create(starter, context).files[PurePosixPath("src/App.tsx")]

    assert '"title": "Revenue chart"' in source.decode()
    assert '"title": "KPIs"' in source.decode()


def test_output_cells_exclude_the_transitive_disabled_closure(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "disabled.py"
    notebook.write_text(
        """\
import marimo

__generated_with = "0.0.0"
app = marimo.App()

@app.cell(disabled=True)
def producer():
    value = 1
    value
    return (value,)

@app.cell
def dependent(value):
    doubled = value * 2
    doubled
    return (doubled,)

@app.cell
def independent():
    "ready"
    return

if __name__ == "__main__":
    app.run()
""",
        encoding="utf-8",
    )
    context = starter_context(
        inspect_notebook(notebook, include_code=True),
        "dashboard",
    )

    assert [target.target for target in context.output_cells] == ["independent"]


@pytest.mark.parametrize(
    ("filename", "app", "label"),
    (
        (
            "example.py",
            'marimo.App(app_title="Quadratic Program")',
            "Quadratic Program",
        ),
        ("research-notes.py", "marimo.App()", "Research Notes"),
    ),
    ids=("app-title", "filename"),
)
def test_vanilla_starter_labels_the_page_with_the_notebook_title(
    tmp_path: Path,
    filename: str,
    app: str,
    label: str,
) -> None:
    notebook = tmp_path / filename
    notebook.write_text(
        f"""\
import marimo

__generated_with = "0.0.0"
app = {app}

@app.cell
def _():
    import marimo as mo
    return (mo,)

if __name__ == "__main__":
    app.run()
""",
        encoding="utf-8",
    )
    context = starter_context(
        inspect_notebook(notebook, include_code=True),
        "dashboard",
    )
    starter = next(
        item for item in vanilla_provider.starters() if item.key == "default"
    )

    page = (
        vanilla_provider.create(starter, context)
        .files[PurePosixPath("index.html")]
        .decode()
    )

    assert f"<title>{label} · Dashboard</title>" in page


@pytest.mark.parametrize(
    "starter_id",
    [
        "marimo-studio/vanilla:default",
        "marimo-studio/react:default",
        "marimo-studio/react:reveal",
        "marimo-studio/svelte:default",
        "marimo-studio/notebook-kit:default",
        "marimo-studio/quarto:default",
        "marimo-studio/typst:default",
        "marimo-studio/latex:default",
    ],
)
def test_builtin_starters_describe_themselves_in_the_catalog(starter_id: str) -> None:
    starter = next(item for item in installed_starters() if item.id == starter_id)

    assert starter.format
    assert starter.icon is not None and starter.icon.startswith("<svg")
    assert starter.preview is not None
    assert starter.homepage is not None and starter.homepage.startswith("https://")


@pytest.mark.parametrize(
    ("module", "settings", "document", "expected"),
    [
        ("typst", {"paper": "us-letter"}, "main.typ", 'paper: "us-letter",'),
        ("latex", {"paper": "us-letter"}, "main.tex", r"\usepackage[letterpaper,"),
        ("quarto", {"toc": True}, "index.qmd", "toc: true"),
    ],
)
def test_builtin_starter_settings_shape_their_documents(
    tmp_path: Path,
    module: str,
    settings: dict[str, object],
    document: str,
    expected: str,
) -> None:
    provider = importlib.import_module(
        f"marimo_studio._providers.builtin.{module}"
    ).provider
    starter = provider.starters()[0]

    plan = provider.create(
        starter,
        provider_starter_context(tmp_path, starter=starter, settings=settings),
    )

    assert expected in plan.files[PurePosixPath(document)].decode()
