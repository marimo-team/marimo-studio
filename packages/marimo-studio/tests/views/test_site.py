"""A site binds each page to the sources declared at launch."""

from collections.abc import AsyncIterator
from pathlib import Path, PurePosixPath

import pytest

from marimo_studio._filesystem.files import Expectation, FileTree, Version
from marimo_studio._protocol import workspace
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.site import add_source, load_site
from marimo_studio._workspace_api.authoring import Authoring
from marimo_studio._workspace_api.changes import SourceChangeProducer
from marimo_studio._workspace_api.development import Development
from marimo_studio._workspace_api.errors import StaleDocument
from marimo_studio._workspace_api.watcher import Watcher
from marimo_studio.errors import (
    ConfigurationError,
    SourceValidationError,
    ViewProjectError,
    WorkspaceGenerationConflictError,
)

from ..artifact_test_support import add_provider_outputs
from ..workspace_api.support import until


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


HUB = (
    '[hosts.hub]\nurl = "http://127.0.0.1:9/hub/api/host/v1"\ntoken_env = "HUB_TOKEN"\n'
)


def test_a_source_names_a_configured_host_and_its_notebook(course: Path) -> None:
    course.write_text(
        course.read_text() + 'host = "hub"\nnotebook_id = "project:nb 1"\n' + HUB
    )
    site = load_site(course)
    assert site.sources["lab"].binding == ("hub", "project:nb 1")
    assert site.sources["lab"].notebook is None
    assert site.hosts["hub"].url == "http://127.0.0.1:9/hub/api/host/v1"
    assert site.hosts["hub"].token_env == "HUB_TOKEN"


def test_a_token_file_lives_outside_the_site(course: Path, tmp_path: Path) -> None:
    base = course.read_text()
    host = '[hosts.hub]\nurl = "http://127.0.0.1:9/api"\ntoken_file = "{}"\n'
    course.write_text(base + host.format("token"))
    with pytest.raises(ConfigurationError, match="outside the site folder"):
        load_site(course)
    outside = tmp_path.parent / "hub-token"
    course.write_text(base + host.format(outside))
    assert load_site(course).hosts["hub"].token_file == outside


@pytest.mark.parametrize(
    ("hosts", "source", "message"),
    [
        ("", 'host = "hub"\nnotebook_id = "n"', "unknown host 'hub'"),
        (HUB, 'host = "hub"', "notebook_id"),
        (HUB, 'notebook_id = "n"', "sources.lab.host"),
        (HUB, 'host = "hub"\nnotebook_id = ""', "notebook_id"),
        (
            '[hosts.hub]\nurl = "http://h/api"\n',
            'host = "hub"\nnotebook_id = "n"',
            "exactly one",
        ),
        (
            '[hosts.hub]\nurl = "http://h/api"\ntoken_env = "A"\ntoken_file = "/t"\n',
            "",
            "exactly one",
        ),
        (
            '[hosts.hub]\nurl = "http://h/api"\ntoken_env = "not a name"\n',
            "",
            "token_env",
        ),
        ('[hosts.hub]\nurl = "http://h/api"\ntoken = "secret"\n', "", "Unknown field"),
        ('[hosts.Hub]\nurl = "http://h/api"\ntoken_env = "A"\n', "", "host name"),
    ],
)
def test_bad_host_configuration(
    course: Path, hosts: str, source: str, message: str
) -> None:
    course.write_text(course.read_text() + source + "\n" + hosts)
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


@pytest.fixture
async def authoring(
    course: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Authoring]:
    monkeypatch.setattr(Development, "request_build", lambda self, name: None)
    async with Development(course, watching=Watcher) as development:
        yield Authoring(development)


@pytest.mark.anyio
@pytest.mark.parametrize("local", [True, False])
async def test_new_notebook_preserves_page_grants(
    course: Path, authoring: Authoring, local: bool
) -> None:
    path = (
        course.parent / "simulation.py" if local else course.parent.parent / "other.py"
    )
    if local:
        path.touch()
    site = load_site(course)
    updated = add_source(site, "simulation", path, authoring.read_workspace().etag)
    assert updated.sources["simulation"].notebook == (path if local else None)
    assert updated.views["lesson"].sources == site.views["lesson"].sources
    assert str(path) not in course.read_text()


