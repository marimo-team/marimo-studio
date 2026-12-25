"""Write controls and widgets as marimo 0.26.0 renders them.

marimo writes a plugin's arguments as JSON with `<` and `>` as `\\u` escapes,
HTML-escaped into `data-*` attributes, so a control inside `mo.ui.array` is
HTML inside JSON inside an attribute.
"""

from __future__ import annotations

import html
import json


def element(tag: str, children: str = "", **arguments: object) -> str:
    attributes = "".join(
        f" data-{name.replace('_', '-')}='{escaped(value)}'"
        for name, value in arguments.items()
    )
    return f"<{tag}{attributes}>{children}</{tag}>"


def escaped(value: object) -> str:
    text = json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e")
    text = html.escape(text).replace("\\", "&#92;")
    return text.replace("[", "&#91;").replace("]", "&#93;")


def control(name: str, plugin: str = "") -> str:
    plugin = plugin or element("marimo-slider", initial_value=1, label=None)
    return (
        f"<marimo-ui-element object-id='{name}' random-id='r'>"
        f"{plugin}</marimo-ui-element>"
    )


def widget(name: str, model: str) -> str:
    return control(
        name,
        element("marimo-anywidget", initial_value={"model_id": model}, model_id=model),
    )


def array(name: str, *items: str) -> str:
    leaves = [f"text/html:{item}" for item in items]
    return control(
        name,
        element(
            "marimo-dict",
            element("marimo-json-output", json_data=leaves, value_types="python"),
            element_ids={},
        ),
    )
