"""A workspace reads one notebook, several, or a default one and others by
name, through one model."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path, PurePosixPath
from typing import Any, cast

import pytest

from marimo_studio._host.notebooks import HostAddress, NotebookRef
from marimo_studio._views.add_notebook import add_notebook
from marimo_studio._views.build import publish_view
from marimo_studio._views.create import create_view
from marimo_studio._views.default_view import set_default_view
from marimo_studio._views.overview import overview
from marimo_studio._views.remove import delete_view
from marimo_studio._views.rename import rename_view
from marimo_studio._views.validation.static import check_studio
from marimo_studio._workspace.config import (
    discover_studio_definition,
    load_studio,
    load_studio_definition,
)
from marimo_studio._workspace.models import Source
from marimo_studio.errors import ConfigurationError, ViewProjectError

from ..artifact_test_support import add_provider_outputs

NOTEBOOK = """import marimo

app = marimo.App()


@app.cell
def answer():
    value = 42
    value
    return (value,)
"""


@pytest.fixture
def course(tmp_path: Path) -> Path:
    """A `studio.toml` whose `lesson` reads `lab`, which runs elsewhere."""
    page = tmp_path / "views" / "lesson"
    page.mkdir(parents=True)
    (page / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\ntitle = "Experiment"\n'
        "[sources.lab]\ncapabilities = []\n"
    )
    (page / "index.html").write_text(
        "<html><head><title>Lesson</title></head><body>"
        '<main id="app-shell"></main></body></html>'
    )
    config = tmp_path / "studio.toml"
    config.write_text(
        'title = "Course"\ndefault = "lesson"\nviews = ["lesson"]\n[sources.lab]\n'
    )
    return config


@pytest.fixture
def notebook(tmp_path: Path) -> Path:
    """A notebook with the views `dashboard` and `report`."""
    notebook = tmp_path / "analysis.py"
    notebook.write_text(NOTEBOOK, encoding="utf-8")
    create_view(notebook, "dashboard")
    create_view(notebook, "report")
    return notebook


def digests(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def add_source(notebook: Path, table: str) -> None:
    source = notebook.read_text(encoding="utf-8")
    lines = "".join(f"# {line}\n" for line in table.splitlines())
    notebook.write_text(source.replace("# ///\n\n", f"#\n{lines}# ///\n\n", 1))


def test_a_source_can_leave_its_notebook_to_attach(course: Path) -> None:
    studio = load_studio(course)

    assert (studio.path, studio.notebook) == (course, None)
    assert studio.sources["lab"].notebook is None
    assert studio.view("lesson").title == "Experiment"


def test_a_second_notebook_changes_nothing_already_written(notebook: Path) -> None:
    views = load_studio(notebook).view_root
    written = digests(views)
    alone = load_studio(notebook)
    (notebook.parent / "rates.py").write_text(NOTEBOOK, encoding="utf-8")

    add_source(notebook, '[tool.marimo-studio.sources.rates]\nnotebook = "rates.py"')
    both = load_studio(notebook)

    assert digests(views) == written
    assert both.sources == {
        None: Source(notebook),
        "rates": Source(notebook.parent / "rates.py"),
    }
    assert (both.path, both.notebook) == (alone.path, alone.notebook)
    assert both.default_view == alone.default_view
    assert [(view.name, view.tools) for view in both.views.values()] == [
        (view.name, view.tools) for view in alone.views.values()
    ]
    # A new view starts from the default notebook, as before.
    create_view(notebook, "third")
    created = load_studio(notebook).view("third")
    assert tuple(created.sources) == (None,)
    assert created.manifest.read_text() == both.view("report").manifest.read_text()


def test_one_notebook_reads_as_if_sources_did_not_exist(notebook: Path) -> None:
    before = overview(notebook).to_dict()
    files = [path for path in notebook.parent.rglob("*") if path.is_file()]
    texts = [path.read_text(encoding="utf-8") for path in files]

    assert "sources" not in before
    assert not any("[sources" in text or "sources." in text for text in texts)

    (notebook.parent / "rates.py").write_text(NOTEBOOK, encoding="utf-8")
    add_source(notebook, '[tool.marimo-studio.sources.rates]\nnotebook = "rates.py"')
    after = overview(notebook).to_dict()
    sources = after.pop("sources")
    changed = {key for key in before if before[key] != after[key]}

    assert sources == {
        "rates": {
            "notebook": str(notebook.parent / "rates.py"),
            "delivery": "private",
        }
    }
    assert changed == {"generation"}


def test_a_view_grants_the_default_notebook_and_others_side_by_side(
    notebook: Path,
) -> None:
    add_source(notebook, "[tool.marimo-studio.sources.rates]")
    manifest = load_studio(notebook).view("report").manifest
    manifest.write_text(manifest.read_text() + "[sources.rates]\ncapabilities = []\n")

    report = load_studio(notebook).view("report")

    assert {name: item.capabilities for name, item in report.sources.items()} == {
        None: ("run", "controls", "values"),
        "rates": (),
    }
    # Its tools stay those of the notebook it sits beside.
    assert report.tools == notebook


@pytest.mark.parametrize("name", ["lab", "theory"])
def test_a_notebook_belongs_to_the_studio_toml_that_names_it(
    course: Path, name: str
) -> None:
    notebook = course.parent / f"{name}.py"
    notebook.write_text(NOTEBOOK)
    course.write_text(course.read_text() + 'notebook = "lab.py"\n')
    (course.parent / "lab.py").touch()

    found = discover_studio_definition(notebook)

    assert (found.path if found is not None else None) == (
        course if name == "lab" else None
    )


def test_a_project_for_another_notebook_does_not_hide_a_studio_toml(
    course: Path,
) -> None:
    lab = course.parent / "notebooks" / "lab.py"
    lab.parent.mkdir()
    lab.write_text(NOTEBOOK, encoding="utf-8")
    (lab.parent / "pyproject.toml").write_text(
        '[tool.marimo-studio]\nnotebook = "other.py"\n'
    )
    course.write_text(course.read_text() + 'notebook = "notebooks/lab.py"\n')

    found = discover_studio_definition(lab)

    assert found is not None
    assert found.config_path == course


@pytest.mark.parametrize(
    "mistake",
    [
        'default = 3\n[sources.lab]\nnotebook = "gone.py"\n',
        '[sources.lab]\ntoken = "secret"\nnotebook = "lab.py"\n',
        'sources = "lab"\n',
        "default = \n",
    ],
    ids=["missing-notebook", "unknown-field", "no-table", "no-toml"],
)
def test_a_broken_studio_toml_concerns_the_notebooks_it_names(
    tmp_path: Path, mistake: str
) -> None:
    (tmp_path / "studio.toml").write_text(mistake)
    (tmp_path / "lab.py").write_text(NOTEBOOK)
    plain = tmp_path / "sub" / "plain.py"
    plain.parent.mkdir()
    plain.write_text(NOTEBOOK)

    assert discover_studio_definition(plain) is None
    create_view(plain, "dashboard")
    assert load_studio(plain).path == plain
    assert load_studio(plain.parent).path == plain


@pytest.mark.parametrize(
    "mistake",
    ['[sources.lab]\ntoken = "x"\nnotebook = "lab.py"\n', 'notebook = "lab.py\n'],
    ids=["unknown-field", "no-toml"],
)
def test_a_broken_studio_toml_says_so_for_a_notebook_it_names(
    tmp_path: Path, mistake: str
) -> None:
    config = tmp_path / "studio.toml"
    config.write_text(mistake)
    notebook = tmp_path / "lab.py"
    notebook.write_text(NOTEBOOK)

    with pytest.raises(ConfigurationError, match=re.escape(str(config))):
        discover_studio_definition(notebook)


def test_a_notebook_with_views_of_its_own_opens_them(course: Path) -> None:
    notebook = course.parent / "lab.py"
    notebook.write_text(NOTEBOOK)
    course.write_text(course.read_text() + 'notebook = "lab.py"\n')
    create_view(course.parent / "lab.py", "extra")
    assert "extra" in load_studio(course).views

    own = '# /// script\n# [tool.marimo-studio]\n# default = "mine"\n# ///\n\n'
    notebook.write_text(own + NOTEBOOK)
    create_view(notebook, "mine")

    assert load_studio(notebook).path == notebook
    assert load_studio_definition(course.parent).path == course


def test_a_studio_toml_lists_the_views_it_gains_and_loses(course: Path) -> None:
    create_view(course, "notes", make_default=True)
    created = load_studio(course)
    renamed = rename_view(created, "notes", "summary")
    chosen = set_default_view(load_studio_definition(course), "lesson")
    removed = delete_view(load_studio(course), "summary")

    assert (tuple(created.views), created.default_view) == (
        ("lesson", "notes"),
        "notes",
    )
    assert (tuple(renamed.views), renamed.default_view) == (
        ("lesson", "summary"),
        "summary",
    )
    assert (tuple(chosen.views), chosen.default_view) == (
        ("lesson", "summary"),
        "lesson",
    )
    assert tuple(removed.views) == ("lesson",)
    assert 'views = ["lesson"]' in course.read_text()


def test_a_view_the_configuration_does_not_list_comes_last(course: Path) -> None:
    create_view(course, "appendix")
    course.write_text(course.read_text().replace(', "appendix"', ""))

    assert tuple(load_studio(course).views) == ("lesson", "appendix")


def test_a_listed_view_can_come_later(course: Path) -> None:
    course.write_text(
        course.read_text().replace('["lesson"]', '["intro", "lesson", "outro"]')
    )

    planned = load_studio(course)
    assert (tuple(planned.views), planned.planned) == (("lesson",), ("intro", "outro"))
    results = check_studio(planned).checks
    warned = [result.name for result in results if result.status == "warn"]
    assert warned == ["view:intro", "view:outro"]

    create_view(course, "outro")
    renamed = rename_view(load_studio(course), "outro", "end")
    assert 'views = ["intro", "lesson", "end"]' in course.read_text()
    delete_view(renamed, "end")
    assert 'views = ["intro", "lesson"]' in course.read_text()
    create_view(course, "intro")
    assert tuple(load_studio(course).views) == ("intro", "lesson")


def test_a_new_view_over_several_notebooks_grants_each(course: Path) -> None:
    course.write_text(course.read_text() + "[sources.theory]\n")

    create_view(course, "notes")

    assert tuple(load_studio(course).view("notes").sources) == ("lab", "theory")


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ('notebook = "../private.py"', "notebook"),
        ('notebook = "missing.py"', "names no notebook file"),
        ('delivery = "unknown"', "delivery"),
        ('token = "secret"', r"Unsupported field sources\.lab\.token"),
    ],
)
def test_bad_source_configuration(course: Path, field: str, message: str) -> None:
    course.write_text(course.read_text() + field)
    with pytest.raises(ConfigurationError, match=message):
        load_studio(course)


def test_a_source_must_belong_to_the_workspace(course: Path) -> None:
    (course.parent / "data.py").touch()
    (course.parent / "alias.py").symlink_to("data.py")
    course.write_text(course.read_text() + 'notebook = "alias.py"')
    with pytest.raises(ConfigurationError, match="symlink"):
        load_studio(course)


def test_a_view_cannot_grant_a_notebook_its_workspace_lacks(course: Path) -> None:
    config = course.read_text()
    course.write_text(config.replace("sources.lab", "sources.other"))
    named = re.escape(f"Add [sources.lab] to {course}")
    with pytest.raises(ConfigurationError, match=named):
        load_studio(course)

    course.write_text(config)
    manifest = course.parent / "views/lesson/view.toml"
    manifest.write_text(manifest.read_text().replace("[sources.lab]\n", ""))
    with pytest.raises(ConfigurationError, match="has no default notebook"):
        load_studio(course)


def test_a_page_cannot_publish_a_file_below_its_named_sources(
    course: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = load_studio(course).view("lesson")
    add_provider_outputs(
        monkeypatch,
        project,
        {PurePosixPath("sources/lesson.css"): b"main { margin: 0; }"},
    )
    with (
        pytest.raises(ViewProjectError, match="sources/"),
        publish_view(project, "production"),
    ):
        pytest.fail("Published an asset hidden by the source gateway")


def _failures(notebook: Path) -> list[dict[str, object]]:
    """What static validation says of each problem in view `report`."""
    report = check_studio(load_studio(notebook), view_name="report")
    return [
        {
            "code": result.code,
            "hint": (result.details or {})["hint"],
            "line": cast("Any", result.details)["source"]["line"],
        }
        for result in report.checks
        if result.status == "fail"
    ]


def _reading(notebook: Path, *names: str) -> None:
    """Make view `report` read `names`, one on each line from the second."""
    hosts = "\n".join(f'<b mo-value="{name}"></b>' for name in names)
    page = load_studio(notebook).view("report").root / "index.html"
    page.write_text(
        f'<html><head></head><body><main id="app-shell">\n{hosts}</main></body></html>',
        encoding="utf-8",
    )


def test_validation_says_what_to_write_for_each_name_without_a_notebook(
    notebook: Path,
) -> None:
    for name in ("rates", "lab"):
        add_source(notebook, f"[tool.marimo-studio.sources.{name}]")
    manifest = load_studio(notebook).view("report").manifest
    text = "\n".join(
        line
        for line in manifest.read_text().splitlines()
        if not line.startswith("capabilities")
    )
    manifest.write_text(
        f"{text}\n[sources.rates]\ncapabilities = []\n"
        "[sources.lab]\ncapabilities = []\n"
    )
    _reading(notebook, "usd", "field:usd")

    assert _failures(notebook) == [
        {
            "code": "source-required",
            "hint": "Write lab:usd or rates:usd.",
            "line": 2,
        },
        {
            "code": "unknown-source",
            "hint": "Declare [sources.field] in view.toml, or write lab:usd or "
            "rates:usd.",
            "line": 3,
        },
    ]


def test_a_name_only_an_added_notebook_has_is_offered_with_its_prefix(
    notebook: Path,
) -> None:
    (notebook.parent / "rates.py").write_text(
        NOTEBOOK.replace("value", "usd"), encoding="utf-8"
    )
    add_source(notebook, '[tool.marimo-studio.sources.rates]\nnotebook = "rates.py"')
    manifest = load_studio(notebook).view("report").manifest
    manifest.write_text(manifest.read_text() + "[sources.rates]\ncapabilities = []\n")
    _reading(
        notebook, "usd.total", "rates:value", "nowhere", "valeu.total", "rates:uds"
    )

    report = check_studio(load_studio(notebook), view_name="report")
    messages = [check.message for check in report.checks if check.status == "fail"]

    assert messages == [
        "The notebook has no variable 'usd': write 'rates:usd.total'.",
        "The notebook has no variable 'nowhere': define it in a cell.",
        "The notebook has no variable 'valeu': write 'value.total'.",
        "The notebook 'rates' has no variable 'value': write 'value'.",
        "The notebook 'rates' has no variable 'uds': write 'rates:usd'.",
    ]


HUB = '[hosts.hub]\nurl = "https://hub.example/api"\ntoken_env = "HUB_TOKEN"\n'


def test_a_workspace_names_a_host_and_a_notebook_on_it(course: Path) -> None:
    course.write_text(course.read_text() + f'attach = "hub/p:nb/1"\n{HUB}')

    studio = load_studio(course)

    assert studio.sources["lab"] == Source(None, attach=NotebookRef("p:nb/1", "hub"))
    assert studio.hosts == {
        "hub": HostAddress("https://hub.example/api", token_env="HUB_TOKEN")
    }
    assert overview(course).to_dict()["sources"] == {
        "lab": {"notebook": None, "attach": "hub/p:nb/1", "delivery": "private"}
    }


def test_a_notebook_beside_its_views_names_a_host_too(notebook: Path) -> None:
    add_source(
        notebook,
        '[tool.marimo-studio.sources.rates]\nattach = "hub/nb-1"\n'
        '[tool.marimo-studio.hosts.hub]\nurl = "http://localhost:1/api"\n'
        'token_env = "HUB_TOKEN"',
    )

    studio = load_studio(notebook)

    assert studio.sources["rates"].reference == NotebookRef("nb-1", "hub")
    assert tuple(studio.hosts) == ("hub",)


def test_an_added_notebook_of_a_named_host_keeps_its_reference(course: Path) -> None:
    course.write_text(course.read_text() + HUB)
    studio = load_studio(course)

    added = add_notebook(
        course,
        "coins",
        NotebookRef("nb-1", "hub"),
        expected_catalog_generation=studio.catalog_generation,
    )

    assert added.sources["coins"].attach == NotebookRef("nb-1", "hub")


@pytest.mark.parametrize(
    ("source", "host", "message"),
    [
        ('attach = "hub/nb"', "", r"Add a hosts\.hub table"),
        ('attach = "nb"', HUB, "needs the name of its host, as HOST/nb"),
        ("", "[hosts.Hub]\n", "Invalid host name 'Hub'"),
        ("", '[hosts.hub]\nurl = "u"\n', r"token_env or hosts\.hub\.token_file"),
        ("", HUB + 'token_file = "/t"\n', "either"),
        ("", HUB + 'token = "secret"\n', r"Unsupported field hosts\.hub\.token"),
        (
            "",
            '[hosts.hub]\nurl = "u"\ntoken_file = "token"\n',
            "Keep the token outside the project's folder",
        ),
    ],
)
def test_bad_host_configuration(
    course: Path, source: str, host: str, message: str
) -> None:
    course.write_text(f"{course.read_text()}{source}\n{host}")

    with pytest.raises(ConfigurationError, match=message) as refused:
        load_studio(course)

    assert str(course) in str(refused.value)
    assert "secret" not in str(refused.value)
