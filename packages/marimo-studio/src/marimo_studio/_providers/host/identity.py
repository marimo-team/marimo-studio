"""Identify installed view providers, their starters, and publications."""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from packaging.utils import canonicalize_name

_ENTRY_POINT_NAME = re.compile(r"[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?")

BUILTIN_PROVIDER_DISTRIBUTION: Final = "marimo-studio"
VANILLA_PROVIDER_ID: Final = "marimo-studio/vanilla"

BUILTIN_PROVIDER_REQUIREMENTS: Final = MappingProxyType(
    {
        "marimo-studio/latex": "marimo-studio",
        "marimo-studio/notebook-kit": "marimo-studio[deno]",
        "marimo-studio/quarto": "marimo-studio",
        "marimo-studio/react": "marimo-studio[deno]",
        "marimo-studio/svelte": "marimo-studio[deno]",
        "marimo-studio/typst": "marimo-studio[typst]",
        VANILLA_PROVIDER_ID: "marimo-studio",
    }
)
DEFAULT_STARTER_ID: Final = f"{VANILLA_PROVIDER_ID}:default"


def provider_key(distribution: str, registration: str) -> str:
    """Derive the durable provider key from package and entry-point identity."""
    package = canonicalize_name(distribution)
    if not package or _ENTRY_POINT_NAME.fullmatch(registration) is None:
        raise ValueError("provider entry-point identity is invalid")
    return f"{package}/{registration}"


def starter_id(provider: str, key: str) -> str:
    """Qualify one provider-local starter key."""
    return f"{provider}:{key}"


@dataclass(frozen=True)
class ProviderProvenance:
    """Identify the installed provider code used for one publication."""

    key: str
    distribution: str
    version: str
    build_fingerprint: str

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "distribution": self.distribution,
            "version": self.version,
            "build_fingerprint": self.build_fingerprint,
        }
