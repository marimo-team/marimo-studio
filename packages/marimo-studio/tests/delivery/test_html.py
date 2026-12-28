import json
from html.parser import HTMLParser

import pytest

from marimo_studio._delivery.pages.html import (
    Navigation,
    exported_document,
    page_document,
)
from marimo_studio.errors import ViewProjectError

REVISION = "sha256:5d2e0c11"


class _Scripts(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[tuple[dict[str, str | None], str]] = []
        self._open: dict[str, str | None] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script":
            self._open = dict(attrs)
            self.found.append((self._open, ""))

    def handle_data(self, data: str) -> None:
        if self._open is not None:
            attributes, text = self.found[-1]
            self.found[-1] = (attributes, text + data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._open = None


class _Root(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.attributes: list[tuple[str, str | None]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "html" and self.attributes is None:
            self.attributes = attrs


def root_of(document: str) -> dict[str, str | None] | None:
    """The attributes of the `<html>` element as a browser reads them: the
    first value of each name."""
    parser = _Root()
    parser.feed(document)
    if parser.attributes is None:
        return None
    attributes: dict[str, str | None] = {}
    for name, value in parser.attributes:
        attributes.setdefault(name, value)
    return attributes


def scripts_of(document: str) -> list[tuple[dict[str, str | None], str]]:
    parser = _Scripts()
    parser.feed(document)
    return parser.found


@pytest.mark.parametrize("line_ending", ["\n", "\r\n", "\r\r\n", "\u2028\n"])
def test_the_runtime_loads_before_authored_head_scripts(line_ending: str) -> None:
    source = line_ending.join(
        [
            "<!doctype html>",
            "<html>",
            '<head lang="en"><script src="site_libs/quarto.js"></script></head>',
            '<body><main id="app-shell"></main></body>',
            "</html>",
        ]
    )

    (import_map, _), (module, _), (errors, _), (authored, _) = scripts_of(
        page_document(source, {None: {}}, revision=REVISION, root="./")
    )

    assert import_map["type"] == "importmap"
    assert (module["type"], module["src"]) == (
        "module",
        "./../_studio/assets/runtime.js",
    )
    # The script that keeps page errors runs before the authored one.
    assert "type" not in errors and "src" not in errors
    assert authored["src"] == "site_libs/quarto.js"


def test_a_served_page_keeps_the_line_of_every_authored_line() -> None:
    source = "\n".join(
        [
            "<!doctype html>",
            "<html>",
            "<head><title>Brief</title></head>",
            '<body><main id="app-shell"></main>',
            "<script>broken();</script>",
            "</body></html>",
        ]
    )

    navigation = (Navigation("Course", {"brief": "Brief"}), "brief")
    for document in (
        page_document(source, {None: {}}, revision=REVISION, root="./"),
        page_document(
            source, {None: {}}, revision=REVISION, root="./", navigation=navigation
        ),
    ):
        assert document.splitlines()[4] == "<script>broken();</script>"


def test_the_import_map_resolves_marimo_studio_to_the_runtime() -> None:
    document = page_document(
        '<!doctype html><html><head></head><body><main id="app-shell"></main>'
        "</body></html>",
        {None: {}},
        revision=REVISION,
        root="./",
    )

    (_, imports), *_ = scripts_of(document)

    assert json.loads(imports) == {
        "imports": {"marimo-studio": "./../_studio/assets/runtime.js"}
    }


def test_a_document_without_a_head_is_refused() -> None:
    with pytest.raises(ViewProjectError):
        page_document("<p>loose</p>", {None: {}}, revision=REVISION, root="./")


@pytest.mark.parametrize(
    "source",
    [
        '<!doctype html>\n<html lang="en"><head></head><body></body></html>',
        "<!doctype html>\n<HTML><head></head><body></body></HTML>",
    ],
    ids=["html", "upper case"],
)
def test_the_document_names_its_revision_on_html(source: str) -> None:
    root = root_of(page_document(source, {None: {}}, revision=REVISION, root="./"))

    assert root is not None
    assert root["data-marimo-studio-revision"] == REVISION


def test_the_revision_takes_precedence_over_an_authored_one() -> None:
    source = (
        '<!doctype html><html data-marimo-studio-revision="forged">'
        "<head></head><body></body></html>"
    )

    root = root_of(page_document(source, {None: {}}, revision=REVISION, root="./"))

    assert root is not None
    assert root["data-marimo-studio-revision"] == REVISION


def test_a_document_without_html_gets_one_with_its_revision() -> None:
    document = page_document(
        "<head><title>t</title></head><p>body</p>",
        {None: {}},
        revision=REVISION,
        root="./",
    )

    root = root_of(document)

    assert root == {
        "data-marimo-studio-revision": REVISION,
        "data-marimo-studio-root": "./",
        "data-marimo-studio-sources": '{"":{}}',
    }
    assert scripts_of(document)[0][0]["type"] == "importmap"


def test_the_document_describes_each_notebook_its_page_reads() -> None:
    document = page_document(
        "<!doctype html><html><head></head><body></body></html>",
        {None: {"values": {"north": 'rows"'}}, "lab": {}},
        revision=REVISION,
        root="./",
    )

    root = root_of(document)

    assert root is not None
    assert json.loads(root["data-marimo-studio-sources"] or "") == {
        "": {"values": {"north": 'rows"'}},
        "lab": {},
    }


def test_an_exported_page_names_its_notebooks_and_escapes_navigation() -> None:
    sources = {
        None: {"snapshot": "./"},
        "lab": {"snapshot": "./sources/lab/", "values": {"total": "sum"}},
    }
    document = exported_document(
        "<html><head></head><body></body></html>",
        sources,
        revision=REVISION,
        assets="../_studio/assets",
        navigation=(
            Navigation("A & B", {"lesson": "<script>alert(1)</script>"}),
            "lesson",
        ),
    )
    (mapping, imports), (module, _), _, (_, notice) = scripts_of(document)
    assert mapping["type"] == "importmap"
    assert module["type"] == "module"
    assert module["src"] == json.loads(imports)["imports"]["marimo-studio"]
    assert "file:" in notice
    root = root_of(document)
    assert root is not None
    assert json.loads(root["data-marimo-studio-sources"] or "") == {
        "": sources[None],
        "lab": sources["lab"],
    }
