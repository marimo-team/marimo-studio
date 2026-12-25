"""The controls and widget models a page mounts for an output.

Each case is markup marimo 0.26.0 writes for the Python expression its id
names, with short ids. `test_widgets_live.py` checks the same lookup against
a running marimo.
"""

from __future__ import annotations

import html
import json

import pytest

from marimo_studio._gateway.protocol.rendered import Widgets, widgets_of

from .marimo_markup import array, control, element, widget

HTML = "text/html"
MARKDOWN = "text/markdown"
JSON = "application/json"
MIMEBUNDLE = "application/vnd.marimo+mimebundle"


def prose(content: str) -> str:
    return f'<span class="markdown"><span class="paragraph">{content}</span></span>'


def medium(data: str) -> dict[str, str]:
    return {"mimetype": HTML, "data": data}


TYPED = "<marimo-ui-element object-id='hidden'></marimo-ui-element>"
"""A control's markup as text a notebook might hold in a string."""

RENDERED = {
    "slider": (HTML, control("a"), {"a"}, set()),
    "anywidget": (HTML, widget("a", "m"), {"a"}, {"m"}),
    "mo.mpl.interactive(figure)": (
        HTML,
        control(
            "a", element("marimo-mpl-interactive", initial_value={"model_id": "m"})
        ),
        {"a"},
        {"m"},
    ),
    "mo.ui.array([slider, anywidget])": (
        HTML,
        array("a", control("b"), widget("c", "m")),
        {"a", "b", "c"},
        {"m"},
    ),
    "mo.ui.array([mo.ui.array([anywidget])])": (
        HTML,
        array("a", array("b", widget("c", "m"))),
        {"a", "b", "c"},
        {"m"},
    ),
    "[slider, {'x': anywidget}]": (
        JSON,
        json.dumps(
            [f"text/html:{control('a')}", {"x": f"text/html:{widget('b', 'm')}"}]
        ),
        {"a", "b"},
        {"m"},
    ),
    "mo.md(f'{slider}')": (MARKDOWN, prose(control("a")), {"a"}, set()),
    "mo.callout(anywidget)": (
        HTML,
        element("marimo-callout-output", html=widget("a", "m"), kind="neutral"),
        {"a"},
        {"m"},
    ),
    "mo.accordion({f'{slider}': anywidget})": (
        HTML,
        element("marimo-accordion", widget("b", "m"), labels=[prose(control("a"))]),
        {"a", "b"},
        {"m"},
    ),
    "mo.ui.tabs({f'{slider}': slider})": (
        HTML,
        control(
            "a",
            element(
                "marimo-tabs",
                f"<div data-kind='tab'>{control('c')}</div>",
                tabs=[prose(control("b"))],
            ),
        ),
        {"a", "b", "c"},
        set(),
    ),
    "mo.ui.checkbox(label=f'{slider}')": (
        HTML,
        control("a", element("marimo-checkbox", label=prose(control("b")))),
        {"a", "b"},
        set(),
    ),
    "mo.stat(1, slot=slider)": (
        HTML,
        element(
            "marimo-stat",
            value=1,
            slot={"_serialized_mime_bundle": medium(control("a"))},
        ),
        {"a"},
        set(),
    ),
    "mo.ui.table([{'x': slider, 'y': [slider]}])": (
        HTML,
        control(
            "a",
            element(
                "marimo-table",
                data=json.dumps(
                    [{"x": medium(control("b")), "y": [medium(control("c"))]}]
                ),
            ),
        ),
        {"a", "b", "c"},
        set(),
    ),
    "mo.as_html(object with a mimebundle of a slider)": (
        HTML,
        element(
            "marimo-mime-renderer",
            mime=MIMEBUNDLE,
            data={HTML: control("a"), "text/plain": TYPED, "__metadata__": {}},
        ),
        {"a"},
        set(),
    ),
    "an object with a mimebundle of an anywidget": (
        MIMEBUNDLE,
        json.dumps({HTML: widget("a", "m"), "text/plain": TYPED}),
        {"a"},
        {"m"},
    ),
}

TEXT = {
    "a plain text output": ("text/plain", TYPED),
    "a CSV output": ("text/csv", TYPED),
    "a value of a data tree": (JSON, json.dumps([TYPED])),
    "a string leaf": (JSON, json.dumps([f"text/plain:{TYPED}"])),
    "a JSON string": (JSON, json.dumps(f"text/html:{TYPED}")),
    "a key of a data tree": (JSON, json.dumps({f"text/html:{TYPED}": 1})),
    "mo.json({'a': 'text/html:...'})": (
        HTML,
        element(
            "marimo-json-output", json_data=[f"text/html:{TYPED}"], value_types="json"
        ),
    ),
    "mo.plain_text(...)": (HTML, f"<pre>{html.escape(TYPED)}</pre>"),
    "a comment": (HTML, f"<!-- {TYPED} -->"),
    "a script": (HTML, f"<script>const markup = `{TYPED}`;</script>"),
    "a text area": (HTML, f"<textarea>{TYPED}</textarea>"),
    "an attribute of another element": (HTML, f'<p title="{TYPED}">text</p>'),
    "the page of an iframe": (HTML, f'<iframe srcdoc="{TYPED}"></iframe>'),
    "a table cell of an object that only resembles a medium": (
        HTML,
        element(
            "marimo-table",
            data=json.dumps([{"x": {"mimetype": [HTML], "data": TYPED}}]),
        ),
    ),
    "a stat's label": (HTML, element("marimo-stat", value=1, label=TYPED)),
}


@pytest.mark.parametrize("case", RENDERED)
def test_an_output_mounts_the_widgets_marimo_nests_in_it(case: str) -> None:
    mimetype, data, controls, models = RENDERED[case]

    assert widgets_of(mimetype, data) == Widgets(frozenset(controls), frozenset(models))


@pytest.mark.parametrize("case", TEXT)
def test_text_that_looks_like_a_control_mounts_none(case: str) -> None:
    assert widgets_of(*TEXT[case]) == Widgets()


def test_the_value_of_a_text_field_mounts_nothing_but_the_field() -> None:
    field = control("a", element("marimo-text", initial_value=TYPED, label=None))

    assert widgets_of(HTML, field) == Widgets(frozenset({"a"}))


@pytest.mark.parametrize(
    "malformed",
    [
        "<marimo-json-output data-json-data='[&quot;text/html:<marimo-ui-element'>",
        "<marimo-anywidget data-model-id='m'></marimo-anywidget>",
        "<![x marimo-ui-element",
        "<marimo-ui-element object-id='",
    ],
)
def test_malformed_markup_keeps_the_widgets_before_it(malformed: str) -> None:
    assert widgets_of(HTML, control("a") + malformed) == Widgets(frozenset({"a"}))
