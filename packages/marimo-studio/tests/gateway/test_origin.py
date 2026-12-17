"""Which browser requests an origin admits, from the headers browsers send."""

from __future__ import annotations

from typing import Any

import pytest

from marimo_studio._gateway.origin import Origin
from marimo_studio._protocol import protocol

ORIGIN = Origin(49301)
OTHER = "http://127.0.0.1:49302"


def scope(
    method: str = "GET",
    *,
    client: str = "127.0.0.1",
    host: str = "127.0.0.1:49301",
    **headers: str,
) -> dict[str, Any]:
    names = {"site": b"sec-fetch-site", "origin": b"origin"}
    return {
        "type": "http",
        "method": method,
        "client": (client, 50000),
        "headers": [
            (b"host", host.encode()),
            *((names[name], value.encode()) for name, value in headers.items()),
        ],
    }


def test_the_origin_is_its_loopback_port() -> None:
    assert ORIGIN.url == "http://127.0.0.1:49301"


@pytest.mark.parametrize(
    "request_scope",
    [
        scope(site="same-origin"),
        scope(),
        scope("POST", site="same-origin", origin=ORIGIN.url),
        scope("POST", origin="http://localhost:49301", host="localhost:49301"),
    ],
    ids=["same-origin read", "no fetch metadata", "own mutation", "localhost"],
)
def test_the_origin_admits_its_own_pages(request_scope: dict[str, Any]) -> None:
    assert ORIGIN.refusal(request_scope, navigation=False) is None


@pytest.mark.parametrize(
    "request_scope",
    [
        scope(client="192.168.1.5", site="same-origin"),
        scope(host="127.0.0.1:49302", site="same-origin"),
        scope(host="studio.example:49301", site="same-origin"),
        scope(site="same-site", origin=OTHER),
        scope(site="cross-site", origin="https://example.invalid"),
        scope(site="same-origin", origin=OTHER),
        scope("POST", site="same-origin"),
        scope("PUT", origin=OTHER),
        scope(site="none"),
    ],
    ids=[
        "remote client",
        "other port in Host",
        "rebound name",
        "other port of the site",
        "other site",
        "other origin",
        "mutation without Origin",
        "mutation from another origin",
        "fetch from the address bar",
    ],
)
def test_the_origin_refuses_requests_from_elsewhere(
    request_scope: dict[str, Any],
) -> None:
    refused = ORIGIN.refusal(request_scope, navigation=False)

    assert isinstance(refused, protocol.ForbiddenProblem)


def test_a_navigation_the_person_started_is_admitted() -> None:
    assert ORIGIN.refusal(scope(site="none"), navigation=True) is None


def test_a_navigation_from_another_port_is_refused() -> None:
    refused = ORIGIN.refusal(scope(site="same-site"), navigation=True)

    assert isinstance(refused, protocol.ForbiddenProblem)


def test_a_framed_page_admits_a_frame_on_another_port_of_the_site() -> None:
    assert ORIGIN.refusal(scope(site="same-site"), navigation=True, framed=True) is None


def test_a_framed_page_refuses_a_frame_on_another_site() -> None:
    refused = ORIGIN.refusal(scope(site="cross-site"), navigation=True, framed=True)

    assert isinstance(refused, protocol.ForbiddenProblem)
