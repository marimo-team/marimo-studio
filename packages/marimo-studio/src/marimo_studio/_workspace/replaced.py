"""Name the replacement for a setting an earlier Studio release wrote.

Studio reads only the current configuration shapes. When a notebook, project,
or view project still holds a shape this release replaced, the error names
the replacement and the exact edit, so an upgrade needs no guesswork.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from marimo_studio.errors import ReplacedConfigurationError

UPGRADE_PAGE = "https://marimo-team.github.io/marimo-studio/guide/upgrade"
_RUNTIME_HOSTS = {"server": "server", "wasm": "browser", "zero-python": "snapshot"}


def _quoted(values: list[str]) -> str:
    return "[" + ", ".join(f'"{value}"' for value in values) + "]"


def _edit(field: str, value: object) -> str:
    if field == "cells":
        aliases = ", ".join(sorted(value)) if isinstance(value, Mapping) else ""
        return (
            f"Name each aliased cell ({aliases}) in the notebook, as "
            "`def name(...)` after `@app.cell`, use those names in "
            '`<marimo-cell name="...">`, then delete [tool.marimo-studio.cells]. '
            "`marimo-studio notebook inspect` lists the cells."
        )
    if field == "runtime":
        host = _RUNTIME_HOSTS.get(str(value), "server")
        host = "server" if host == "snapshot" else host
        return f'Replace runtime = "{value}" with host = "{host}".'
    if field == "runtimes":
        listed = [str(item) for item in value] if isinstance(value, list) else []
        hosts = list(dict.fromkeys(_RUNTIME_HOSTS.get(item, item) for item in listed))
        return f"Replace runtimes = {_quoted(listed)} with hosts = {_quoted(hosts)}."
    if field == "preserve_session":
        return (
            "Delete preserve_session. `marimo-studio serve` gives each reader "
            "a private session."
        )
    return (
        "Delete show_cell_logs. A `<marimo-cell>` host shows the cell's console output."
    )


_REPLACED_FIELDS = (
    "cells",
    "runtime",
    "runtimes",
    "preserve_session",
    "show_cell_logs",
)


def reject_replaced_fields(data: Mapping[str, object], path: Path) -> None:
    """Raise `ReplacedConfigurationError` for each `[tool.marimo-studio]`
    setting of Studio 0.4 that ``data`` still holds."""
    fields = tuple(field for field in _REPLACED_FIELDS if field in data)
    if not fields:
        return
    edits = " ".join(_edit(field, data[field]) for field in fields)
    raise ReplacedConfigurationError(
        f"[tool.marimo-studio] in {path} uses settings that this release "
        f"replaced: {', '.join(fields)}.",
        path=path,
        fields=fields,
        hint=f"{edits} See {UPGRADE_PAGE}.",
    )


def reject_replaced_manifest(data: Mapping[str, object], path: Path) -> None:
    """Raise `ReplacedConfigurationError` for a view.toml of schema 1."""
    schema = data.get("schema")
    if type(schema) is not int or schema != 1:
        return
    raise ReplacedConfigurationError(
        f"{path} uses view.toml schema 1, which schema 2 replaced.",
        path=path,
        fields=("schema",),
        hint=(
            "Set schema = 2 and list what the page does with the notebook, "
            'such as capabilities = ["run", "controls", "values"], or '
            f"capabilities = [] for a read-only view. See {UPGRADE_PAGE}."
        ),
    )
