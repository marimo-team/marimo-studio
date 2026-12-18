"""Request keys, session ids, and attachment identities that Studio mints.

Each starts with a prefix drawn once per process. The host echoes a key as
`request_id` on every event its request causes, and an identity or editor
session id as the `identity` of the attachment it opens, so the gateway
recognizes its own emulation and keeps it out of the streams it relays.
Clients cannot predict the prefix, so a client's key or identity never
matches it.
"""

from __future__ import annotations

import secrets
from typing import NewType

RequestKey = NewType("RequestKey", str)

_PREFIX = f"studio-{secrets.token_hex(8)}-"

IDENTITY = f"{_PREFIX}gateway"
"""The `Marimo-Attachment-Identity` of the host streams Studio opens for itself."""


def new_key() -> RequestKey:
    """Mint a fresh `Idempotency-Key` for one logical Studio request."""
    return RequestKey(_PREFIX + secrets.token_hex(12))


def new_shared_key() -> RequestKey:
    """Mint an `Idempotency-Key` for work Studio does as an ordinary client of
    the host, whose events every attached client sees."""
    return RequestKey(secrets.token_hex(16))


def new_identity() -> str:
    """Mint a fresh identity of Studio's own, for an editor session id or an
    attachment Studio must find again on a stream."""
    return _PREFIX + secrets.token_hex(12)


def is_own(value: str) -> bool:
    """Whether this process minted the key, session id, or identity a host
    echoed as `request_id` or as an attachment's `identity`."""
    return value.startswith(_PREFIX)
