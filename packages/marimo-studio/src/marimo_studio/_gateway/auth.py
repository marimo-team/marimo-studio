"""Admit host API requests from this machine that carry the Studio token.

The rules follow marimo's reference host. A request must come from a loopback
client and name a loopback address and the gateway's port in its `Host`
header, so a page on another origin cannot reach the gateway by rebinding a
domain name to 127.0.0.1. The token travels only as a bearer credential:
cookies and query parameters never authenticate.
"""

from __future__ import annotations

import hmac
import re
import secrets
from ipaddress import IPv6Address, ip_address

from marimo_studio._host.capability import Scope, header
from marimo_studio._host.errors import Problem
from marimo_studio._protocol import protocol

_PORT = re.compile(r"[0-9]{1,5}")


def new_token() -> str:
    """Draw the bearer token one gateway process accepts."""
    return secrets.token_urlsafe(32)


def is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


def host_header_ok(header: str | None, port: int) -> bool:
    """Whether a `Host` header names a loopback address and `port`."""
    if header is None:
        return False
    if header.startswith("["):
        name, closed, after = header.partition("]")
        if not closed or (after and not after.startswith(":")):
            return False
        name = name[1:]
        given = after[1:]
    else:
        name, _, given = header.partition(":")
    if not is_loopback(name):
        return False
    if given == "":
        return port == 80
    return _PORT.fullmatch(given) is not None and int(given) == port


def bearer_matches(authorization: str | None, token: str) -> bool:
    if authorization is None:
        return False
    scheme, _, credentials = authorization.partition(" ")
    if scheme.lower() != "bearer":
        return False
    # Header text is latin-1, and compare_digest rejects non-ASCII str.
    return hmac.compare_digest(credentials.strip().encode("latin-1"), token.encode())


def admit(scope: Scope, *, token: str, port: int) -> Problem | None:
    """The problem that refuses a request, or None to admit it."""
    client = scope.get("client")
    if client is None or not is_loopback(client[0]):
        return protocol.ForbiddenProblem(
            detail="The Studio API answers only this machine"
        )
    if not host_header_ok(header(scope, b"host"), port):
        return protocol.ForbiddenProblem(
            detail="The Studio API answers only its own address"
        )
    if not bearer_matches(header(scope, b"authorization"), token):
        return protocol.UnauthorizedProblem(
            detail="Send the token from Studio's host record as a bearer"
        )
    return None
