"""Match a request path below an API base to a route of its route table."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import unquote

from marimo_studio._protocol.routes import Route

_PARAMETER = r"[^/]+"
# A matched path never climbs out of the API base once it is forwarded.
_DOT_SEGMENTS = frozenset({".", ".."})


def _pattern(path: str) -> re.Pattern[str]:
    parts = re.split(r"\{(\w+)\}", path)
    source = "".join(
        f"(?P<{part}>{_PARAMETER})" if index % 2 else re.escape(part)
        for index, part in enumerate(parts)
    )
    return re.compile(source)


Table = Sequence[tuple[re.Pattern[str], Route]]


def route_table(routes: Sequence[Route]) -> Table:
    return tuple((_pattern(route.path), route) for route in routes)


@dataclass(frozen=True)
class Matched:
    """The route a request names, with its decoded path parameters."""

    route: Route
    parameters: dict[str, str]


@dataclass(frozen=True)
class WrongMethod:
    """The path names routes, none of them for the request's method."""

    allowed: tuple[str, ...]


def match(method: str, path: str, table: Table) -> Matched | WrongMethod | None:
    """Match `path`, still percent-encoded, so an encoded `/` stays inside
    its segment. None when no route of `table` has the path."""
    allowed: set[str] = set()
    for pattern, route in table:
        found = pattern.fullmatch(path)
        if found is None:
            continue
        parameters = {name: unquote(value) for name, value in found.groupdict().items()}
        if _DOT_SEGMENTS.intersection(parameters.values()):
            return None
        if route.method == method:
            return Matched(route, parameters)
        allowed.add(route.method)
    return WrongMethod(tuple(sorted(allowed))) if allowed else None
