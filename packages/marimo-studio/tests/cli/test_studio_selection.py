"""Which Studio runs a command: the declared one, announced, or the invoked one."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import stat
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path
from typing import Any

import psutil
import pytest
from click.testing import CliRunner

import marimo_studio._cli.environment as environment_module
import marimo_studio._workspace.metadata as metadata_module
from marimo_studio._cli.environment import SANDBOX_ENV
from marimo_studio._cli.main import cli
from marimo_studio._workspace.installation import InvokingDistribution
from marimo_studio.errors import ReplacedConfigurationError

from ..helpers import notebook_source, script_metadata
from .commands_test_support import _run_cli

pytestmark = pytest.mark.skipif(
    os.name != "posix", reason="the uv stand-in is a POSIX script"
)

INVOKED = version("marimo-studio")
DECLARED_WHEEL = "https://example.invalid/marimo_studio-0.1.0-py3-none-any.whl"


def _declared_studio_uv(directory: Path) -> Path:
    """Create a uv stand-in whose environment holds a declared Studio 0.1.0.

    It records each call, answers the version check, and runs the declared
    Studio, which predates `host` and rejects the notebook the way an older
    release does. `FAKE_STUDIO_EXIT=0` makes that Studio succeed silently.
    """
    executable = directory / "uv"
    executable.write_text(
        f"""#!{sys.executable}
import json, os, sys

