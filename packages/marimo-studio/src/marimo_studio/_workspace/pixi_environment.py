"""Install a notebook's pixi script environment with `pixi install --script`.

A notebook whose PEP 723 metadata has a ``[tool.pixi]`` table describes a
conda environment that pixi creates and caches per script. `pixi install
--script` creates or reuses it and reports its prefix on standard error::

    ✔ The script environment has been installed at '/cache/envs/analysis-1a2b'.
"""

from __future__ import annotations

import ntpath
import os
import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from marimo_studio.errors import DependencyError

_INSTALLED_AT = re.compile(r"installed at '(.+)'\.\s*$", re.MULTILINE)
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# Activation state of an enclosing environment. The script's own metadata
# decides the environment pixi installs.
_ACTIVATION_ENV = (
    "VIRTUAL_ENV",
    "UV_PROJECT_ENVIRONMENT",
    "CONDA_PREFIX",
    "CONDA_DEFAULT_ENV",
    "PIXI_PROJECT_MANIFEST",
    "PIXI_PROJECT_ROOT",
    "PIXI_ENVIRONMENT_NAME",
    "PIXI_IN_SHELL",
)


@dataclass(frozen=True)
class ScriptEnvironmentInstall:
    """The command that installs a notebook's pixi script environment.

    ``executable_directories`` reads the command's standard error and returns
    the environment's executable directories. It raises ``DependencyError``
    when the report names no environment.
    """

    command: tuple[str, ...]
    environment: Mapping[str, str]
    executable_directories: Callable[[str], tuple[str, ...]]


class PixiScriptEnvironments:
    """Describe the pixi command that installs a notebook's script environment."""

    def install(self, notebook: Path) -> ScriptEnvironmentInstall:
        """Return the install command, or raise ``DependencyError`` without pixi."""
        pixi = shutil.which("pixi")
        if pixi is None:
            raise DependencyError(
                f"{notebook.name} declares a pixi environment, and pixi is not "
                "installed. Install pixi from "
                "https://pixi.prefix.dev/latest/installation/"
            )
        environment = {
            name: value
            for name, value in os.environ.items()
            if name not in _ACTIVATION_ENV
        }
        return ScriptEnvironmentInstall(
            (pixi, "install", "--script", str(notebook.resolve())),
            environment,
            _executable_directories,
        )


def _executable_directories(report: str) -> tuple[str, ...]:
    match = _INSTALLED_AT.search(_ANSI.sub("", report))
    if match is None:
        raise DependencyError(
            "pixi installed the script environment without reporting its "
            f"location.\n{report.strip()}"
        )
    root = match.group(1)
    if os.name == "nt":
        return (
            root,
            ntpath.join(root, "Library", "mingw-w64", "bin"),
            ntpath.join(root, "Library", "usr", "bin"),
            ntpath.join(root, "Library", "bin"),
            ntpath.join(root, "Scripts"),
            ntpath.join(root, "bin"),
        )
    return (os.path.join(root, "bin"),)
