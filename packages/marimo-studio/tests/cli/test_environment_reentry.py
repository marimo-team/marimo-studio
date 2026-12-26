from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from importlib.metadata import version
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TextIO, cast

import psutil
import pytest
from click.testing import CliRunner

import marimo_studio._cli.diagnostics as diagnostics_module
import marimo_studio._cli.environment as environment_module
from marimo_studio._cli.environment import (
    SANDBOX_ENV,
    environment_command,
    run_in_notebook_environment,
)
from marimo_studio._cli.main import cli
from marimo_studio._cli.targets import NotebookTarget
from marimo_studio._providers.builtin import _deno
from marimo_studio._providers.builtin.deno_react import (
    provider as react_provider,
)
from marimo_studio._providers.builtin.deno_svelte import (
    provider as svelte_provider,
)
from marimo_studio._providers.host.identity import (
    BUILTIN_PROVIDER_REQUIREMENTS,
)
from marimo_studio._providers.host.registry import ProviderRegistry
from marimo_studio._views.create import prepare_view
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.installation import InvokingDistribution
from marimo_studio.view_providers import ProviderAvailability

from ..provider_test_support import (
    ProviderStub,
    candidate,
    install_registry,
)


def test_project_reentry_separates_result_diagnostics_and_process_output(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (notebook_path.parent / "pyproject.toml").write_text(
        f"""\
[project]
name = "analysis"
version = "0.0.1"
dependencies = ["marimo-studio==1.2.3"]

[tool.marimo-studio]
notebook = "{notebook_path.name}"
default = "dashboard"
""",
        encoding="utf-8",
    )
    prepare_view(notebook_path)
    studio = load_studio(notebook_path)
    (studio.root / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    captured: dict[str, Any] = {}
    lines: list[str] = []
    process_lines: list[str] = []

    class Process:
        """A uv run that writes each channel and exits with 17."""

        def __init__(self, command: list[str], **kwargs: object) -> None:
            run(command, **kwargs)

        def __enter__(self) -> Process:
            return self

        def __exit__(self, *_exception: object) -> None:
            return None

        def wait(self) -> int:
            return 17

    def run(command: list[str], **kwargs: object) -> None:
        captured["command"] = command
        child_environment = cast(dict[str, str], kwargs["env"])
        result_channel = Path(child_environment[environment_module._RESULT_CHANNEL_ENV])
        diagnostic_channel = Path(
            child_environment[environment_module._DIAGNOSTIC_CHANNEL_ENV]
        )
        result_channel.write_text('{"schema":1,"ok":false}\n', encoding="utf-8")
        diagnostic_channel.write_text("trusted diagnostic\n", encoding="utf-8")
        stdout = cast(TextIO, kwargs["stdout"])
        stdout.write("uv stdout\n")
        stdout.flush()
        stderr = cast(TextIO, kwargs["stderr"])
        stderr.write("uv stderr\n")
        stderr.flush()

    monkeypatch.setattr(environment_module.shutil, "which", lambda _: "/usr/bin/uv")
    monkeypatch.setattr(subprocess, "Popen", Process)

    result = run_in_notebook_environment(
        NotebookTarget(studio.root, studio.path),
        ["validate", str(studio.path), "--json"],
        capture_result=True,
        diagnostic_stream=lambda output: lines.append(output.read()),
        process_stream=lambda output: process_lines.append(output.read()),
    )

    assert result.returncode == 17
    assert result.result == '{"schema":1,"ok":false}\n'
    command = captured["command"]
    assert command[:2] == ["/usr/bin/uv", "run"]
    assert command[command.index("--project") + 1] == str(studio.root)
    assert "--frozen" in command
    assert command[command.index("--") + 1] == "marimo-studio"
    assert command[-3:] == ["validate", str(studio.notebook), "--json"]
    assert ["--with", "marimo-studio==1.2.3"] in [
        list(pair) for pair in pairwise(command)
    ]
    assert "--isolated" not in command
    assert "--with-editable" not in command
    assert lines == ["trusted diagnostic\n"]
    assert process_lines == ["uv stdout\n", "uv stderr\n"]


def test_project_config_reentry_carries_every_provider_distribution(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        _deno,
        "deno_availability",
        lambda: ProviderAvailability(True),
    )
    (notebook_path.parent / "pyproject.toml").write_text(
        f"""\
[project]
name = "analysis"
version = "0.0.1"
    dependencies = [
      "marimo-studio=={version("marimo-studio")}",
      "example-suite==1.0.0",
    ]

[tool.marimo-studio]
notebook = "{notebook_path.name}"
default = "dashboard"
""",
        encoding="utf-8",
    )
    report = ProviderStub("unused/report", "default")
    web = ProviderStub("unused/web", "default")
    install_registry(
        monkeypatch,
        ProviderRegistry(
            (
                candidate("react", react_provider, distribution="marimo-studio"),
                candidate("svelte", svelte_provider, distribution="marimo-studio"),
                candidate("report", report, distribution="example-suite"),
                candidate("web", web, distribution="example-suite"),
            ),
            BUILTIN_PROVIDER_REQUIREMENTS,
        ),
    )
    prepare_view(
        notebook_path,
        "dashboard",
        starter="marimo-studio/react:default",
    )
    prepare_view(
        notebook_path,
        "detail",
        starter="marimo-studio/svelte:default",
    )
    prepare_view(
        notebook_path,
        "slides",
        starter="marimo-studio/react:reveal",
    )
    prepare_view(
        notebook_path,
        "report",
        starter="example-suite/report:default",
    )
    prepare_view(
        notebook_path,
        "web",
        starter="example-suite/web:default",
    )
    install_registry(monkeypatch, ProviderRegistry(()))
    monkeypatch.setattr(environment_module.shutil, "which", lambda _: "/usr/bin/uv")

    command = environment_command(
        NotebookTarget(notebook_path.parent, notebook_path), ["python", "-V"]
    )

    pairs = [list(pair) for pair in pairwise(command)]
    assert ["--with", f"marimo-studio[deno]=={version('marimo-studio')}"] in pairs
    assert ["--with", "example-suite==1.0.0"] in pairs
    assert "--isolated" not in command
    source_root = environment_module.package_source_root()
    assert source_root is not None
    assert command[command.index("--with-editable") + 1] == str(source_root)
    assert command[command.index("--") + 1 :] == ["python", "-V"]


def test_installed_wheel_reentry_installs_the_invoking_wheel(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path)
    wheel = tmp_path / f"marimo_studio-{version('marimo-studio')}-py3-none-any.whl"
    wheel.write_bytes(b"")
    export = tmp_path / "marimo_export-0.2.2-py3-none-any.whl"
    monkeypatch.setattr(environment_module, "package_source_root", lambda: None)
    monkeypatch.setattr(
        environment_module,
        "invoking_studio",
        lambda: InvokingDistribution(
            "marimo-studio", version("marimo-studio"), url=wheel.as_uri()
        ),
    )
    monkeypatch.setattr(environment_module.shutil, "which", lambda _: "/usr/bin/uv")
    monkeypatch.setattr(
        environment_module,
        "invoking_distribution",
        lambda name: InvokingDistribution(name, "0.2.2", url=export.as_uri()),
    )

    command = environment_command(
        NotebookTarget(notebook_path.parent, notebook_path), ["python", "-V"]
    )

    assert ["--with", f"marimo-studio @ {wheel.as_uri()}"] in [
        list(pair) for pair in pairwise(command)
    ]
    assert ("--with", f"marimo-export @ {export.as_uri()}") in pairwise(command)
    assert "--with-editable" not in command
    assert command[command.index("--") + 1 :] == ["python", "-V"]


# Stands in for the CLI that uv runs in the notebook's environment. It
# records the signal that reaches it, as the CLI's own cleanup would run.
REENTERED_CLI = """\
import os, pathlib, signal, sys

folder = pathlib.Path(sys.argv[1])


def stop(number, _frame):
    (folder / "stopped").write_text(str(number))
    sys.exit(128 + number)


signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
(folder / "started").write_text(str(os.getpid()))
while True:
    signal.pause()
"""

# The parent CLI waits on the notebook's environment as `run_in_environment`
# does, then reports the child's status.
PARENT = """\
import os, sys
from marimo_studio._cli.environment import _run_command

result = _run_command(sys.argv[1:], dict(os.environ), True, None, None)
print(result.returncode)
"""


@pytest.mark.native_process
@pytest.mark.skipif(os.name != "posix", reason="signals are forwarded on POSIX")
@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is unavailable")
@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM], ids=["int", "term"])
def test_a_signal_to_the_parent_cli_stops_the_cli_in_the_notebook_environment(
    tmp_path: Path, stop: signal.Signals
) -> None:
    cli = tmp_path / "cli.py"
    cli.write_text(REENTERED_CLI, encoding="utf-8")
    uv = cast(str, shutil.which("uv"))
    command = [uv, "run", "--no-project", "--python", sys.executable]
    command += ["python", str(cli), str(tmp_path)]
    parent = subprocess.Popen(
        [sys.executable, "-c", PARENT, *command],
        stdout=subprocess.PIPE,
        text=True,
    )
    started = tmp_path / "started"
    try:
        deadline = time.monotonic() + 60
        while not started.exists() or not started.read_text():
            assert parent.poll() is None, "the parent exited before the child started"
            assert time.monotonic() < deadline, "the child did not start"
            time.sleep(0.01)
        child = psutil.Process(int(started.read_text()))

        parent.send_signal(stop)
        output, _ = parent.communicate(timeout=60)
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait()
        if started.exists() and started.read_text():
            with contextlib.suppress(psutil.NoSuchProcess):
                psutil.Process(int(started.read_text())).kill()

    assert (tmp_path / "stopped").read_text() == str(int(stop))
    assert output.strip() == str(128 + stop)
    assert not child.is_running()