arguments = sys.argv[1:]
with open(os.environ["FAKE_UV_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(arguments) + "\\n")
command = arguments[arguments.index("--") + 1 :]
if command[0] == "python":
    if os.environ.get("FAKE_UV_RESOLVE") == "fail":
        print("No solution found when resolving dependencies", file=sys.stderr)
        sys.exit(1)
    recorded = json.dumps({{"url": "{DECLARED_WHEEL}", "archive_info": {{}}}})
    print(json.dumps(["0.1.0", recorded]))
    sys.exit(0)
if os.environ.get("FAKE_STUDIO_EXIT") == "0":
    sys.exit(0)
message = "Unsupported [tool.marimo-studio] field 'host'"
channel = os.environ.get("MARIMO_STUDIO_DIAGNOSTIC_CHANNEL")
if "--json" in command and channel:
    with open(channel, "a", encoding="utf-8") as output:
        output.write(json.dumps({{
            "schema": 1, "event": "diagnostic", "command": command[1],
            "severity": "error", "code": "configuration-error",
            "message": message, "exit_code": 3,
        }}) + "\\n")
else:
    print(f"Error: {{message}}", file=sys.stderr)
sys.exit(3)
""",
        encoding="utf-8",
    )
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    return executable


def _uv_environment(tmp_path: Path, **values: str) -> dict[str, str]:
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir(exist_ok=True)
    _declared_studio_uv(bin_directory)
    return {
        "PATH": f"{bin_directory}{os.pathsep}{os.environ['PATH']}",
        "FAKE_UV_LOG": str(tmp_path / "uv.log"),
        **values,
    }


def _uv_calls(tmp_path: Path) -> list[list[str]]:
    log = tmp_path / "uv.log"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def _write_notebook(tmp_path: Path, metadata: str) -> Path:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(metadata) + notebook_source(tmp_path / "executed"),
        encoding="utf-8",
    )
    return notebook


@pytest.mark.parametrize(
    ("metadata", "entry", "requirement"),
    (
        (
            'dependencies = ["marimo-studio==0.1.0"]',
            '"marimo-studio==0.1.0" in dependencies',
            "marimo-studio==0.1.0",
        ),
        (
            'dependencies = ["marimo-studio<0.2"]',
            '"marimo-studio<0.2" in dependencies',
            "marimo-studio<0.2",
        ),
        (
            f'dependencies = ["marimo-studio @ {DECLARED_WHEEL}"]',
            f'"marimo-studio @ {DECLARED_WHEEL}" in dependencies',
            f"marimo-studio @ {DECLARED_WHEEL}",
        ),
        (
            f"""\
dependencies = ["marimo-studio"]

[tool.uv.sources]
marimo-studio = {{ url = "{DECLARED_WHEEL}" }}""",
            f'marimo-studio = {{url = "{DECLARED_WHEEL}"}} in [tool.uv.sources]',
            f"marimo-studio @ {DECLARED_WHEEL}",
        ),
    ),
)
def test_a_declared_studio_is_announced_and_named_in_its_error(
    tmp_path: Path,
    browser_assets: Path,
    metadata: str,
    entry: str,
    requirement: str,
) -> None:
    notebook = _write_notebook(tmp_path, metadata)

    result = _run_cli(
        browser_assets,
        "status",
        "--target",
        str(notebook),
        bootstrapped=False,
        environment=_uv_environment(tmp_path),
    )

    assert result.returncode == 3
    assert result.stdout == ""
    lines = result.stderr.splitlines()
    assert lines[0].startswith(
        f"marimo-studio 0.1.0 runs this command instead of the invoked {INVOKED}"
    )
    assert lines[0].endswith(f"analysis.py declares it with {entry}.")
    assert "--studio invoked" in lines[1]
    assert lines[2] == "Error: Unsupported [tool.marimo-studio] field 'host'"
    assert (
        lines[3].startswith("marimo-studio 0.1.0, which ")
        and "analysis.py declares, reported the error above." in lines[3]
    )
    child = _uv_calls(tmp_path)[-1]
    assert child[child.index("--") + 1 :][:2] == ["marimo-studio", "status"]
    assert requirement in child


def test_json_names_the_declared_studio_beside_its_error(
    tmp_path: Path, browser_assets: Path
) -> None:
    notebook = _write_notebook(tmp_path, 'dependencies = ["marimo-studio==0.1.0"]')

    result = _run_cli(
        browser_assets,
        "status",
        "--target",
        str(notebook),
        "--json",
        bootstrapped=False,
        environment=_uv_environment(tmp_path),
    )

    assert result.returncode == 3
    assert result.stdout == ""
    announcement, error = (json.loads(line) for line in result.stderr.splitlines())
    assert announcement["code"] == "studio-environment"
    assert announcement["severity"] == "info"
    assert announcement["details"]["invoked"]["version"] == INVOKED
    assert announcement["details"]["runs"] == {
        "version": "0.1.0",
        "source": DECLARED_WHEEL,
    }
    assert announcement["details"]["declared_by"]["entry"] == (
        '"marimo-studio==0.1.0" in dependencies'
    )
    assert "--studio invoked" in announcement["details"]["hint"]
    assert error["code"] == "configuration-error"
    assert error["details"]["studio"]["version"] == "0.1.0"
    assert error["details"]["studio"]["declared_by"].endswith("analysis.py")


def test_studio_invoked_runs_in_place_without_uv(
    tmp_path: Path, browser_assets: Path
) -> None:
    notebook = _write_notebook(tmp_path, 'dependencies = ["marimo-studio==0.1.0"]')

    result = _run_cli(
        browser_assets,
        "status",
        "--target",
        str(notebook),
        "--json",
        "--studio",
        "invoked",
        bootstrapped=False,
        environment=_uv_environment(tmp_path),
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["notebook"] == str(notebook.resolve())
    assert _uv_calls(tmp_path) == []


def test_studio_declared_is_not_passed_to_the_declared_studio(
    tmp_path: Path, browser_assets: Path
) -> None:
    notebook = _write_notebook(tmp_path, 'dependencies = ["marimo-studio==0.1.0"]')

    result = _run_cli(
        browser_assets,
        "status",
        "--studio=declared",
        "--target",
        str(notebook),
        bootstrapped=False,
        environment=_uv_environment(tmp_path, FAKE_STUDIO_EXIT="0"),
    )

    assert result.returncode == 0, result.stderr
    child = _uv_calls(tmp_path)[-1]
    assert child[child.index("--") + 1 :] == [
        "marimo-studio",
        "status",
        "--target",
        str(notebook),
    ]


def test_a_declared_studio_uv_cannot_prepare_is_named(
    tmp_path: Path, browser_assets: Path
) -> None:
    notebook = _write_notebook(tmp_path, 'dependencies = ["marimo-studio==0.1.0"]')

    result = _run_cli(
        browser_assets,
        "status",
        "--target",
        str(notebook),
        bootstrapped=False,
        environment=_uv_environment(tmp_path, FAKE_UV_RESOLVE="fail"),
    )

    assert result.returncode == 7
    assert "uv could not prepare marimo-studio as" in result.stderr
    assert '"marimo-studio==0.1.0" in dependencies' in result.stderr
    assert "No solution found" in result.stderr
    assert "Hint: Pass --studio invoked" in result.stderr
    assert len(_uv_calls(tmp_path)) == 1


def test_the_invoked_studio_reentering_says_so_in_one_line(
    tmp_path: Path, browser_assets: Path
) -> None:
    notebook = _write_notebook(tmp_path, 'dependencies = ["marimo"]')

    result = _run_cli(
        browser_assets,
        "doctor",
        "--dependencies",
        "--target",
        str(notebook),
        bootstrapped=False,
        environment=_uv_environment(tmp_path, FAKE_STUDIO_EXIT="0"),
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr.splitlines() == [
        f"marimo-studio {INVOKED} runs this command in the environment uv "
        "prepares for analysis.py."
    ]
    assert len(_uv_calls(tmp_path)) == 1


def _installed_from(monkeypatch: pytest.MonkeyPatch, url: str) -> InvokingDistribution:
    installed = InvokingDistribution("marimo-studio", INVOKED, url=url)

    def distribution(name: str) -> InvokingDistribution | None:
        return installed if name == "marimo-studio" else None

    monkeypatch.setattr(environment_module, "invoking_distribution", distribution)
    monkeypatch.setattr(environment_module, "invoking_studio", lambda: installed)
    return installed


def _forbid_subprocesses(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **_kwargs: Any) -> None:
        pytest.fail(f"started a process: {args[0]}")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)


@pytest.mark.parametrize("layout", ("script", "project"))
def test_an_install_from_the_declared_url_runs_in_place(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    layout: str,
) -> None:
    wheel = f"https://example.invalid/marimo_studio-{INVOKED}-py3-none-any.whl"
    if layout == "script":
        notebook = _write_notebook(
            tmp_path, f'dependencies = ["marimo-studio @ {wheel}"]'
        )
    else:
        notebook = tmp_path / "analysis.py"
        notebook.write_text(
            script_metadata('dependencies = ["marimo-studio"]')
            + notebook_source(tmp_path / "executed"),
            encoding="utf-8",
        )
        (tmp_path / "pyproject.toml").write_text(
            f"""\
[project]
name = "blog"
version = "0.1.0"
dependencies = ["marimo-studio"]

[tool.uv.sources]
marimo-studio = {{ url = "{wheel}" }}
""",
            encoding="utf-8",
        )
        (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    _installed_from(monkeypatch, wheel)
    _forbid_subprocesses(monkeypatch)

    result = CliRunner().invoke(cli, ["status", "--target", str(notebook), "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["notebook"] == str(notebook.resolve())


def _doctor_studio(arguments: list[str]) -> dict[str, Any]:
    result = CliRunner().invoke(cli, ["doctor", *arguments, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["studio"]


def test_doctor_reports_which_studio_runs_for_the_target(tmp_path: Path) -> None:
    notebook = _write_notebook(tmp_path, 'dependencies = ["marimo-studio==0.1.0"]')

    declared = _doctor_studio(["--target", str(notebook)])
    invoked = _doctor_studio(["--target", str(notebook), "--studio", "invoked"])

    assert declared["invoked"]["version"] == INVOKED
    assert declared["declared"] == {
        "path": str(notebook.resolve()),
        "entry": '"marimo-studio==0.1.0" in dependencies',
    }
    assert declared["runs"] == "declared"
    assert declared["reason"] == "declared"
    assert invoked["runs"] == "invoked"
    assert invoked["reason"] == "invoked"
    assert invoked["declared"] == declared["declared"]


def test_doctor_reports_an_undeclared_target_runs_the_invoked_studio(
    tmp_path: Path,
) -> None:
    notebook = _write_notebook(tmp_path, 'dependencies = ["marimo"]')

    studio = _doctor_studio(["--target", str(notebook)])

    assert studio["declared"] is None
    assert studio["runs"] == "invoked"
    assert studio["reenters"] is False


def test_view_create_declares_a_url_installed_studio_by_its_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(notebook_source(tmp_path / "executed"), encoding="utf-8")
    wheel = f"https://example.invalid/marimo_studio-{INVOKED}-py3-none-any.whl"
    installed = InvokingDistribution("marimo-studio", INVOKED, url=wheel)
    monkeypatch.setattr(metadata_module, "invoking_studio", lambda: installed)

    result = CliRunner().invoke(
        cli,
        ["view", "create", "dashboard", "--target", str(notebook), "--json"],
    )

    assert result.exit_code == 0, result.output
    changes = {
        change["key"]: change["after"]
        for change in json.loads(result.output)["header_changes"]
    }
    assert f"marimo-studio @ {wheel}" in changes["dependencies"]


def test_a_declared_studio_reads_settings_this_release_replaced(
    tmp_path: Path, browser_assets: Path
) -> None:
    notebook = _write_notebook(
        tmp_path,
        """\
dependencies = ["marimo-studio==0.1.0"]

[tool.marimo-studio]
default = "dashboard"
runtime = "wasm\"""",
    )

    result = _run_cli(
        browser_assets,
        "status",
        "--target",
        str(notebook),
        bootstrapped=False,
        environment=_uv_environment(tmp_path, FAKE_STUDIO_EXIT="0"),
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr.startswith("marimo-studio 0.1.0 runs this command")
    assert "replaced" not in result.stderr


@pytest.mark.parametrize(
    ("configured_in", "target"),
    [
        ("notebook", "directory"),
        ("notebook", "implicit"),
        ("project", "directory"),
        ("project", "implicit"),
        ("project", "pyproject.toml"),
    ],
)
def test_a_declared_studio_reads_the_settings_of_a_target_without_a_notebook_path(
    tmp_path: Path, browser_assets: Path, configured_in: str, target: str
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    settings = 'default = "dashboard"\nruntime = "server"\n'
    declaration = 'dependencies = ["marimo-studio==0.1.0"]\n'
    if configured_in == "notebook":
        _write_notebook(project, f"{declaration}\n[tool.marimo-studio]\n{settings}")
    else:
        (project / "analysis.py").write_text("import marimo\n", encoding="utf-8")
        (project / "pyproject.toml").write_text(
            f'[project]\nname = "analysis"\nversion = "0.1"\n{declaration}\n'
            f'[tool.marimo-studio]\nnotebook = "analysis.py"\n{settings}',
            encoding="utf-8",
        )
    selection = {
        "directory": ["--target", str(project)],
        "pyproject.toml": ["--target", str(project / "pyproject.toml")],
        "implicit": [],
    }[target]

    result = _run_cli(
        browser_assets,
        "status",
        *selection,
        bootstrapped=False,
        environment=_uv_environment(tmp_path, FAKE_STUDIO_EXIT="0"),
        cwd=project,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr.startswith("marimo-studio 0.1.0 runs this command")
    child = _uv_calls(tmp_path)[-1]
    assert child[child.index("--") + 1 :] == ["marimo-studio", "status", *selection]


def test_a_declared_studio_admits_the_write_it_runs(
    tmp_path: Path, browser_assets: Path
) -> None:
    notebook = _write_notebook(
        tmp_path,
        """\
dependencies = ["marimo-studio==0.1.0"]

[tool.marimo-studio]
default = "dashboard"
runtime = "server\"""",
    )

    result = _run_cli(
        browser_assets,
        *("view", "write", "dashboard", "index.html", "--target", str(notebook)),
        *("--expected-revision", "revision", "--from", "-"),
        *("--catalog-generation", "0" * 64, "--view-generation", "1" * 64),
        bootstrapped=False,
        environment=_uv_environment(tmp_path, FAKE_STUDIO_EXIT="0"),
    )

    assert result.returncode == 0, result.stderr
    child = _uv_calls(tmp_path)[-1]
    assert child[child.index("--") + 1 :][:3] == ["marimo-studio", "view", "write"]


@pytest.mark.parametrize("target", ["directory", "pyproject.toml"])
def test_the_invoked_studio_names_the_replaced_setting_of_a_project_target(
    tmp_path: Path, target: str
) -> None:
    (tmp_path / "analysis.py").write_text("import marimo\n", encoding="utf-8")
    manifest = tmp_path / "pyproject.toml"
    manifest.write_text(
        '[tool.marimo-studio]\nnotebook = "analysis.py"\nruntime = "server"\n',
        encoding="utf-8",
    )
    selected = tmp_path if target == "directory" else manifest

    result = CliRunner().invoke(cli, ["status", "--target", str(selected)])

    assert isinstance(result.exception, ReplacedConfigurationError)
    assert "runtime" in str(result.exception)


# Stands in for a uv that is still preparing an environment. It takes a
# moment to stop after a signal, as uv does when it removes a partial install.
_PREPARING_UV = """\
import os, pathlib, signal, sys, time

folder = pathlib.Path(os.environ["PREPARING"])


def stop(number, _frame):
    time.sleep(0.2)
    (folder / "stopped").write_text(str(number))
    sys.exit(128 + number)


signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
(folder / "started").write_text(str(os.getpid()))
while True:
    signal.pause()
"""


# A shell's background job, such as a parallel test run, starts with SIGINT
# ignored, so the command takes the handler a terminal gives it.
_STATUS = """\
import signal, sys

signal.signal(signal.SIGINT, signal.default_int_handler)
from marimo_studio._cli.main import main

sys.argv = ["marimo-studio", "status", "--target", sys.argv[1]]
main()
"""


@pytest.mark.native_process
@pytest.mark.parametrize(
    ("stop", "status"),
    [(signal.SIGINT, 130), (signal.SIGTERM, -signal.SIGTERM)],
    ids=["int", "term"],
)
@pytest.mark.parametrize(
    "dependencies",
    ['"marimo-studio==0.1.0"', '"marimo-studio==0.1.0", "marimo-export==0.0.1"'],
    ids=["declared-studio", "project-export"],
)
def test_a_signal_during_preparation_stops_uv_before_the_command_ends(
    tmp_path: Path, dependencies: str, stop: signal.Signals, status: int
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text("import marimo\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "analysis"\nversion = "0.1"\n'
        f"dependencies = [{dependencies}]\n",
        encoding="utf-8",
    )
    uv = tmp_path / "bin" / "uv"
    uv.parent.mkdir()
    uv.write_text(f"#!{sys.executable}\n{_PREPARING_UV}", encoding="utf-8")
    uv.chmod(0o755)
    environment = {
        name: value for name, value in os.environ.items() if name != SANDBOX_ENV
    }
    environment["PATH"] = f"{uv.parent}{os.pathsep}{environment['PATH']}"
    environment["PREPARING"] = str(tmp_path)
    started = tmp_path / "started"
    command = subprocess.Popen(
        [sys.executable, "-c", _STATUS, str(notebook)],
        env=environment,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 60
        while not started.exists() or not started.read_text():
            assert command.poll() is None, "the command exited before uv started"
            assert time.monotonic() < deadline, "uv did not start"
            time.sleep(0.01)
        preparing = psutil.Process(int(started.read_text()))

        command.send_signal(stop)
        _, errors = command.communicate(timeout=60)
        outlived = preparing.is_running()
    finally:
        if command.poll() is None:
            command.kill()
            command.wait()
        if started.exists() and started.read_text():
            with contextlib.suppress(psutil.NoSuchProcess):
                psutil.Process(int(started.read_text())).kill()

    assert not outlived
    assert (tmp_path / "stopped").read_text() == str(int(stop))
    assert command.returncode == status
    assert "could not" not in errors.lower()


def test_the_announcement_names_the_command_that_declares_the_invoked_studio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = _write_notebook(tmp_path, 'dependencies = ["marimo-studio==0.1.0"]')
    wheel = f"https://example.invalid/marimo_studio-{INVOKED}-py3-none-any.whl"
    _installed_from(monkeypatch, wheel)
    for name, value in _uv_environment(tmp_path, FAKE_STUDIO_EXIT="0").items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(cli, ["status", "--target", "analysis.py"])

    assert result.exit_code == 0, result.output
    assert (
        "To declare the invoked Studio, run `uv remove --script analysis.py "
        "marimo-studio && uv add --script analysis.py "
        f"'marimo-studio @ {wheel}'`."
    ) in result.stderr
    assert notebook.read_text(encoding="utf-8").count("marimo-studio==0.1.0") == 1
