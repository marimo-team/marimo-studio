"""What a project written for Studio 0.4 meets in this release: each replaced
shape fails where it is read and names its replacement."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from marimo_studio._cli.main import cli, main
from marimo_studio._views.create import prepare_view
from marimo_studio._workspace.config import load_studio

from ..helpers import notebook_source, replace_app_shell, script_metadata

UPGRADE_PAGE = "https://marimo-team.github.io/marimo-studio/guide/upgrade"


def _run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *args: str
) -> tuple[int, list[dict[str, Any]]]:
    monkeypatch.setattr("sys.argv", ["marimo-studio", *args, "--json"])
    with pytest.raises(SystemExit) as exited:
        main()
    events = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    return int(exited.value.code or 0), events


def _notebook(tmp_path: Path, metadata: str) -> Path:
    notebook = tmp_path / "pid.py"
    notebook.write_text(
        script_metadata(metadata) + notebook_source(tmp_path / "executed"),
        encoding="utf-8",
    )
    return notebook


@pytest.mark.parametrize(
    ("settings", "fields", "edits"),
    (
        (
            """\
[tool.marimo-studio.cells]
gain_control = { ref = "cell:v1:aa:bb:0" }
summary = { ref = "cell:v1:cc:dd:0" }""",
            ["cells"],
            [
                "(gain_control, summary)",
                '<marimo-cell name="...">',
                "delete [tool.marimo-studio.cells]",
            ],
        ),
        (
            """\
runtime = "wasm"
runtimes = ["wasm", "zero-python"]""",
            ["runtime", "runtimes"],
            [
                'Replace runtime = "wasm" with host = "browser".',
                'Replace runtimes = ["wasm", "zero-python"] with '
                'hosts = ["browser", "snapshot"].',
            ],
        ),
        (
            """\
preserve_session = true
show_cell_logs = false""",
            ["preserve_session", "show_cell_logs"],
            ["Delete preserve_session.", "Delete show_cell_logs."],
        ),
    ),
)
def test_a_replaced_notebook_setting_names_its_edit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    settings: str,
    fields: list[str],
    edits: list[str],
) -> None:
    metadata = f'[tool.marimo-studio]\ndefault = "dashboard"\n{settings}'
    notebook = _notebook(tmp_path, metadata)

    status, events = _run(
        monkeypatch, capsys, "status", "--target", str(notebook), "--studio", "invoked"
    )

    assert status == 3
    [error] = events
    assert error["code"] == "replaced-configuration"
    assert error["details"]["fields"] == fields
    assert error["details"]["path"] == str(notebook.resolve())
    for edit in edits:
        assert edit in error["details"]["hint"]
    assert UPGRADE_PAGE in error["details"]["hint"]


def test_a_replaced_project_setting_names_its_edit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "pid.py").write_text(
        notebook_source(tmp_path / "executed"), encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text(
        """\
[project]
name = "blog"
version = "0.1.0"

[tool.marimo-studio]
notebook = "pid.py"
default = "dashboard"
runtime = "server"
""",
        encoding="utf-8",
    )

    status, events = _run(
        monkeypatch, capsys, "status", "--target", str(tmp_path), "--studio", "invoked"
    )

    assert status == 3
    assert events[0]["code"] == "replaced-configuration"
    assert (
        'Replace runtime = "server" with host = "server".'
        in (events[0]["details"]["hint"])
    )


def test_a_schema_1_view_manifest_names_schema_2_and_capabilities(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    notebook = tmp_path / "pid.py"
    notebook.write_text(notebook_source(tmp_path / "executed"), encoding="utf-8")
    prepare_view(notebook, "dashboard")
    manifest = load_studio(notebook).views["dashboard"].manifest
    manifest.write_text(
        'schema = 1\nprovider = "marimo-studio/vanilla"\n', encoding="utf-8"
    )

    status, events = _run(
        monkeypatch, capsys, "status", "--target", str(notebook), "--studio", "invoked"
    )

    assert status == 3
    [error] = events
    assert error["code"] == "replaced-configuration"
    assert error["details"]["fields"] == ["schema"]
    assert "Set schema = 2" in error["details"]["hint"]
    assert 'capabilities = ["run", "controls", "values"]' in error["details"]["hint"]


@pytest.mark.parametrize(
    ("arguments", "replacement"),
    (
        (
            ["view", "export", "dashboard", "--output", "out", "--runtime", "wasm"],
            'Set host = "browser" in [tool.marimo-studio]',
        ),
        (
            [
                "view",
                "export",
                "dashboard",
                "--output",
                "out",
                "--prepare-timeout",
                "5",
            ],
            "Pass --record-timeout instead.",
        ),
        (["view", "preflight", "dashboard"], "--level runtime"),
        (["view", "preview", "dashboard"], "marimo-studio open NOTEBOOK"),
        (["notebook", "bind", "summary", "--cell", "0"], "`def name(...)`"),
    ),
)
def test_a_replaced_flag_or_command_names_its_replacement(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    replacement: str,
) -> None:
    status, events = _run(monkeypatch, capsys, *arguments)

    assert status == 2
    [error] = events
    assert error["code"] == "usage-error"
    assert replacement in error["details"]["hint"]
    assert UPGRADE_PAGE in error["details"]["hint"]


def test_an_unknown_flag_carries_no_upgrade_hint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    status, events = _run(monkeypatch, capsys, "status", "--colour")

    assert status == 2
    assert "details" not in events[0]


def test_an_output_host_naming_a_cell_points_at_the_cell_host(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "pid.py"
    notebook.write_text(notebook_source(tmp_path / "executed"), encoding="utf-8")
    prepare_view(notebook, "dashboard")
    document = load_studio(notebook).views["dashboard"].root / "index.html"
    document.write_text(
        replace_app_shell(
            document.read_text(encoding="utf-8"),
            '<marimo-output value="result"></marimo-output>',
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["validate", "--target", str(notebook), "--json"])

    assert result.exit_code == 1, result.output
    issues = [
        check
        for check in json.loads(result.stdout)["issues"]
        if check.get("code") == "projection-output-variable-not-found"
    ]
    assert len(issues) == 1
    assert '<marimo-cell name="result">' in issues[0]["message"]
    assert '{{< marimo cell="result" >}}' in issues[0]["message"]
