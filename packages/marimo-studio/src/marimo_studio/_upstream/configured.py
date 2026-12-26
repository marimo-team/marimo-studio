"""Connect to the hosts a workspace names by address.

marimo-export's `HostClient` decides which addresses it reaches, so Studio adds
no rule of its own here.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit

from marimo_studio._host.errors import Rejected, Unauthorized
from marimo_studio._host.notebooks import HostAddress
from marimo_studio._upstream.marimo import MarimoHost


def connect(
    name: str, address: HostAddress, environment: Mapping[str, str] | None
) -> MarimoHost:
    """A connection to host `name`, whose token is read now. Raises
    `ValueError` with the fix for a missing token and an address the host
    client refuses."""
    token = _token(name, address, os.environ if environment is None else environment)
    try:
        return MarimoHost.connect(address.url, token)
    except ValueError as error:
        raise ValueError(
            f"Studio cannot reach host {name!r} at {address.url}: {error} "
            f"Change url in its hosts.{name} table."
        ) from None


def _token(name: str, address: HostAddress, environment: Mapping[str, str]) -> str:
    """The bearer token of host `name`, as HTTP can carry it."""
    token = _written_token(name, address, environment)
    if not token.isascii() or not token.isprintable():
        raise ValueError(
            f"The token of host {name!r} in {address.token_env or address.token_file} "
            "must be one line of ASCII characters."
        )
    return token


def _written_token(
    name: str, address: HostAddress, environment: Mapping[str, str]
) -> str:
    if address.token_file is None:
        token = environment.get(address.token_env or "", "").strip()
        if not token:
            raise ValueError(
                f"Set {address.token_env} to the bearer token of host {name!r}."
            )
        return token
    try:
        token = address.token_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(
            f"Studio could not read the token of host {name!r}: {error}"
        ) from None
    if not token:
        raise ValueError(
            f"Write the bearer token of host {name!r} to {address.token_file}."
        )
    return token


_ITSELF = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0", "::"})
"""Names a server gives its own machine."""


def editor_page(address: HostAddress, shown: str) -> str | None:
    """The page `shown`, where a named host opened a notebook, as the author's
    browser reaches it, or None for one it cannot open.

    A host that names its own machine is reached where the workspace reaches
    it. The page carries no access token, so the host asks the author to sign
    in as it does for any browser."""
    page = urlsplit(shown)
    if page.scheme not in {"http", "https"} or page.hostname is None:
        return None
    if page.hostname in _ITSELF:
        named = urlsplit(address.url)
        page = page._replace(scheme=named.scheme, netloc=named.netloc)
    query = [
        (key, value)
        for key, value in parse_qsl(page.query, keep_blank_values=True)
        if key != "access_token"
    ]
    return page._replace(query=urlencode(query)).geturl()


def refusal(name: str, address: HostAddress, error: Exception | None) -> str:
    """Why host `name` did not answer, and what to check. None is a host that
    took too long."""
    if isinstance(error, Unauthorized):
        place = address.token_env or address.token_file
        return f"Host {name!r} refused Studio's token. Check the one in {place}."
    if isinstance(error, Rejected) and error.problem.status == 403:
        return f"Host {name!r} does not let Studio's token read this notebook."
    reason = (str(error or "") or "it took too long").rstrip(".")
    return (
        f"Host {name!r} at {address.url} did not answer: {reason}. Check the address "
        "and your connection. Name a private certificate authority in SSL_CERT_FILE."
    )