@pytest.mark.parametrize("machine", [False, True], ids=["text", "json"])
def test_a_notebook_that_asks_for_another_studio_says_which_one_answers(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch, machine: bool
) -> None:
    source = notebook_path.read_text(encoding="utf-8")
    # The other version reads settings this one refuses.
    notebook_path.write_text(
        '# /// script\n# dependencies = ["marimo-studio==0.3.0"]\n#\n'
        "# [tool.marimo-studio]\n# setting-of-0-3 = true\n# ///\n" + source,
        encoding="utf-8",
    )
    monkeypatch.delenv(SANDBOX_ENV, raising=False)
    ran: list[list[str]] = []

    def run(_target: object, args: list[str], **_options: object) -> object:
        ran.append(args)
        return SimpleNamespace(returncode=0, result="{}" if machine else "")

    monkeypatch.setattr(diagnostics_module, "run_in_notebook_environment", run)
    arguments = [
        "validate",
        "--target",
        str(notebook_path),
        *(["--json"] if machine else []),
    ]
    monkeypatch.setattr(sys, "argv", ["marimo-studio", *arguments])

    result = CliRunner().invoke(cli, arguments)

    assert result.exit_code == 0, result.output
    assert ran == [arguments]
    message = (
        "analysis.py asks for marimo-studio==0.3.0, so that version runs this command."
    )
    if machine:
        event = json.loads(result.stderr.splitlines()[0])
        assert (event["code"], event["message"]) == ("studio-version", message)
    else:
        assert message in result.stderr