@pytest.mark.anyio
async def test_a_notebook_on_a_configured_host_is_saved_by_id(
    course: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Development, "request_build", lambda self, name: None)
    course.write_text(course.read_text() + HUB)
    async with Development(course, watching=Watcher) as development:
        etag = Authoring(development).read_workspace().etag
    site = load_site(course)
    updated = add_source(site, "remote", None, etag, ("hub", "project:nb"))
    assert updated.sources["remote"].binding == ("hub", "project:nb")
    assert load_site(course).sources["remote"] == updated.sources["remote"]


@pytest.mark.anyio
async def test_adding_a_notebook_respects_the_workspace_revision(
    course: Path, authoring: Authoring
) -> None:
    site = load_site(course)
    etag = authoring.read_workspace().etag
    with pytest.raises(ConfigurationError, match="already exists"):
        add_source(site, "lab", None, etag)
    changed = course.read_text() + "# editing\n"
    course.write_text(changed)
    with pytest.raises(WorkspaceGenerationConflictError):
        add_source(site, "extra", None, etag)
    assert course.read_text() == changed


@pytest.mark.anyio
async def test_site_workspace_tracks_source_additions(
    course: Path, authoring: Authoring
) -> None:
    before = authoring.read_workspace()
    assert before in authoring.snapshot()
    assert before.notebook == str(course)
    assert before.editor is None
    assert before.default_view == "lesson"
    async with authoring.feed.subscribe(None, authoring.snapshot) as stream:
        course.write_text(course.read_text() + "[sources.exam]\n")
        events = await until(stream, lambda event: event.event == "workspace")
    after = authoring.read_workspace()
    assert events[-1].data["workspace"]["etag"] == after.etag
    assert after.etag != before.etag


@pytest.mark.anyio
async def test_site_page_management_requires_studio_toml(authoring: Authoring) -> None:
    page = authoring.view("lesson")
    request = workspace.CreateViewRequest(
        name=workspace.ViewName("exam"),
        starter=workspace.StarterId("marimo-studio/vanilla"),
    )
    with pytest.raises(SourceValidationError, match=r"studio\.toml"):
        await authoring.create_view(request, authoring.read_workspace().etag)
    with pytest.raises(SourceValidationError, match=r"studio\.toml"):
        await authoring.update_view(
            "lesson", workspace.UpdateViewRequest(default=True), page.etag
        )
    with pytest.raises(SourceValidationError, match=r"studio\.toml"):
        await authoring.delete_view("lesson", page.etag)
    assert authoring.views() == (page,)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("path", "suffix"), [("index.html", "<!-- lesson -->"), ("view.toml", "# lesson")]
)
async def test_site_document_save_refreshes_the_snapshot(
    authoring: Authoring, course: Path, path: str, suffix: str
) -> None:
    original = await authoring.read_document("lesson", path)
    content = original.content + "\n" + suffix
    saved = await authoring.write_document("lesson", path, content, original.revision)
    assert (course.parent / "views" / "lesson" / path).read_text() == content
    assert saved in authoring.snapshot()
    assert saved in authoring.documents("lesson").documents
    with pytest.raises(StaleDocument) as stale:
        await authoring.write_document(
            "lesson", path, original.content, original.revision
        )
    assert stale.value.current == await authoring.read_document("lesson", path)
    assert stale.value.current is not None
    assert stale.value.current.content == content


@pytest.mark.anyio
async def test_site_manifest_requires_declared_sources(authoring: Authoring) -> None:
    original = await authoring.read_document("lesson", "view.toml")
    with pytest.raises(SourceValidationError):
        await authoring.write_document(
            "lesson",
            "view.toml",
            original.content.replace("sources.lab", "sources.exam"),
            original.revision,
        )
    assert await authoring.read_document("lesson", "view.toml") == original


@pytest.mark.anyio
@pytest.mark.parametrize("document", ["index.html", "view.toml"])
async def test_site_save_preserves_an_external_edit_during_commit(
    authoring: Authoring, course: Path, document: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = await authoring.read_document("lesson", document)
    target = course.parent / "views" / "lesson" / document
    external = original.content + "\n\n"
    write = FileTree.write

    def edit_then_write(
        tree: FileTree,
        path: Path,
        content: bytes,
        *,
        expect: Expectation = None,
        mode: int | None = None,
    ) -> Version:
        if path == target:
            target.write_text(external)
        return write(tree, path, content, expect=expect, mode=mode)

    monkeypatch.setattr(FileTree, "write", edit_then_write)
    with pytest.raises(StaleDocument) as stale:
        await authoring.write_document(
            "lesson", document, original.content + "\n", original.revision
        )
    assert target.read_text() == external
    assert stale.value.current is not None
    assert stale.value.current.content == external
