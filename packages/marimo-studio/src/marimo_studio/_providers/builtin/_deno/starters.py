"""Format starter source for Deno framework projects."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import PurePosixPath

PAGE_API = PurePosixPath("src/page-api.d.ts")
"""Where a TypeScript view declares the page API its code uses."""


def page_api() -> dict[PurePosixPath, str]:
    """The page API declarations a TypeScript starter places in the new view."""
    source = resources.files(__package__ or __name__).joinpath(PAGE_API.name)
    return {PAGE_API: source.read_text("utf-8")}


def typescript_string_array(values: tuple[str, ...], *, indent: str = "") -> str:
    """Render strings in the stable multiline form accepted by Deno fmt."""
    items = "".join(
        f"{indent}  {json.dumps(value, ensure_ascii=False)},\n" for value in values
    )
    return f"[\n{items}{indent}]"
