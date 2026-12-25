from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from click import unstyle
from click.testing import CliRunner, Result

import marimo_studio._cli.commands.view_source as view_source_module
import marimo_studio._views.sources as sources_module
from marimo_studio._cli.main import cli
from marimo_studio._views.create import prepare_view
from marimo_studio._views.records import ViewDocument
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioDefinition, StudioWorkspace
from marimo_studio._workspace.view_owners import view_owner_path
from marimo_studio.errors import (
    ConfigurationError,
    SourceConflictError,
    SourceEncodingError,
    SourceNotFoundError,
    SourceTooLargeError,
    ViewGenerationConflictError,
    WorkspaceGenerationConflictError,
)
from marimo_studio.view_providers import SourceDocument, ViewProject

from ..helpers import replace_app_shell


def _owner_arguments(document: Mapping[str, object]) -> list[str]:
    return [
        "--catalog-generation",
        str(document["catalog_generation"]),
        "--view-generation",
        str(document["view_generation"]),
    ]


def _read_document(
    runner: CliRunner,
    notebook: Path,
    path: str,
) -> dict[str, Any]:
    result = runner.invoke(
        cli,
        [
            "view",
            "read",
            "dashboard",
            path,
            "--target",
            str(notebook),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def _write_document(
    runner: CliRunner,
    notebook: Path,
    path: str,
    document: Mapping[str, object],
    content: str,
    *,
    json_output: bool = False,
) -> Result:
    arguments = [
        "view",
        "write",
        "dashboard",
        path,
        "--target",
        str(notebook),
        "--expected-revision",
        str(document["revision"]),
        *_owner_arguments(document),
        "--from",
        "-",
    ]
    if json_output:
        arguments.append("--json")
    return runner.invoke(cli, arguments, input=content)


def test_view_inspect_human_output_renders_the_provider_project_catalog(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)

    result = CliRunner().invoke(
        cli,
        ["view", "inspect", "dashboard", "--target", str(notebook_path)],
    )
    machine = CliRunner().invoke(
        cli,
        [
            "view",
            "inspect",
            "dashboard",
            "--target",
            str(notebook_path),
            "--json",
        ],
    )

    output = unstyle(result.output)
    assert result.exit_code == 0, result.output
    assert machine.exit_code == 0, machine.output
    assert "build unbuilt" in output
    assert "documents" in output
    assert "diagnostics" in output
    assert "index.html" in output
    payload = json.loads(machine.stdout)
    assert payload["freshness"] == "unbuilt"
    assert payload["build"] is None


def test_view_inspect_human_output_includes_repair_and_retained_build(
    notebook_path: Path,
) -> None:
    setup = prepare_view(notebook_path)
    built = CliRunner().invoke(
        cli,
        ["view", "build", "dashboard", "--target", str(notebook_path), "--json"],
    )
    assert built.exit_code == 0, built.output
    revision = json.loads(built.stdout)["revision"]
    document = setup.root / "index.html"
    document.write_text(
        replace_app_shell(
            document.read_text(encoding="utf-8"),
            '<marimo-cell name="missing"></marimo-cell>',
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        ["view", "inspect", "dashboard", "--target", str(notebook_path)],
    )

    output = unstyle(result.output)
    assert result.exit_code == 0, result.output
    assert "projection-cell-not-found" in output
    assert "repair" in output
    assert revision in output


def test_view_read_and_write_share_revision_aware_source_contract(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    runner = CliRunner()
    document = _read_document(runner, notebook_path, "index.html")
    studio = load_studio(notebook_path)
    assert document["catalog_generation"] == studio.catalog_generation
    assert document["view_generation"] == studio.view_generations["dashboard"]
    content = document["content"].replace("Dashboard", "CLI dashboard")
    written = _write_document(
        runner,
        notebook_path,
        "index.html",
        document,
        content,
        json_output=True,
    )

    assert written.exit_code == 0, written.output
    updated = json.loads(written.stdout)
    assert updated["revision"] != document["revision"]
    assert "content" not in updated
    again = _write_document(
        runner,
        notebook_path,
        "index.html",
        updated,
        content.replace("CLI dashboard", "Second dashboard"),
    )
    assert again.exit_code == 0, again.output
    assert (
        "Second dashboard"
        in _read_document(runner, notebook_path, "index.html")["content"]
    )
    stale = _write_document(
        runner,
        notebook_path,
        "index.html",
        document,
        document["content"],
    )
    assert stale.exit_code != 0
    assert isinstance(stale.exception, SourceConflictError)


def _another_writer_edits(root: Path) -> None:
    document = root / "index.html"
    document.write_text(
        document.read_text(encoding="utf-8").replace("Mine", "Theirs"),
        encoding="utf-8",
    )


def _another_writer_recreates_the_view(root: Path) -> None:
    retired = root.with_name("retired-dashboard")
    root.rename(retired)
    shutil.copytree(retired, root)
    shutil.rmtree(retired)


@pytest.mark.parametrize(
    ("intervene", "conflict"),
    [
        (_another_writer_edits, SourceConflictError),
        (_another_writer_recreates_the_view, ViewGenerationConflictError),
    ],
)
def test_view_write_acknowledges_its_own_write_when_another_writer_follows(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    intervene: Callable[[Path], None],
    conflict: type[Exception],
) -> None:
    root = prepare_view(notebook_path).root
    runner = CliRunner()
    document = _read_document(runner, notebook_path, "index.html")
    mine = document["content"].replace("Dashboard", "Mine")
    run_operation = view_source_module.run_provider_operation

    async def run_then_intervene(operation: Callable[[], Any]) -> Any:
        result = await run_operation(operation)
        monkeypatch.setattr(view_source_module, "run_provider_operation", run_operation)
        intervene(root)
        return result

    monkeypatch.setattr(
        view_source_module, "run_provider_operation", run_then_intervene
    )
    written = _write_document(
        runner, notebook_path, "index.html", document, mine, json_output=True
    )
    assert written.exit_code == 0, written.output
    current = root.joinpath("index.html").read_text(encoding="utf-8")

    again = _write_document(
        runner,
        notebook_path,
        "index.html",
        json.loads(written.stdout),
        mine.replace("Mine", "Mine again"),
    )

    assert isinstance(again.exception, conflict)
    assert root.joinpath("index.html").read_text(encoding="utf-8") == current


def test_view_write_rejects_an_identical_recreated_view(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = prepare_view(notebook_path)
    runner = CliRunner()
    document = _read_document(runner, notebook_path, "index.html")
    retired = setup.root.with_name("retired-dashboard")
    setup.root.rename(retired)
    shutil.copytree(retired, setup.root)
    monkeypatch.setattr(
        "marimo_studio._cli.commands.view_source.provider_bootstrap_required",
        lambda _target: pytest.fail("stale source owner reached provider bootstrap"),
    )

    written = _write_document(
        runner,
        notebook_path,
        "index.html",
        document,
        document["content"].replace("Dashboard", "Stale write"),
    )

    assert isinstance(written.exception, ViewGenerationConflictError)
    assert (
        setup.root.joinpath("index.html").read_text(encoding="utf-8")
        == document["content"]
    )


def test_view_manifest_read_rejects_a_replacement_during_owner_capture(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = prepare_view(notebook_path)
    retired = setup.root.with_name("retired-dashboard")
    read_manifest = sources_module._read_view_manifest_locked

    def read_then_replace(
        studio: StudioDefinition,
        view_name: str,
    ) -> ViewDocument:
        document = read_manifest(studio, view_name)
        setup.root.rename(retired)
        shutil.copytree(retired, setup.root)
        return document

    monkeypatch.setattr(
        sources_module,
        "_read_view_manifest_locked",
        read_then_replace,
    )

    result = CliRunner().invoke(
        cli,
        [
            "view",
            "read",
            "dashboard",
            "view.toml",
            "--target",
            str(notebook_path),
            "--json",
        ],
    )

    assert isinstance(result.exception, ViewGenerationConflictError)


def test_view_source_read_rejects_a_replacement_during_owner_capture(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = prepare_view(notebook_path)
    retired = setup.root.with_name("retired-dashboard")
    read_source = sources_module._read

    def read_then_replace(
        studio: StudioWorkspace,
        project: ViewProject,
        spec: SourceDocument,
    ) -> ViewDocument:
        document = read_source(studio, project, spec)
        setup.root.rename(retired)
        shutil.copytree(retired, setup.root)
        return document

    monkeypatch.setattr(sources_module, "_read", read_then_replace)

    result = CliRunner().invoke(
        cli,
        [
            "view",
            "read",
            "dashboard",
            "index.html",
            "--target",
            str(notebook_path),
            "--json",
        ],
    )

    assert isinstance(result.exception, ViewGenerationConflictError)


def test_view_manifest_write_rechecks_a_replacement_after_admission(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = prepare_view(notebook_path)
    runner = CliRunner()
    document = _read_document(runner, notebook_path, "view.toml")
    retired = setup.root.with_name("retired-dashboard")
    reload_owner = sources_module._reload_source_owner
    reloads = 0

    def reload_then_replace(
        studio: StudioDefinition,
        view_name: str,
        *,
        expected_catalog_generation: str | None,
        expected_generation: str | None,
    ) -> StudioDefinition:
        nonlocal reloads
        current = reload_owner(
            studio,
            view_name,
            expected_catalog_generation=expected_catalog_generation,
            expected_generation=expected_generation,
        )
        reloads += 1
        if reloads == 2:
            setup.root.rename(retired)
            shutil.copytree(retired, setup.root)
        return current

    monkeypatch.setattr(sources_module, "_reload_source_owner", reload_then_replace)

    written = _write_document(
        runner,
        notebook_path,
        "view.toml",
        document,
        document["content"] + '\n[options]\nmode = "compact"\n',
    )

    assert isinstance(written.exception, ViewGenerationConflictError)
    assert (
        setup.root.joinpath("view.toml").read_text(encoding="utf-8")
        == document["content"]
    )


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("--catalog-generation", "0" * 63),
        ("--view-generation", "A" * 64),
    ],
)
def test_view_write_rejects_malformed_owner_generations_before_admission(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
    value: str,
) -> None:
    prepare_view(notebook_path)
    arguments: dict[str, str] = {
        "--catalog-generation": "0" * 64,
        "--view-generation": "1" * 64,
    }
    arguments[flag] = value

    def fail_admission(
        _target: str | Path,
        _view_name: str,
        *,
        expected_catalog_generation: str | None,
        expected_generation: str | None,
    ) -> None:
        _ = expected_catalog_generation, expected_generation
        pytest.fail("invalid generation reached admission")

    monkeypatch.setattr(
        "marimo_studio._cli.commands.view_source.admit_source_owner",
        fail_admission,
    )

    result = CliRunner().invoke(
        cli,
        [
            "view",
            "write",
            "dashboard",
            "index.html",
            "--target",
            str(notebook_path),
            "--expected-revision",
            "sha256:revision",
            "--catalog-generation",
            arguments["--catalog-generation"],
            "--view-generation",
            arguments["--view-generation"],
            "--from",
            "-",
        ],
    )

    assert result.exit_code == 2
    assert flag in result.output


def test_view_write_reports_a_missing_view_as_an_owner_conflict(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    studio = load_studio(notebook_path)

    result = CliRunner().invoke(
        cli,
        [
            "view",
            "write",
            "missing",
            "index.html",
            "--target",
            str(notebook_path),
            "--expected-revision",
            "sha256:revision",
            "--catalog-generation",
            studio.catalog_generation,
            "--view-generation",
            "0" * 64,
            "--from",
            "-",
        ],
    )

    assert isinstance(result.exception, ViewGenerationConflictError)
    assert result.exception.current_generation is None


def test_view_manifest_read_and_write_repair_a_malformed_manifest_without_bootstrap(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = prepare_view(notebook_path)
    manifest = setup.root / "view.toml"
    repaired = manifest.read_text(encoding="utf-8")
    malformed = "schema = [\n"
    manifest.write_bytes(malformed.encode("utf-8"))
    monkeypatch.setattr(
        "marimo_studio._cli.commands.view_source.provider_bootstrap_required",
        lambda _target: pytest.fail("view.toml triggered provider bootstrap"),
    )
    runner = CliRunner()
    document = _read_document(runner, notebook_path, "view.toml")
    assert document["content"] == malformed
    written = _write_document(
        runner,
        notebook_path,
        "view.toml",
        document,
        repaired,
        json_output=True,
    )

    assert written.exit_code == 0, written.output
    assert json.loads(written.stdout)["revision"] != document["revision"]
    assert _read_document(runner, notebook_path, "view.toml")["content"] == repaired
    # The repaired catalog has another generation than the malformed one.
    again = _write_document(
        runner,
        notebook_path,
        "view.toml",
        json.loads(written.stdout),
        repaired + "\n# Reviewed\n",
    )
    assert again.exit_code == 0, again.output


@pytest.mark.parametrize("malformed", ["schema = [\n", "schema = 2\n"])
def test_view_inspect_reports_a_malformed_manifest_as_a_repair_record(
    notebook_path: Path,
    malformed: str,
) -> None:
    setup = prepare_view(notebook_path)
    setup.root.joinpath("view.toml").write_text(malformed, encoding="utf-8")

    result = CliRunner().invoke(
        cli,
        ["view", "inspect", "dashboard", "--target", str(notebook_path), "--json"],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert [item["code"] for item in payload["diagnostics"]] == [
        "view-manifest-invalid"
    ]
    assert [item["path"] for item in payload["documents"]] == ["view.toml"]


def test_view_inspect_reports_an_environment_error_for_an_intact_view(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path)

    def unresolvable(_target: object) -> bool:
        raise ConfigurationError("uv must select a different target Python")

    monkeypatch.setattr(
        "marimo_studio._cli.commands.view_source.provider_bootstrap_required",
        unresolvable,
    )

    result = CliRunner().invoke(
        cli,
        ["view", "inspect", "dashboard", "--target", str(notebook_path), "--json"],
    )

    assert isinstance(result.exception, ConfigurationError)
    assert "different target Python" in str(result.exception)


def test_view_inspect_human_output_names_a_diagnostic_file_without_a_line(
    notebook_path: Path,
) -> None:
    setup = prepare_view(notebook_path)
    setup.root.joinpath("view.toml").write_text("schema = 2\n", encoding="utf-8")

    result = CliRunner().invoke(
        cli,
        ["view", "inspect", "dashboard", "--target", str(notebook_path)],
    )

    output = unstyle(result.output)
    assert result.exit_code == 0, result.output
    assert "view.toml · view.toml\n" in output
    assert "None" not in output


def test_view_manifest_repair_rejects_a_changed_sibling_catalog(
    notebook_path: Path,
) -> None:
    dashboard = prepare_view(notebook_path)
    executive = prepare_view(notebook_path, "executive")
    manifest = dashboard.root / "view.toml"
    repaired = manifest.read_text(encoding="utf-8")
    malformed = "schema = [\n"
    manifest.write_text(malformed, encoding="utf-8")
    runner = CliRunner()
    document = _read_document(runner, notebook_path, "view.toml")
    retired = executive.root.with_name("retired-executive")
    executive.root.rename(retired)
    shutil.copytree(retired, executive.root)

    written = _write_document(
        runner,
        notebook_path,
        "view.toml",
        document,
        repaired,
    )

    assert isinstance(written.exception, WorkspaceGenerationConflictError)
    assert manifest.read_text(encoding="utf-8") == malformed


def test_view_manifest_repair_rejects_a_new_manifestless_sibling(
    notebook_path: Path,
) -> None:
    dashboard = prepare_view(notebook_path)
    manifest = dashboard.root / "view.toml"
    repaired = manifest.read_text(encoding="utf-8")
    malformed = "schema = [\n"
    manifest.write_text(malformed, encoding="utf-8")
    runner = CliRunner()
    document = _read_document(runner, notebook_path, "view.toml")
    dashboard.root.parent.joinpath("incoming").mkdir()

    written = _write_document(
        runner,
        notebook_path,
        "view.toml",
        document,
        repaired,
    )

    assert isinstance(written.exception, WorkspaceGenerationConflictError)
    assert manifest.read_text(encoding="utf-8") == malformed


def test_view_manifest_write_keeps_an_external_provider_independent(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = prepare_view(notebook_path)
    manifest = setup.root / "view.toml"
    external = manifest.read_text(encoding="utf-8").replace(
        'provider = "marimo-studio/vanilla"',
        'provider = "example-suite/report"',
    )
    manifest.write_text(external, encoding="utf-8")
    monkeypatch.setattr(
        "marimo_studio._cli.commands.view_source.provider_bootstrap_required",
        lambda _target: pytest.fail("view.toml triggered provider bootstrap"),
    )
    runner = CliRunner()
    document = _read_document(runner, notebook_path, "view.toml")
    updated = external + '\n[options]\nmode = "compact"\n'
    written = _write_document(
        runner,
        notebook_path,
        "view.toml",
        document,
        updated,
        json_output=True,
    )

    assert written.exit_code == 0, written.output
    assert json.loads(written.stdout)["revision"] != document["revision"]
    assert _read_document(runner, notebook_path, "view.toml")["content"] == updated


def test_view_read_rejects_an_invalid_path_before_provider_bootstrap(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path)
    monkeypatch.setattr(
        "marimo_studio._cli.commands.view_source.provider_bootstrap_required",
        lambda _target: pytest.fail("invalid path triggered provider bootstrap"),
    )

    result = CliRunner().invoke(
        cli,
        [
            "view",
            "read",
            "dashboard",
            "../view.toml",
            "--target",
            str(notebook_path),
        ],
    )

    assert isinstance(result.exception, SourceNotFoundError)


def test_view_manifest_read_does_not_adopt_a_reserved_view_name(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    studio = load_studio(notebook_path)
    reserved = studio.view_root / "api"
    reserved.mkdir()
    reserved.joinpath("view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\ncapabilities = []\n',
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        [
            "view",
            "read",
            "api",
            "view.toml",
            "--target",
            str(notebook_path),
            "--json",
        ],
    )

    assert isinstance(result.exception, SourceNotFoundError)
    assert not view_owner_path(studio.view_root, "api").exists()
    shutil.rmtree(reserved)
    assert set(load_studio(notebook_path).views) == {"dashboard"}


@pytest.mark.parametrize("command", ("read", "write"))
def test_view_manifest_commands_admit_the_notebook_before_source_io(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    target = tmp_path / "analysis.txt"
    target.write_text("import marimo\n", encoding="utf-8")
    monkeypatch.setattr(
        "marimo_studio._cli.commands.view_source.read_source_input",
        lambda _source: pytest.fail("invalid target consumed source input"),
    )
    arguments = ["view", command, "dashboard", "view.toml"]
    if command == "write":
        arguments.extend(
            [
                "--expected-revision",
                "revision",
                "--catalog-generation",
                "0" * 64,
                "--view-generation",
                "0" * 64,
                "--from",
                "-",
            ]
        )

    result = CliRunner().invoke(
        cli,
        [*arguments, "--target", str(target)],
    )

    assert isinstance(result.exception, ConfigurationError)


def test_view_write_bounds_and_decodes_replacement_source(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path)
    runner = CliRunner()
    document = _read_document(runner, notebook_path, "index.html")
    monkeypatch.setattr("marimo_studio._cli.input.SOURCE_DOCUMENT_MAX_BYTES", 4)
    oversized = tmp_path / "oversized.html"
    oversized.write_bytes(b"12345")
    invalid = tmp_path / "invalid.html"
    invalid.write_bytes(b"\xff")

    arguments = [
        "view",
        "write",
        "dashboard",
        "index.html",
        "--target",
        str(notebook_path),
        "--expected-revision",
        document["revision"],
        *_owner_arguments(document),
        "--from",
    ]
    too_large = runner.invoke(cli, [*arguments, str(oversized)])
    invalid_text = runner.invoke(cli, [*arguments, str(invalid)])

    assert isinstance(too_large.exception, SourceTooLargeError)
    assert isinstance(invalid_text.exception, SourceEncodingError)
