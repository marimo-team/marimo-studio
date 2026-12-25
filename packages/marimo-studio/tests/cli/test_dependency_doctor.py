from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from marimo_studio._cli.environment import SANDBOX_ENV
from marimo_studio._cli.main import cli
from marimo_studio._filesystem.files import FileTree, Snapshot
from marimo_studio.errors import ConfigurationError


@pytest.fixture(autouse=True)
def in_notebook_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the checks in this interpreter, as inside the notebook's script
    environment Studio re-enters."""
    monkeypatch.setenv(SANDBOX_ENV, "1")


@pytest.fixture
def analysis_dependency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    site_packages = tmp_path / ".venv" / "lib" / "python3.10" / "site-packages"
    metadata = site_packages / "analysis_dependency-1.0.dist-info"
    metadata.mkdir(parents=True)
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: analysis-dependency\nVersion: 1.0\n"
    )
    (metadata / "top_level.txt").write_text("analysis_dependency\n")
    (site_packages / "analysis_dependency.py").write_text(
        'raise RuntimeError("do not import")\n'
    )
    monkeypatch.syspath_prepend(str(site_packages))


@pytest.mark.usefixtures("analysis_dependency")
def test_dependency_doctor_reports_drift_and_missing_runtime_imports(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        "# /// script\n"
        '# dependencies = ["analysis-dependency>=999", "absent-studio-fixture"]\n'
        "# ///\n"
        "import analysis_dependency\nimport absent_module_for_studio_test\n"
        'raise RuntimeError("doctor must not execute notebook code")\n'
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "analysis"\nversion = "0.1"\n'
        'dependencies = ["analysis-dependency"]\n'
    )
    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )
    assert result.exit_code == 1, result.output
    report = json.loads(result.stdout)
    assert report["schema"] == 1
    assert not report["ok"]
    assert {item["code"] for item in report["issues"]} == {
        "metadata-drift",
        "missing-distribution",
        "version-mismatch",
        "missing-import",
    }
    assert report["project"] == str(tmp_path / "pyproject.toml")
    assert report["python"]


@pytest.mark.usefixtures("analysis_dependency")
def test_dependency_doctor_accepts_project_imports_and_inactive_markers(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    source = "import analysis_dependency\nimport local_analysis\nimport json\n"
    notebook.write_text(source)
    (tmp_path / "local_analysis.py").write_text('raise RuntimeError("do not import")\n')
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "analysis"\nversion = "0.1"\n'
        'dependencies = ["analysis-dependency", '
        "\"absent-package; python_version < '2'\"]\n"
    )
    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["ok"]
    assert notebook.read_text() == source


def test_dependency_doctor_checks_configured_provider_requirements(
    notebook_path: Path,
) -> None:
    from marimo_studio._views.create import prepare_view

    prepare_view(notebook_path)
    notebook_path.write_text(
        notebook_path.read_text().replace("marimo-studio==", "marimo-studio>=999.")
    )
    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook_path), "--json"]
    )
    assert result.exit_code == 1, result.output
    report = json.loads(result.stdout)
    assert any(
        "marimo-studio" in value for value in report["declarations"]["providers"]
    )
    assert any(item["code"] == "version-mismatch" for item in report["issues"])


@pytest.mark.parametrize("configuration", ["invalid", "dual", "removed"])
def test_dependency_doctor_reports_dependencies_when_studio_discovery_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    configuration: str,
) -> None:
    import marimo_studio._workspace.config as config_module

    notebook = tmp_path / "analysis.py"
    notebook.write_text("import absent_module_for_studio_test\n")
    project = tmp_path / "pyproject.toml"
    project.write_text(
        '[project]\nname = "analysis"\nversion = "0.1"\n'
        'dependencies = ["absent-package-for-studio-test"]\n'
        '[tool.marimo-studio]\nnotebook = "analysis.py"\n'
        + (
            "default = 42\n"
            if configuration == "invalid"
            else 'default = "dashboard"\n'
        )
    )
    if configuration == "dual":
        notebook.write_text(
            '# /// script\n# [tool.marimo-studio]\n# default = "dashboard"\n# ///\n'
            + notebook.read_text()
        )
    elif configuration == "removed":

        class RemovedConfiguration(FileTree):
            def read(self, path: Path, **options: Any) -> Snapshot:
                if path == project:
                    raise FileNotFoundError(project)
                return super().read(path, **options)

        monkeypatch.setattr(config_module, "FileTree", RemovedConfiguration)
    view = tmp_path / "studio" / "analysis" / "dashboard"
    view.mkdir(parents=True)
    (view / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\ncapabilities = []\n'
    )

    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )

    assert result.exit_code == 1, result.output
    report = json.loads(result.stdout)
    assert not report["ok"]
    assert {issue["code"] for issue in report["issues"]} == {
        "workspace-generation-conflict"
        if configuration == "removed"
        else "configuration-error",
        "missing-distribution",
        "missing-import",
        "undeclared-provider",
    }
    assert report["declarations"]["providers"] == ["marimo-studio"]
    assert report["installed"]["absent-package-for-studio-test"] is None
    assert not report["imports"][0]["available"]


@pytest.mark.usefixtures("analysis_dependency")
def test_dependency_doctor_rejects_unknown_distribution_extras(tmp_path: Path) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        '# /// script\n# dependencies = ["analysis-dependency[studio-missing-extra]"]\n'
        "# ///\n"
        "import analysis_dependency\n"
    )
    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )
    assert result.exit_code == 1, result.output
    assert {item["code"] for item in json.loads(result.stdout)["issues"]} == {
        "unknown-extra"
    }


def test_dependency_doctor_reports_undefined_marker_environment(tmp_path: Path) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        "# /// script\n# dependencies = [\"packaging; extras == 'test'\"]\n# ///\n"
    )

    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )

    assert result.exit_code == 1, result.output
    assert isinstance(result.exception, ConfigurationError)
    assert "packaging; extras" in str(result.exception)


@pytest.mark.parametrize("dependency", ["broken >= !", 'broken; extras == "test"'])
def test_dependency_doctor_reports_invalid_installed_metadata_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dependency: str
) -> None:
    metadata = tmp_path / "broken_distribution-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: broken-distribution\nVersion: 1.0\n"
        f"Requires-Dist: {dependency}\nRequires-Dist: packaging\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        '# /// script\n# dependencies = ["broken-distribution"]\n# ///\n'
    )

    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )

    assert result.exit_code == 1, result.output
    report = json.loads(result.stdout)
    assert report["installed"]["packaging"]
    [issue] = report["issues"]
    assert issue["code"] == "invalid-dependency"
    assert dependency in issue["message"]


def test_dependency_doctor_accepts_the_owning_project_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tmp_path / "notebooks"
    directory.mkdir()
    notebook = directory / "analysis.py"
    source = tmp_path / "src" / "analysis_package"
    source.mkdir(parents=True)
    (source / "__init__.py").write_text('raise RuntimeError("do not import")\n')
    monkeypatch.syspath_prepend(str(source.parent))
    notebook.write_text("import analysis_package\n")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "analysis-project"\nversion = "0.1"\ndependencies = []\n'
    )
    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["imports"][0]["available"]


@pytest.mark.parametrize("view_root", [None, "views"])
@pytest.mark.usefixtures("analysis_dependency")
def test_dependency_doctor_resolves_provider_umbrella_extras(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, view_root: str | None
) -> None:
    from marimo_studio._providers.host.registry import ProviderRegistry

    from ..provider_test_support import ProviderStub, candidate, install_registry

    metadata = tmp_path / "example_suite-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: example-suite\nVersion: 1.0\n"
        "Provides-Extra: recommended\nProvides-Extra: render\n"
        'Requires-Dist: example-suite[render]; extra == "recommended"\n'
        'Requires-Dist: analysis-dependency; extra == "render"\n'
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    install_registry(
        monkeypatch,
        ProviderRegistry(
            (
                candidate(
                    "report",
                    ProviderStub("example-suite/report", "default"),
                    distribution="example-suite",
                ),
            ),
            {"example-suite/report": "example-suite[render]"},
        ),
    )
    notebook = tmp_path / "analysis.py"
    notebook.write_text("import analysis_dependency\n")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "analysis"\nversion = "0.1"\n'
        'dependencies = ["example-suite[recommended]"]\n'
        + (
            '[tool.marimo-studio]\nnotebook = "analysis.py"\n'
            f'default = "dashboard"\nview_root = "{view_root}"\n'
            if view_root is not None
            else ""
        )
    )
    view = tmp_path / (view_root or "studio/analysis") / "dashboard"
    view.mkdir(parents=True)
    (view / "view.toml").write_text(
        'schema = 2\nprovider = "example-suite/report"\ncapabilities = []\n'
    )
    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["ok"]
    assert report["declarations"]["providers"] == ["example-suite[render]"]
    assert report["installed"]["analysis-dependency"]


@pytest.mark.deno
@pytest.mark.usefixtures("analysis_dependency")
def test_dependency_doctor_leaves_the_project_out_of_the_script_environment(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        '# /// script\n# dependencies = ["polars"]\n# ///\n'
        "import polars\nimport analysis_dependency\n"
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "analysis"\nversion = "0.1"\n'
        "dependencies = ["
        '"analysis-dependency", "absent-studio-fixture", "marimo-studio[deno]"]\n'
    )
    view = tmp_path / "studio" / "analysis" / "dashboard"
    view.mkdir(parents=True)
    (view / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/react"\ncapabilities = []\n'
    )
    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )
    assert result.exit_code == 1, result.output
    report = json.loads(result.stdout)
    assert {issue["code"] for issue in report["issues"]} == {
        "metadata-drift",
        "undeclared-import",
    }
    assert [
        issue["message"]
        for issue in report["issues"]
        if issue["code"] == "undeclared-import"
    ] == ["Import 'analysis_dependency' is outside the declared dependency environment"]


def test_dependency_doctor_leaves_studio_s_packages_out_of_the_script_environment(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        '# /// script\n# dependencies = ["marimo-studio"]\n# ///\n'
        "import marimo_export\n"
    )

    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )

    assert result.exit_code == 1, result.output
    report = json.loads(result.stdout)
    assert [issue["code"] for issue in report["issues"]] == ["undeclared-import"]
    assert report["installed"]["marimo-studio"]


def test_dependency_doctor_rejects_undeclared_packages_in_project_venv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    site_packages = tmp_path / ".venv" / "lib" / "python3.12" / "site-packages"
    site_packages.mkdir(parents=True)
    (site_packages / "accidental_dependency.py").write_text(
        'raise RuntimeError("do not import")\n'
    )
    monkeypatch.syspath_prepend(str(site_packages))
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "analysis"\nversion = "0.1"\ndependencies = []\n'
    )
    notebook = tmp_path / "analysis.py"
    notebook.write_text("import accidental_dependency\n")
    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )
    assert result.exit_code == 1, result.output
    report = json.loads(result.stdout)
    assert report["imports"][0]["available"]
    assert not report["imports"][0]["local"]
    assert {issue["code"] for issue in report["issues"]} == {"undeclared-import"}


@pytest.mark.usefixtures("analysis_dependency")
def test_dependency_doctor_accepts_conda_packages_a_pixi_workspace_declares(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    site_packages = (
        tmp_path / ".pixi" / "envs" / "default" / "lib" / "python3.12" / "site-packages"
    )
    site_packages.mkdir(parents=True)
    (site_packages / "conda_package.py").write_text(
        'raise RuntimeError("do not import")\n'
    )
    metadata = site_packages / "conda_package-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: conda-package\nVersion: 1.0\n"
    )
    (metadata / "top_level.txt").write_text("conda_package\n")
    monkeypatch.syspath_prepend(str(site_packages))
    (tmp_path / "pixi.toml").write_text(
        '[workspace]\nname = "analysis"\nchannels = ["conda-forge"]\n'
        'platforms = ["linux-64"]\n\n'
        '[dependencies]\npython = "3.12.*"\nconda-package = "*"\n\n'
        '[pypi-dependencies]\nanalysis-dependency = "*"\n'
    )
    monkeypatch.delenv(SANDBOX_ENV)
    monkeypatch.setenv("PIXI_PROJECT_MANIFEST", str(tmp_path / "pixi.toml"))
    monkeypatch.setenv("CONDA_PREFIX", sys.prefix)
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        "# /// script\n# dependencies = []\n# ///\n"
        "import analysis_dependency\nimport conda_package\n"
    )
    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["project"] == str(tmp_path / "pixi.toml")
    assert report["declarations"]["project"] == ["analysis-dependency"]


@pytest.mark.parametrize(
    ("environment", "declared"),
    (
        (None, ["marimo", "click"]),
        ("docs", ["marimo", "click", "docs-tool"]),
        ("lean", ["docs-tool"]),
    ),
)
def test_dependency_doctor_reads_the_activated_pixi_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    environment: str | None,
    declared: list[str],
) -> None:
    running, other = ("win", "unix") if sys.platform == "win32" else ("unix", "win")
    manifest = tmp_path / "pixi.toml"
    manifest.write_text(
        '[workspace]\nname = "analysis"\nchannels = ["conda-forge"]\n'
        'platforms = ["linux-64", "osx-arm64", "win-64"]\n\n'
        '[dependencies]\npython = "3.12.*"\n\n'
        '[pypi-dependencies]\nmarimo = "*"\n\n'
        f'[target.{running}.pypi-dependencies]\nclick = "*"\n\n'
        f'[target.{other}.pypi-dependencies]\nother-platform-tool = "*"\n\n'
        '[feature.docs.pypi-dependencies]\ndocs-tool = "*"\n\n'
        '[environments]\ndocs = ["docs"]\n'
        'lean = { features = ["docs"], no-default-feature = true }\n'
    )
    monkeypatch.delenv("PIXI_PROJECT_MANIFEST", raising=False)
    if environment is not None:
        monkeypatch.setenv("PIXI_PROJECT_MANIFEST", str(manifest))
        monkeypatch.setenv("PIXI_ENVIRONMENT_NAME", environment)
    notebook = tmp_path / "analysis.py"
    notebook.write_text("import marimo\n")

    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )

    report = json.loads(result.stdout)
    assert report["declarations"]["project"] == declared


def test_dependency_doctor_flags_pixi_git_sources_for_verification(
    tmp_path: Path,
) -> None:
    (tmp_path / "pixi.toml").write_text(
        '[workspace]\nname = "analysis"\nchannels = ["conda-forge"]\n'
        'platforms = ["linux-64"]\n\n'
        '[dependencies]\npython = "3.12.*"\n\n'
        "[pypi-dependencies]\n"
        'click = { git = "https://github.com/pallets/click.git", tag = "8.1.7" }\n'
    )
    notebook = tmp_path / "analysis.py"
    notebook.write_text("import click\n")

    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )

    report = json.loads(result.stdout)
    assert report["declarations"]["project"] == [
        "click @ git+https://github.com/pallets/click.git@8.1.7"
    ]
    unverified = next(
        issue for issue in report["issues"] if issue["code"] == "unverified-source"
    )
    assert "click" in unverified["message"]


def test_dependency_doctor_checks_a_script_notebook_in_its_script_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        '# /// script\n# dependencies = ["marimo"]\n# ///\nimport marimo\n'
    )
    monkeypatch.delenv(SANDBOX_ENV)
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/uv")
    entered: list[Path] = []

    def run_in_environment(target: Any, _arguments: list[str]) -> int:
        entered.append(target.notebook)
        return 0

    monkeypatch.setattr(
        "marimo_studio._cli.commands.doctor.run_in_environment", run_in_environment
    )

    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )

    assert result.exit_code == 0, result.output
    assert entered == [notebook.resolve()]


def test_dependency_doctor_checks_this_python_when_the_script_lists_no_marimo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        '# /// script\n# dependencies = ["absent-studio-fixture"]\n# ///\n'
    )
    monkeypatch.delenv(SANDBOX_ENV)
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/uv")
    monkeypatch.setattr(
        "marimo_studio._cli.commands.doctor.run_in_environment",
        lambda _target, _arguments: pytest.fail("marimo on PATH runs this notebook"),
    )

    result = CliRunner().invoke(
        cli, ["doctor", "--dependencies", "--target", str(notebook), "--json"]
    )

    report = json.loads(result.stdout)
    assert report["environment"] == "current"
    [issue] = report["issues"]
    assert issue["code"] == "missing-distribution"
    assert "list marimo and the notebook's packages" in issue["hint"]


def test_dependency_doctor_names_the_environment_it_checked(tmp_path: Path) -> None:
    script = tmp_path / "script.py"
    script.write_text(
        '# /// script\n# dependencies = ["absent-studio-fixture"]\n# ///\n'
        "import absent_module_for_studio_test\n"
    )
    plain = tmp_path / "plain.py"
    plain.write_text("import absent_module_for_studio_test\n")

    reports = [
        json.loads(
            CliRunner()
            .invoke(cli, ["doctor", "--dependencies", "--target", str(path), "--json"])
            .stdout
        )
        for path in (script, plain)
    ]

    assert [report["environment"] for report in reports] == ["script", "current"]
    hints = [
        {issue["code"]: issue.get("hint") for issue in report["issues"]}
        for report in reports
    ]
    assert "PEP 723 dependencies" in hints[0]["missing-import"]
    assert "environment that runs marimo" in hints[1]["missing-import"]
