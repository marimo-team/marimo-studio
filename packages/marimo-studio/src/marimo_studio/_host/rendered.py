"""Find the controls and widget models that marimo's renderer mounts for media.

A page renders a cell's output with marimo's own `OutputRenderer` and
plugins, which `packages/outputs` builds from marimo's frontend.
`widgets_of` reads the media types, elements, and attributes that renderer
mounts, so text that only looks like a widget names none:

- `text/html`, `text/markdown`, and `text/latex` are HTML. In
  `application/json`, a string such as `text/html:<b>1</b>` is a medium of
  its own, and a mimebundle holds one medium per type. The other media types
  mount no widget.
- A `marimo-ui-element` is a control, named by its `object-id`. A
  `marimo-anywidget` and a `marimo-mpl-interactive` each show a widget model,
  which a `data-*` attribute names.
- Most marimo elements hold their content as children. The ones that hold it
  in a `data-*` attribute, as JSON, are read here by name: `mo.ui.array`
  and `mo.ui.dictionary` list their elements in a `marimo-json-output`, a
  table holds the media of its cells, and labels are HTML.

An element whose content arrives through a function call, such as `mo.lazy`
and the later pages of a table, holds none of it here. `widgets_returned`
reads it from the call's result.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from html.parser import HTMLParser

_WIDGET = re.compile("marimo-(?:ui-element|anywidget|mpl-interactive)")
"""The elements that mount a control or a widget model. HTML and JSON escapes
leave a tag's name as it is, so text without one holds no widget at any depth."""

_HTML = frozenset({"text/html", "text/markdown", "text/latex"})
_JSON = "application/json"
_MIMEBUNDLE = "application/vnd.marimo+mimebundle"
_METADATA = "__metadata__"

_HTML_ATTRIBUTES: Mapping[str, tuple[str, ...]] = {
    "marimo-accordion": ("data-labels",),
    "marimo-callout-output": ("data-html",),
    "marimo-nav-menu": ("data-items",),
    "marimo-progress": ("data-title", "data-subtitle"),
    "marimo-tabs": ("data-tabs",),
}
"""The attributes whose strings an element renders as HTML, beside the label
of a UI element."""

_TEXT_ELEMENTS = frozenset(
    {"iframe", "noembed", "noframes", "plaintext", "textarea", "title", "xmp"}
)
"""The elements, beside `script` and `style`, whose content is text."""


@dataclass(frozen=True)
class Widgets:
    """The ids of controls and of widget models."""

    controls: frozenset[str] = frozenset()
    models: frozenset[str] = frozenset()

    @classmethod
    def all(cls, widgets: Iterable[Widgets]) -> Widgets:
        """The widgets of every member of `widgets`."""
        members = tuple(widgets)
        return cls(
            frozenset().union(*(member.controls for member in members)),
            frozenset().union(*(member.models for member in members)),
        )


def widgets_of(mimetype: str, data: str) -> Widgets:
    """The controls and widget models a page mounts for `data`."""
    if _WIDGET.search(data) is None:
        return Widgets()
    found = _Found()
    found.media(mimetype, data)
    return Widgets(frozenset(found.controls), frozenset(found.models))


def widgets_returned(value: object) -> Widgets:
    """The controls and widget models a page mounts for what a control's
    function returned: the HTML of `mo.lazy`, or the rows of a table."""
    found = _Found()
    if isinstance(value, dict):
        found.html(value.get("html"))
        found.rows(value.get("data"))
    return Widgets(frozenset(found.controls), frozenset(found.models))


