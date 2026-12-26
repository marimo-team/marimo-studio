"""What a browser sends to the gateway's origins: page headers and launch
key redemption."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from marimo_export.host import HostClient

from marimo_studio import _attach
from marimo_studio._composition import Assembly
from marimo_studio._gateway.app import Gateway, ViewSite
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._gateway.record import HostRecordFile
from marimo_studio._gateway.workspace import Sources
from marimo_studio._host.grant import Grant
from marimo_studio._host.values import Values

from ..upstream.support import Credentials, FakeHost

UNREAD = Sources(AsyncMock(), AsyncMock(), AsyncMock())
"""Notebooks for a shell whose test reads none."""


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
    lens: bool = False,
    name: str = "marimo",
) -> AsyncGenerator[Gateway]:
    # Keep the fake's protocol responses while binding the production adapters.
    async with HostClient(
        "http://127.0.0.1:9/api/marimo/v1",
        token,
        name=name,
        access_token="editor" if upstream.credentials is Credentials.EDITOR else None,
    ) as client:
        monkeypatch.setattr(_attach, "_client", lambda _upstream: client)
        monkeypatch.setattr(_attach, "ClientFiles", lambda _client: upstream.files())
        async with _attach.attach_host(upstream, None, lens=lens) as attachment:
            gateway = Gateway(
                upstream,
                offered=attachment.offered,
                capabilities=attachment.capabilities,
                grant=Grant(serves(attachment.extended), Values(any_selector=True)),
                token=token,
                port=port,
                site=site,
            )
            try:
                yield gateway
            finally:
                await gateway.aclose()


def published(assembly: Assembly) -> HostRecordFile:
    """The discovery record of the host API `assembly` serves."""
    assert assembly.record is not None
    return assembly.record
