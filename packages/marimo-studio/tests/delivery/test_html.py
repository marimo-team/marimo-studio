import json
from html.parser import HTMLParser

import pytest

from marimo_studio._delivery.pages.html import runtime_document, site_document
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
        runtime_document(source, REVISION, root="./")
    )

    assert import_map["type"] == "importmap"
    assert (module["type"], module["src"]) == (
        "module",
        "./../_studio/assets/runtime.js",
    )
    # The script that keeps page errors runs before the authored one.
    assert "type" not in errors and "src" not in errors
    assert authored["src"] == "site_libs/quarto.js"


class _Navigation:
    title = "Course"

    def __init__(self) -> None:
        self.pages = {"brief": "Brief"}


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

    for document in (
        runtime_document(source, REVISION, root="./"),
        site_document(
            source,
            site=_Navigation(),
            page="brief",
            root="./",
            sources={},
            revision=REVISION,
        ),
    ):
        assert document.splitlines()[4] == "<script>broken();</script>"


def test_the_import_map_resolves_marimo_studio_to_the_runtime() -> None:
    document = runtime_document(
        '<!doctype html><html><head></head><body><main id="app-shell"></main>'
        "</body></html>",
        REVISION,
        root="./",
    )

    (_, imports), *_ = scripts_of(document)

    assert json.loads(imports) == {
        "imports": {"marimo-studio": "./../_studio/assets/runtime.js"}
    }


def test_a_document_without_a_head_is_refused() -> None:
    with pytest.raises(ViewProjectError):
        runtime_document("<p>loose</p>", REVISION, root="./")


@pytest.mark.parametrize(
    "source",
    [
        '<!doctype html>\n<html lang="en"><head></head><body></body></html>',
        "<!doctype html>\n<HTML><head></head><body></body></HTML>",
    ],
    ids=["html", "upper case"],
)
def test_the_document_names_its_revision_on_html(source: str) -> None:
    root = root_of(runtime_document(source, REVISION, root="./"))

    assert root is not None
    assert root["data-marimo-studio-revision"] == REVISION


def test_the_revision_takes_precedence_over_an_authored_one() -> None:
    source = (
        '<!doctype html><html data-marimo-studio-revision="forged">'
        "<head></head><body></body></html>"
    )

    root = root_of(runtime_document(source, REVISION, root="./"))

    assert root is not None
    assert root["data-marimo-studio-revision"] == REVISION


def test_a_document_without_html_gets_one_with_its_revision() -> None:
    document = runtime_document(
        "<head><title>t</title></head><p>body</p>", REVISION, root="./"
    )

    root = root_of(document)

    assert root == {
        "data-marimo-studio-revision": REVISION,
        "data-marimo-studio-root": "./",
    }
    assert scripts_of(document)[0][0]["type"] == "importmap"


def test_the_document_names_the_variable_each_declared_value_reads() -> None:
    document = runtime_document(
        "<!doctype html><html><head></head><body></body></html>",
        REVISION,
        root="./",
        variables={"order-counts": "orders", "north": 'rows"'},
    )

    root = root_of(document)

    assert root is not None
    assert json.loads(root["data-marimo-studio-values"] or "") == {
        "north": 'rows"',
        "order-counts": "orders",
    }


def test_a_view_that_declares_no_values_names_none() -> None:
    root = root_of(
        runtime_document(
            "<!doctype html><html><head></head><body></body></html>",
            REVISION,
            root="./",
        )
    )

    assert root is not None
    assert "data-marimo-studio-values" not in root


def test_exported_site_loads_the_runtime_and_escapes_navigation_labels() -> None:
    class Course:
        title = "A & B"

        def __init__(self) -> None:
            self.pages = {"lesson": "<script>alert(1)</script>"}

    sources = {"lab": {"snapshot": "./sources/lab/"}}
    document = site_document(
        "<html><head></head><body></body></html>",
        site=Course(),
        page="lesson",
        root="./",
        sources=sources,
    )
    (mapping, imports), (module, _), _, (_, notice) = scripts_of(document)
    assert mapping["type"] == "importmap"
    assert module["type"] == "module"
    assert module["src"] == json.loads(imports)["imports"]["marimo-studio"]
    assert "file:" in notice
    root = root_of(document)
    assert root is not None
    assert json.loads(root["data-marimo-studio-sources"] or "") == sources
