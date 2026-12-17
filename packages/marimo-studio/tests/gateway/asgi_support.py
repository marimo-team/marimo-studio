"""What a browser sends to the gateway's origins: page headers and launch
key redemption."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from marimo_export.host import HostClient

from marimo_studio import _composition
from marimo_studio._gateway.app import Gateway, ViewSite
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.grant import Grant
from marimo_studio._host.values import Values

from ..upstream.support import Credentials, FakeHost


def page_headers(link: str) -> dict[str, str]:
    """What a browser sends with a request from a page of `link`'s origin to
    that origin."""
    parts = urlsplit(link)
    return {
        "Origin": f"{parts.scheme}://{parts.netloc}",
        "Sec-Fetch-Site": "same-origin",
    }


async def redeem(http: httpx.AsyncClient, link: str) -> httpx.Response:
    """Redeem a launch link as its launch page does: post the key in its
    fragment to its own path and query."""
    parts = urlsplit(link)
    target = f"{parts.path}?{parts.query}" if parts.query else parts.path
    key = parse_qs(parts.fragment)["key"][0]
    return await http.post(target, json={"key": key}, headers=page_headers(link))


@asynccontextmanager
async def composed_gateway(
    upstream: FakeHost,
    monkeypatch: pytest.MonkeyPatch,
    *,
    token: str,
    port: int,
    site: ViewSite | None = None,
    value_bytes: int | None = None,
    lens: bool = False,
    name: str = "marimo",
) -> AsyncGenerator[Gateway]:
    # Keep the fake's protocol responses while binding the production adapters.
    async with (
        HostClient(
            "http://127.0.0.1:9/api/marimo/v1",
            token,
            name=name,
            access_token="editor"
            if upstream.credentials is Credentials.EDITOR
            else None,
        ) as client,
        AsyncExitStack() as stack,
    ):
        monkeypatch.setattr(_composition, "_client", lambda _upstream: client)
        monkeypatch.setattr(
            _composition, "ClientFiles", lambda _client: upstream.files()
        )
        offered, capabilities = await _composition._capabilities(
            stack, upstream, value_bytes=value_bytes, lens=lens
        )
        gateway = Gateway(
            upstream,
            offered=offered,
            capabilities=capabilities,
            grant=Grant(
                serves(op for item in capabilities for op in item.operations),
                Values(any_selector=True),
            ),
            token=token,
            port=port,
            site=site,
        )
        stack.push_async_callback(gateway.aclose)
        yield gateway
