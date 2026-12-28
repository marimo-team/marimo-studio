"""Validate projection targets at provider and artifact boundaries.

Value and output targets name values: a value ``view.toml`` declares, such
as ``order-counts``, or a marimo-export value selector, such as
``metrics.total`` or ``report.rows[0]["label"]``. Cell targets name a notebook
cell. An author writes each as a reference, ``[source:]target``.
"""

from __future__ import annotations

import re

from marimo_export.values import MAX_SELECTOR_BYTES, ValueSelector

from marimo_studio._host.references import WILDCARD, Reference, source_name
from marimo_studio._host.values import is_value_name

_CELL_ALIAS = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")

MAX_CELL_TARGETS = 256
MAX_VALUE_TARGETS = 100
# Renders one view declares, and files one render publishes.
MAX_RENDERS = 32
MAX_RENDER_FILES = 1_024
# A projection target holds at most one selector, and cell names are shorter.
MAX_TARGET_BYTES = MAX_SELECTOR_BYTES


class UnpairedUTF16SurrogateError(ValueError):
    """Text contains a UTF-16 surrogate without its required pair."""


def normalize_utf16_surrogate_pairs(value: str) -> str:
    """Return Unicode scalar text and reject unpaired UTF-16 surrogates."""
    normalized: list[str] = []
    index = 0
    while index < len(value):
        codepoint = ord(value[index])
        if 0xD800 <= codepoint <= 0xDBFF:
            if index + 1 >= len(value):
                raise UnpairedUTF16SurrogateError(
                    "text contains an unpaired UTF-16 surrogate"
                )
            trailing = ord(value[index + 1])
            if not 0xDC00 <= trailing <= 0xDFFF:
                raise UnpairedUTF16SurrogateError(
                    "text contains an unpaired UTF-16 surrogate"
                )
            normalized.append(
                chr(0x10000 + ((codepoint - 0xD800) << 10) + (trailing - 0xDC00))
            )
            index += 2
            continue
        if 0xDC00 <= codepoint <= 0xDFFF:
            raise UnpairedUTF16SurrogateError(
                "text contains an unpaired UTF-16 surrogate"
            )
        normalized.append(value[index])
        index += 1
    return "".join(normalized)


def cell_names(value: object) -> tuple[str, ...]:
    """Read a list of distinct notebook cell names, keeping its order."""
    if not isinstance(value, (list, tuple)):
        raise ValueError("cells must be a list of cell names")
    if len(value) > MAX_CELL_TARGETS:
        raise ValueError(f"cells lists more than {MAX_CELL_TARGETS} names")
    names: list[str] = []
    for item in value:
        try:
            name = validate_projection_target("cell", item)
        except ValueError:
            raise ValueError(
                f"cells lists {item!r}, which is not the name of a cell"
            ) from None
        if name in names:
            raise ValueError(f"cells lists {item!r} more than once")
        names.append(name)
    return tuple(names)


def validate_projection_target(kind: str, target: object) -> str:
    """Return one canonical target for its declared projection kind."""
    if not isinstance(target, str) or not target or target != target.strip():
        raise ValueError("Targets must be non-empty with no surrounding whitespace")
    if kind == "cell":
        value = normalize_utf16_surrogate_pairs(target)
        if len(value.encode("utf-8")) > MAX_TARGET_BYTES:
            raise ValueError(f"cell target exceeds the {MAX_TARGET_BYTES}-byte limit")
        if (
            value != target
            or value == "_"
            or not (value.isidentifier() or _CELL_ALIAS.fullmatch(value) is not None)
        ):
            raise ValueError("Cell targets must be canonical notebook cell names")
        return value
    if kind in {"value", "output"}:
        if is_value_name(target):
            return target
        return ValueSelector(target).source
    raise ValueError("Projection site kind is invalid")


def validate_reference(kind: str, text: object) -> str:
    """Return one canonical reference to a result of its projection kind."""
    if not isinstance(text, str):
        raise ValueError("Targets must be non-empty with no surrounding whitespace")
    reference = Reference.parse(text)
    # A colon inside a selector follows a bracket, so one before any bracket
    # ends a word that was meant as a source name.
    prefix, colon, _ = reference.target.partition(":")
    if colon and "[" not in prefix:
        source_name(prefix)
    target = validate_projection_target(kind, reference.target)
    return str(Reference(reference.source, target))


def validate_wildcard(text: str) -> None:
    """Check the scope of an element whose target page code changes."""
    if Reference.parse(text).target != WILDCARD:
        raise ValueError(
            'data-marimo-allow must be "*", with the source first in a view over '
            'several notebooks, such as "lab:*"'
        )
