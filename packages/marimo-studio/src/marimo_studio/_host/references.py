"""References to notebook results: `[source:]target`.

A target alone, such as `total`, names a result of the view's default
notebook: the one the view sits beside, or the only one it uses. A result of
another notebook carries the name of its source, as in `lab:total` or
`lab:rows["a:b"]`. No cell name, value name, or selector starts with a source
name and a colon, so the split is exact:

    Reference.parse("lab:metrics.total")  # Reference("lab", "metrics.total")
    Reference.parse('rows["a:b"]')        # Reference(None, 'rows["a:b"]')

`bind` resolves a reference against the notebooks of a view. The page's
`Reference` module in `packages/protocol` follows the same rules, which
`protocols/studio/values/conformance/cases/references.json` pins.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal

WILDCARD = "*"
"""The target of a reference to every result of a notebook, such as `lab:*`."""

_SOURCE = re.compile(r"[a-z][a-z0-9-]*")
_REFERENCE = re.compile(r"(?:(?P<source>[a-z][a-z0-9-]*):)?(?P<target>.*)", re.DOTALL)


@dataclass(frozen=True, slots=True)
class Reference:
    """A target and the source that holds it, or `None` for the default."""

    source: str | None
    target: str

    @classmethod
    def parse(cls, text: str) -> Reference:
        found = _REFERENCE.fullmatch(text)
        assert found is not None
        return cls(found["source"], found["target"])

    def __str__(self) -> str:
        return self.target if self.source is None else f"{self.source}:{self.target}"


class SourceError(ValueError):
    """A reference names a notebook the view lacks, or does not say which."""

    def __init__(
        self,
        code: Literal["source-required", "unknown-source"],
        message: str,
        hint: str,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.hint = hint


def source_name(value: object) -> str:
    """Return `value` when it can name a source, or raise `ValueError`."""
    if not isinstance(value, str) or _SOURCE.fullmatch(value) is None:
        raise ValueError(
            f"Invalid notebook source {value!r}. Use lowercase letters, digits, "
            "and dashes, starting with a letter."
        )
    return value


def bind(text: str, sources: Collection[str | None]) -> Reference:
    """Resolve `text` against a view's `sources`, or raise `SourceError`.

    `sources` holds `None` for the notebook the view sits beside and the name
    of every other. A target without a source reads the default: that
    notebook, or the only source. Naming a default that has a name resolves
    to the same reference as leaving it out.
    """
    reference = Reference.parse(text)
    if reference.source in sources:
        return reference
    has_default = None in sources or len(sources) == 1
    if reference.source is None and has_default:
        return Reference(next(iter(sources)), reference.target)
    choices = [reference.target] if has_default else []
    if len(sources) > 1:
        named = sorted(name for name in sources if name is not None)
        choices.extend(str(Reference(name, reference.target)) for name in named)
    if reference.source is None:
        raise SourceError(
            "source-required",
            f"{text} does not say which notebook it reads.",
            f"Write {' or '.join(choices)}.",
        )
    raise SourceError(
        "unknown-source",
        f'{text} names the notebook "{reference.source}", which this view does '
        "not declare.",
        f"Declare [sources.{reference.source}] in view.toml, or write "
        f"{' or '.join(choices)}.",
    )
