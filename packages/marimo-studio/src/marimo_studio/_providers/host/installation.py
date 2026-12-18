"""Tell a person how to give the running Studio a provider's requirement."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, distribution, requires, version
from pathlib import Path
from urllib.parse import unquote, urlparse

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

_STUDIO_DISTRIBUTION = canonicalize_name("marimo-studio")


def requirement_installed(value: str, seen: frozenset[str] = frozenset()) -> bool:
    """Return whether this environment satisfies the requirement `value`.

    A requirement on Studio's extras, such as `marimo-studio[deno]`, holds
    when every package the extras add is installed at a matching version.
    """
    requirement = Requirement(value)
    if requirement.url is not None:
        return False
    try:
        installed = Version(version(requirement.name))
    except PackageNotFoundError:
        return False
    if requirement.specifier and not requirement.specifier.contains(
        installed,
        prereleases=True,
    ):
        return False
    if not requirement.extras:
        return True
    if canonicalize_name(requirement.name) != _STUDIO_DISTRIBUTION:
        return False
    base_environment = {key: str(value) for key, value in default_environment().items()}
    base_environment["extra"] = ""
    declared = [Requirement(value) for value in requires(requirement.name) or ()]
    optional = []
    for extra in sorted(requirement.extras):
        extra_environment = {**base_environment, "extra": extra}
        selected = [
            dependency
            for dependency in declared
            if dependency.marker is not None
            and not dependency.marker.evaluate(
                environment=base_environment,
                context="requirement",
            )
            and dependency.marker.evaluate(
                environment=extra_environment,
                context="requirement",
            )
        ]
        if not selected:
            return False
        optional.extend(selected)
    for dependency in optional:
        if dependency.url is not None:
            return False
        # An extra such as `recommended` can require Studio's own extras.
        if (
            dependency.extras
            and canonicalize_name(dependency.name) == _STUDIO_DISTRIBUTION
        ):
            nested = ",".join(sorted(dependency.extras))
            if nested in seen or not requirement_installed(
                str(dependency), seen | {nested}
            ):
                return False
            continue
        try:
            dependency_version = Version(version(dependency.name))
        except PackageNotFoundError:
            return False
        if dependency.specifier and not dependency.specifier.contains(
            dependency_version,
            prereleases=True,
        ):
            return False
    return True


def _command(arguments: list[str]) -> str:
    return (
        subprocess.list2cmdline(arguments) if os.name == "nt" else shlex.join(arguments)
    )


def _editable(name: str) -> Path | None:
    """The source folder of an editable install of `name`, or None."""
    try:
        recorded = distribution(name).read_text("direct_url.json")
        direct = json.loads(recorded) if recorded else {}
    except (PackageNotFoundError, ValueError):
        return None
    if not isinstance(direct, dict) or not direct.get("dir_info", {}).get("editable"):
        return None
    url = urlparse(str(direct.get("url", "")))
    return Path(unquote(url.path)) if url.scheme == "file" else None


def install_action(value: str) -> str:
    """The step that gives the running Studio the requirement `value`.

    The command names the version of the package installed here, so Studio
    starts again at the same version. Started through uv as
    `marimo-studio ...`, Studio restarts with `uvx --from` and the same
    arguments. Otherwise the package installs into this Python environment,
    with uv when uv started Studio and with pip otherwise.
    """
    requirement = Requirement(value)
    name = requirement.name
    extras = f"[{','.join(sorted(requirement.extras))}]" if requirement.extras else ""
    source = _editable(name)
    try:
        pinned = f"{name}{extras}=={version(name)}"
    except PackageNotFoundError:
        pinned = value
    uv = "UV" in os.environ
    program = Path(sys.argv[0]).stem if sys.argv else ""
    if uv and source is None and program == "marimo-studio":
        command = _command(["uvx", "--from", pinned, "marimo-studio", *sys.argv[1:]])
        return f"Restart Studio with {name}{extras}: `{command}`"
    target = ["-e", f"{source}{extras}"] if source is not None else [pinned]
    installer = (
        ["uv", "pip", "install", "--python", sys.executable]
        if uv
        else [sys.executable, "-m", "pip", "install"]
    )
    return (
        f"Install {name}{extras} in the Python environment that runs Studio, "
        f"then restart Studio: `{_command([*installer, *target])}`"
    )
