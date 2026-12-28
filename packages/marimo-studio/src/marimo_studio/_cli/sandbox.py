"""Ask whether to run a notebook in a sandbox, when and as marimo does."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from functools import partial
from pathlib import Path

import anyio
import click

from marimo_studio._cli.diagnostics import diagnostics
from marimo_studio._cli.environment import SANDBOX_ENV
from marimo_studio._cli.print import bold, green
from marimo_studio._composition import starts_notebook
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._upstream.port import Launch
from marimo_studio._workspace.metadata import lists_dependencies


def with_sandbox(
    launch: Launch,
    sandbox: bool | None,
    target: Path,
    attach: Mapping[str | None, NotebookRef],
    *,
    private: bool = False,
) -> Launch:
    """`launch` with `--sandbox` when `sandbox` or the person asks for it.

    marimo asks about a notebook whose script header lists packages, unless
    `--sandbox` or `--no-sandbox` answers, it runs in a sandbox already, or no
    person is there. It never asks about a folder. Studio also leaves the
    question out for a program that reads `--json`, and when it starts no
    marimo for the notebook, as `starts_notebook` tells.
    """
    if sandbox is None:
        sandbox = (
            target.suffix == ".py"
            and diagnostics().format == "text"
            and not _in_sandbox()
            and lists_dependencies(target)
            and (interactive() or not _has_uv())
            and anyio.run(
                partial(starts_notebook, target, launch, attach, private=private)
            )
            and _confirmed()
        )
    return launch.in_sandbox() if sandbox else launch


def _in_sandbox() -> bool:
    return (
        os.environ.get("MARIMO_MANAGE_SCRIPT_METADATA", "").lower() in {"true", "1"}
        or bool(os.environ.get("MARIMO_SANDBOX_MODE"))
        or bool(os.environ.get("MARIMO_SANDBOX_BACKEND"))
        or os.environ.get(SANDBOX_ENV) == "1"
    )


def _has_uv() -> bool:
    return os.environ.get("UV", "uv") != "uv" or shutil.which("uv") is not None


def _confirmed() -> bool:
    if not _has_uv():
        click.echo(
            bold(
                "This notebook has inlined package dependencies. \n"
                "Consider installing uv so that marimo can create a temporary venv "
                "with the notebook's packages: https://github.com/astral-sh/uv"
            ),
            err=True,
        )
        return False
    return click.confirm(
        "This notebook has inlined package dependencies.\n"
        + green("Run in a sandboxed venv containing this notebook's dependencies?"),
        default=True,
        err=True,
    )


def interactive() -> bool:
    """Whether a person can answer a question. Embedded interpreters may run
    without stdin, and a closed stdin raises."""
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False
