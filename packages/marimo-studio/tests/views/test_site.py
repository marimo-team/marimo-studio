"""A site binds each page to the sources declared at launch."""

from pathlib import Path, PurePosixPath

import pytest

from marimo_studio._views.build import publish_view
from marimo_studio._workspace.site import load_site
from marimo_studio._workspace_api.changes import SourceChangeProducer
from marimo_studio.errors import ConfigurationError, ViewProjectError

from ..artifact_test_support import add_provider_outputs


@pytest.fixture
def course(tmp_path: Path) -> Path:
    page = tmp_path / "views" / "lesson"
    page.mkdir(parents=True)
    (page / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\n'
        "[sources.lab]\ncapabilities = []\n"
    )
    (page / "index.html").write_text(
        "<html><head><title>Lesson</title></head><body>"
        '<main id="app-shell"><marimo-cell source="lab" name="experiment">'
        "</marimo-cell></main></body></html>"
    )
    config = tmp_path / "studio.toml"
    config.write_text(
        'title = "Course"\ndefault = "lesson"\n'
        '[pages.lesson]\ntitle = "Experiment"\n[sources.lab]\n'
    )
    return config


def test_binding_can_supply_a_notebook_without_a_local_file(course: Path) -> None:
    site = load_site(course.parent)
    assert site.config_path == course
    assert site.sources["lab"].notebook is None
    assert site.pages[site.default_view] == "Experiment"


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ('notebook = "../private.py"', "inside the site"),
        ('notebook = "missing.py"', "Missing notebook"),
        ('delivery = "unknown"', "delivery"),
        ("observe = 1", "observe"),
        ('token = "secret"', "Unknown field"),
    ],
)
def test_bad_source_configuration(course: Path, field: str, message: str) -> None:
    course.write_text(course.read_text() + field)
    with pytest.raises(ConfigurationError, match=message):
        load_site(course)


def test_source_must_belong_to_the_site(course: Path) -> None:
    (course.parent / "data.py").touch()
    (course.parent / "alias.py").symlink_to("data.py")
    course.write_text(course.read_text() + 'notebook = "alias.py"')
    with pytest.raises(ConfigurationError, match="symlink"):
        load_site(course)


def test_page_cannot_bind_an_unknown_source(course: Path) -> None:
    course.write_text(course.read_text().replace("sources.lab", "sources.other"))
    with pytest.raises(ConfigurationError, match="unknown source 'lab'"):
        load_site(course)


def test_missing_default_page(course: Path) -> None:
    course.write_text(
        course.read_text().replace('default = "lesson"', 'default = "intro"')
    )
    with pytest.raises(ConfigurationError, match=r"pages\.intro"):
        load_site(course)


def test_changes_to_bindings_require_reopening_the_site(course: Path) -> None:
    changes = SourceChangeProducer(load_site(course), "lesson")
    config = course.read_text()
    changes.catalog()
    course.write_text(config + "observe = true")
    changes.poll()
    with pytest.raises(ConfigurationError, match="Reopen the site"):
        changes.catalog()
    course.write_text(config)
    changes.poll()
    changes.poll()
    assert changes.catalog()[0].root == course.parent / "views" / "lesson"


def test_site_asset_cannot_occupy_a_notebook_route(
    course: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = load_site(course).views["lesson"]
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
