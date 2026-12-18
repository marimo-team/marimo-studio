"""Resolve the installation of the Studio running this process."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from urllib.error import URLError
from urllib.parse import quote, urlparse
from urllib.request import url2pathname

STUDIO_DISTRIBUTION = "marimo-studio"

_LOGGER = logging.getLogger("marimo.studio")


@dataclass(frozen=True)
class InvokingDistribution:
    """The version and direct source of a distribution in this environment."""

    name: str
    version: str
    editable: Path | None = None
    url: str | None = None
    """PEP 508 direct reference for an archive, a directory, or a VCS commit."""

    @property
    def requirement(self) -> str:
        """Return the requirement in the form Marimo's runtime overlay accepts."""
        if self.editable is not None:
            return f"-e {self.editable}"
        if self.url is not None:
            return f"{self.name} @ {self.url}"
        return f"{self.name}=={self.version}"


def invoking_studio() -> InvokingDistribution | None:
    """Return the running Studio's source, or `None` without installed metadata."""
    return invoking_distribution(STUDIO_DISTRIBUTION)


def invoking_distribution(name: str) -> InvokingDistribution | None:
    """Read the installed distribution's version and PEP 610 direct source."""
    try:
        installed = distribution(name)
    except PackageNotFoundError:
        return None
    return distribution_source(
        name, installed.version, installed.read_text("direct_url.json")
    )


def distribution_source(
    name: str, version: str, recorded: str | None
) -> InvokingDistribution:
    """Resolve the direct source recorded in distribution metadata."""
    if recorded is None:
        return InvokingDistribution(name, version)
    try:
        direct_url = json.loads(recorded)
        url = str(direct_url["url"])
        vcs = direct_url.get("vcs_info")
        editable = bool(direct_url.get("dir_info", {}).get("editable"))
        subdirectory = str(direct_url.get("subdirectory") or "")
    except (AttributeError, KeyError, TypeError, ValueError):
        _LOGGER.warning("Ignoring unreadable %s direct_url.json", name)
        return InvokingDistribution(name, version)
    # The project sits in this folder of the recorded source, as in a
    # monorepo, and the direct reference keeps it as a URL fragment.
    fragment = f"#subdirectory={quote(subdirectory)}" if subdirectory else ""
    if isinstance(vcs, dict):
        kind, commit = vcs.get("vcs"), vcs.get("commit_id")
        if kind and commit:
            return InvokingDistribution(
                name, version, url=f"{kind}+{url}@{commit}{fragment}"
            )
        return InvokingDistribution(name, version)
    parsed = urlparse(url)
    if parsed.scheme != "file":
        return InvokingDistribution(name, version, url=url + fragment)
    path = _local_path(parsed.netloc, parsed.path)
    if path is not None and editable:
        path /= subdirectory
    if path is None or not (path.is_dir() if editable else path.exists()):
        _LOGGER.warning(
            "%s was installed from %s, which is no longer available. "
            "Using %s==%s instead.",
            name,
            url,
            name,
            version,
        )
        return InvokingDistribution(name, version)
    if editable:
        return InvokingDistribution(name, version, editable=path)
    return InvokingDistribution(name, version, url=url + fragment)


def file_url_path(url: str) -> Path | None:
    """Return the local path of a `file:` URL, or `None` for another scheme."""
    parsed = urlparse(url.partition("#")[0])
    if parsed.scheme != "file":
        return None
    return _local_path(parsed.netloc, parsed.path)


def _local_path(authority: str, path: str) -> Path | None:
    # A network share keeps its host in the URL authority.
    share = authority not in ("", "localhost")
    try:
        return Path(url2pathname(f"//{authority}{path}" if share else path))
    except URLError:
        return None
