"""Studio asks about a sandbox when marimo would."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from click import unstyle
from click.testing import CliRunner, Result

from marimo_studio._cli import sandbox
from marimo_studio._cli.commands import check as check_command
from marimo_studio._cli.commands import export as export_command
from marimo_studio._cli.commands import open as open_command
from marimo_studio._cli.commands import serve as serve_command
from marimo_studio._cli.environment import SANDBOX_ENV
from marimo_studio._cli.main import cli
from marimo_studio._upstream.port import Launch

QUESTION = "Run in a sandboxed venv containing this notebook's dependencies?"
HEADER = '# /// script\n# dependencies = ["cvxpy"]\n# ///\n'


class _Launched(Exception):
    """Raised in place of starting marimo."""


@pytest.fixture
def run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., tuple[Result, Launch]]:
    """Run a command on a notebook whose header lists a package, with a person
    at the terminal who types `answer`, and return how it starts marimo."""
    notebook = tmp_path / "nb.py"
    notebook.write_text(f"{HEADER}import marimo\n\napp = marimo.App()\n")
    for name in (
        SANDBOX_ENV,
        "UV",
        "MARIMO_MANAGE_SCRIPT_METADATA",
        "MARIMO_SANDBOX_MODE",
        "MARIMO_SANDBOX_BACKEND",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sandbox, "interactive", lambda: True)
    monkeypatch.setattr(sandbox, "_has_uv", lambda: True)
    launches: list[Launch] = []

    def launched(*arguments: Any, **_options: Any) -> None:
        launches.extend(item for item in arguments if isinstance(item, Launch))
        raise _Launched

    monkeypatch.setattr(open_command, "compose_host", launched)
    monkeypatch.setattr(check_command, "create_notebook_runner", launched)
    monkeypatch.setattr(serve_command, "compose_readers", launched)
    monkeypatch.setattr(export_command, "export_views", launched)
    monkeypatch.setattr(export_command, "provider_bootstrap_required", lambda _: False)
    monkeypatch.setattr(check_command, "provider_bootstrap_required", lambda _: False)

    async def starts(*_: Any, **__: Any) -> bool:
        return True

    monkeypatch.setattr(sandbox, "starts_notebook", starts)

    def invoke(
        command: str, *options: str, answer: str = "", target: Path = notebook
    ) -> tuple[Result, Launch]:
        launches.clear()
        result = CliRunner().invoke(
            cli, [command, str(target), *options], input=f"{answer}\n"
        )
        assert isinstance(result.exception, _Launched), result.output
        return result, launches[0]

    return invoke


Run = Callable[..., tuple[Result, Launch]]
COMMANDS = [
    ("open",),
    ("serve",),
    ("export", "-o", "dist"),
    ("check", "--runtime"),
]


@pytest.mark.parametrize("command", COMMANDS, ids=lambda command: command[0])
@pytest.mark.parametrize(
    ("answer", "sandboxed"), [("", True), ("y", True), ("n", False)]
)
def test_a_command_that_starts_marimo_asks(
    run: Run, command: tuple[str, ...], answer: str, sandboxed: bool
) -> None:
    result, launch = run(*command, answer=answer)

    assert unstyle(result.stderr).startswith(
        f"This notebook has inlined package dependencies.\n{QUESTION} [Y/n]: "
    )
    assert launch.sandboxed is sandboxed


@pytest.mark.parametrize("command", COMMANDS, ids=lambda command: command[0])
@pytest.mark.parametrize("option", ["--sandbox", "--no-sandbox"])
def test_an_option_answers(run: Run, command: tuple[str, ...], option: str) -> None:
    result, launch = run(*command, option)

    assert QUESTION not in result.output
    assert launch.sandboxed is (option == "--sandbox")


def test_nothing_is_asked_of_a_program(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, launch = run("open", "--json")
    assert (QUESTION in result.output, launch.sandboxed) == (False, False)

    monkeypatch.setattr(sandbox, "interactive", lambda: False)
    result, launch = run("open")
    assert (QUESTION in result.output, launch.sandboxed) == (False, False)


@pytest.mark.parametrize(
    "name",
    [
        "MARIMO_MANAGE_SCRIPT_METADATA",
        "MARIMO_SANDBOX_MODE",
        "MARIMO_SANDBOX_BACKEND",
        SANDBOX_ENV,
    ],
)
def test_nothing_is_asked_in_a_sandbox(
    run: Run, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv(name, "1")

    result, launch = run("open")

    assert (QUESTION in result.output, launch.sandboxed) == (False, False)


def test_nothing_is_asked_about_a_notebook_that_lists_no_packages(
    run: Run, tmp_path: Path
) -> None:
    plain = tmp_path / "plain.py"
    plain.write_text("import marimo\n\napp = marimo.App()\n")

    result, launch = run("open", target=plain)

    assert (QUESTION in result.output, launch.sandboxed) == (False, False)


def test_nothing_is_asked_when_marimo_has_the_notebook_open(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def starts(*_: Any, **__: Any) -> bool:
        return False

    monkeypatch.setattr(sandbox, "starts_notebook", starts)

    result, launch = run("open")

    assert (QUESTION in result.output, launch.sandboxed) == (False, False)


def test_without_uv_studio_says_what_to_install(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "_has_uv", lambda: False)

    result, launch = run("open")

    assert "Consider installing uv" in result.stderr
    assert (QUESTION in result.output, launch.sandboxed) == (False, False)