class _Found:
    """The widgets of one medium, collected through the media nested in it."""

    def __init__(self) -> None:
        self.controls: set[str] = set()
        self.models: set[str] = set()

    def media(self, mimetype: object, data: object) -> None:
        if not isinstance(mimetype, str):
            return
        if mimetype in _HTML:
            self.html(data)
        elif mimetype == _JSON:
            self.tree(_parsed(data))
        elif mimetype == _MIMEBUNDLE:
            bundle = _parsed(data)
            if isinstance(bundle, list) and bundle:
                bundle = bundle[0]
            if isinstance(bundle, dict):
                for kind, content in bundle.items():
                    if kind != _METADATA:
                        self.media(kind, content)

    def html(self, text: object) -> None:
        if not isinstance(text, str) or _WIDGET.search(text) is None:
            return
        elements = _Elements(self)
        try:
            elements.feed(text)
            elements.close()
        except AssertionError:
            # Python's parser asserts on some malformed declarations, such as
            # `<![x`. The widgets before one still count.
            return

    def markup(self, value: object) -> None:
        """Every string in `value` as HTML."""
        for text in _strings(value):
            self.html(text)

    def tree(self, value: object) -> None:
        """`value` as marimo's JSON tree shows it: each string that starts with
        a media type it renders is a medium. A value that is no container shows
        as text."""
        if not isinstance(value, (dict, list)):
            return
        for text in _strings(value):
            mimetype, colon, data = text.partition(":")
            if colon and (
                mimetype in {"text/html", "text/markdown"}
                or mimetype.startswith("application/")
            ):
                self.media(mimetype, data)

    def rows(self, value: object) -> None:
        """The cells of a table's rows."""
        rows = _parsed(value)
        for row in rows if isinstance(rows, list) else ():
            for cell in row.values() if isinstance(row, dict) else ():
                self.cell(cell)

    def cell(self, value: object) -> None:
        """A value a table cell or a stat shows, which renders when it is a
        medium, an object marimo serialized with one, or a list of media."""
        for item in value if isinstance(value, list) else (value,):
            if not isinstance(item, dict):
                continue
            if "mimetype" not in item:
                item = (
                    item.get("_serialized_mime_bundle")
                    or item.get("serialized_mime_bundle")
                    or {}
                )
            if isinstance(item, dict):
                self.media(item.get("mimetype"), item.get("data"))


class _Elements(HTMLParser):
    def __init__(self, found: _Found) -> None:
        super().__init__(convert_charrefs=True)
        self._found = found
        self._text: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._text is not None:
            return
        if tag in _TEXT_ELEMENTS:
            self._text = tag
            return
        if not tag.startswith("marimo-"):
            return
        attributes: dict[str, str | None] = {}
        for name, value in attrs:
            attributes.setdefault(name, value)

        def content(name: str) -> object:
            """The parsed attribute `name`, or None when it holds no widget."""
            text = attributes.get(name)
            return None if text is None or not _WIDGET.search(text) else _parsed(text)

        found = self._found
        match tag:
            case "marimo-ui-element":
                if control := attributes.get("object-id"):
                    found.controls.add(control)
            case "marimo-anywidget":
                self._model(_parsed(attributes.get("data-model-id")))
            case "marimo-mpl-interactive":
                value = _parsed(attributes.get("data-initial-value"))
                self._model(value.get("model_id") if isinstance(value, dict) else None)
            case "marimo-json-output":
                if _parsed(attributes.get("data-value-types")) != "json":
                    found.tree(content("data-json-data"))
            case "marimo-mime-renderer":
                found.media(_parsed(attributes.get("data-mime")), content("data-data"))
            case "marimo-table":
                found.rows(content("data-data"))
            case "marimo-stat":
                # A stat shows its label as text.
                found.cell(content("data-slot"))
                return
            case _:
                for name in _HTML_ATTRIBUTES.get(tag, ()):
                    found.markup(content(name))
        found.markup(content("data-label"))

    def handle_endtag(self, tag: str) -> None:
        if tag == self._text:
            self._text = None

    def _model(self, model: object) -> None:
        if isinstance(model, str) and model:
            self._found.models.add(model)


def _parsed(value: object) -> object:
    """A string parsed as JSON, or None when it is not JSON. Any other value
    is already parsed."""
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (ValueError, RecursionError):
        return None


def _strings(value: object) -> list[str]:
    """The strings in `value` that may hold a widget, without the keys of its
    objects."""
    found: list[str] = []
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str) and _WIDGET.search(item):
            found.append(item)
    return found
