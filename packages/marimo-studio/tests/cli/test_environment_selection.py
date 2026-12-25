from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from importlib.metadata import version
from itertools import pairwise
from pathlib import Path

import pytest

import marimo_studio._cli.environment as environment_module
from marimo_studio._cli.environment import (
    SANDBOX_ENV,
    environment_command,
    marimo_command,
    provider_bootstrap_required,
    script_environment,
)
from marimo_studio._workspace.installation import InvokingDistribution
from marimo_studio.errors import ConfigurationError

from ..helpers import script_metadata


@dataclass(frozen=True)
class _Target:
    root: Path
    notebook: Path


@pytest.mark.parametrize(
    (
        "project_requirement",
        "source_declaration",
        "expected_requirement",
        "uses_source_checkout",
    ),
    (
        (
            "marimo-studio>=0",
            "",
            f"marimo-studio=={version('marimo-studio')}",
            True,
        ),
        (
            f"marimo-studio=={version('marimo-studio')}",
            "",
            f"marimo-studio=={version('marimo-studio')}",
            True,
        ),
        (
            "marimo-studio==999.0.0",
            "",
            "marimo-studio==999.0.0",
            False,
        ),
        (
            "marimo-studio @ https://example.com/studio.whl",
            "",
            "marimo-studio @ https://example.com/studio.whl",
            False,
        ),
        (
            "marimo-studio>=0",
            """
[tool.uv.sources]
marimo-studio = { path = "./declared-studio" }
""",
            "marimo-studio>=0",
            False,
        ),
    ),
)
def test_project_requirement_selects_the_studio_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    project_requirement: str,
    source_declaration: str,
    expected_requirement: str,
    uses_source_checkout: bool,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text("import marimo\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        f"""\
[project]
name = "analysis"
version = "0.0.1"
dependencies = ["{project_requirement}"]
{source_declaration}
""",
        encoding="utf-8",
    )
    source_root = tmp_path / "invoking-studio"
    source_root.mkdir()
    monkeypatch.setattr(environment_module.shutil, "which", lambda _: "/usr/bin/uv")
    monkeypatch.setattr(
        environment_module,
        "package_source_root",
        lambda: source_root,
    )

    command = environment_command(_Target(tmp_path, notebook), ["python", "-V"])

    assert ["--with", expected_requirement] in [
        list(pair) for pair in pairwise(command)
    ]
    assert "--isolated" not in command
    if uses_source_checkout:
        assert command[command.index("--with-editable") + 1] == str(source_root)
    else:
        assert "--with-editable" not in command


def test_inactive_project_source_cannot_replace_the_invoking_studio(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text("import marimo\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        """\
[project]
name = "analysis"
version = "0.0.1"
dependencies = ["marimo-studio ; python_version < '3.0'"]

[tool.uv.sources]
marimo-studio = { path = "./inactive-studio" }
""",
        encoding="utf-8",
    )
    source_root = tmp_path / "invoking-studio"
    source_root.mkdir()
    monkeypatch.setattr(environment_module.shutil, "which", lambda _: "/usr/bin/uv")
    monkeypatch.setattr(
        environment_module,
        "package_source_root",
        lambda: source_root,
    )

    command = environment_command(_Target(tmp_path, notebook), ["python", "-V"])

    assert "--no-sources-package" in command
    index = command.index("--no-sources-package")
    assert command[index + 1] == "marimo-studio"
    assert command[command.index("--with-editable") + 1] == str(source_root)


@pytest.mark.supported_python
def test_provider_bootstrap_follows_only_an_active_declared_source(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            f"""\
requires-python = ">=3.10"
dependencies = ["marimo-studio=={version("marimo-studio")}"]

[tool.uv.sources]
marimo-studio = {{ path = "./declared-studio" }}
"""
        ),
        encoding="utf-8",
    )
    target = _Target(tmp_path, notebook)

    assert provider_bootstrap_required(target)

    notebook.write_text(
        script_metadata(
            f"""\
requires-python = ">=3.10"
dependencies = [
  "marimo-studio=={version("marimo-studio")} ; python_version < '3.0'",
]

[tool.uv.sources]
marimo-studio = {{ path = "./declared-studio" }}
"""
        ),
        encoding="utf-8",
    )

    assert not provider_bootstrap_required(target)


@pytest.mark.supported_python
def test_marker_bootstrap_rejects_a_different_target_python(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=99"
dependencies = [
  "marimo-studio ; python_version >= '3.0'",
]
"""
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="different target Python"):
        environment_command(_Target(tmp_path, notebook), ["python", "-V"])


def test_project_and_notebook_reject_conflicting_exact_studio_versions(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            f"""\
requires-python = ">=3.10"
dependencies = ["marimo-studio=={version("marimo-studio")}"]
"""
        ),
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        """\
[project]
name = "analysis"
version = "0.0.1"
dependencies = ["marimo-studio==999.0.0"]
""",
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="conflicting exact"):
        environment_command(_Target(tmp_path, notebook), ["python", "-V"])


@pytest.mark.native_process
def test_source_checkout_reentry_uses_local_package_for_unversioned_requirement(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = ["marimo-studio"]
"""
        ),
        encoding="utf-8",
    )
    target = _Target(tmp_path, notebook)
    command = environment_command(
        target,
        [
            "python",
            "-c",
            "from pathlib import Path; import marimo_studio; "
            "print(Path(marimo_studio.__file__).resolve())",
        ],
    )

    result = subprocess.run(
        command,
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    source_root = environment_module.package_source_root()
    assert source_root is not None
    assert Path(result.stdout.strip()).is_relative_to(source_root)
    assert command[command.index("--with-editable") + 1] == str(source_root)


@pytest.mark.parametrize(
    ("requirement", "uses_source_checkout"),
    (
        ("marimo-studio", True),
        (f"marimo-studio=={version('marimo-studio')}", True),
        ("marimo-studio==999.0.0", False),
    ),
)
def test_source_checkout_respects_the_declared_exact_studio_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    requirement: str,
    uses_source_checkout: bool,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            f"""\
requires-python = ">=3.10"
dependencies = ["{requirement}"]
"""
        ),
        encoding="utf-8",
    )
    source_root = tmp_path / "studio-source"
    source_root.mkdir()
    monkeypatch.setattr(
        environment_module,
        "package_source_root",
        lambda: source_root,
    )

    command = environment_command(_Target(tmp_path, notebook), ["python", "-V"])

    if uses_source_checkout:
        assert command[command.index("--with-editable") + 1] == str(source_root)
    else:
        assert "--with-editable" not in command
        requirements = [value for flag, value in pairwise(command) if flag == "--with"]
        assert "marimo-studio==999.0.0" in requirements


def test_notebook_source_claim_omits_the_invoking_checkout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = ["marimo-studio>=0"]

[tool.uv.sources]
marimo-studio = { path = "./declared-studio" }
"""
        ),
        encoding="utf-8",
    )
    invoking_source = tmp_path / "invoking-studio"
    invoking_source.mkdir()
    declared_source = tmp_path / "declared-studio"
    declared_source.mkdir()
    monkeypatch.setattr(
        environment_module,
        "package_source_root",
        lambda: invoking_source,
    )

    command = environment_command(_Target(tmp_path, notebook), ["python", "-V"])

    assert "--with-editable" not in command
    requirements = [value for flag, value in pairwise(command) if flag == "--with"]
    assert f"marimo-studio @ {declared_source.as_uri()}" in requirements


@pytest.mark.parametrize("marker_matches", [False, True])
def test_export_marker_controls_the_invoking_export_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker_matches: bool,
) -> None:
    notebook = tmp_path / "analysis.py"
    python = f"{sys.version_info.major}.{sys.version_info.minor}"
    operator = "==" if marker_matches else "!="
    notebook.write_text(
        "# /// script\n"
        f'# requires-python = "=={python}.*"\n'
        '# dependencies = ["marimo-export @ https://example.com/export.whl ; '
        f"python_version {operator} '{python}'\"]\n"
        "# ///\n",
        encoding="utf-8",
    )
    export = tmp_path / "invoking-export"
    monkeypatch.setattr(
        environment_module,
        "invoking_distribution",
        lambda name: InvokingDistribution(name, "0.2.2", editable=export),
    )

    command = environment_command(_Target(tmp_path, notebook), ["python", "-V"])

    assert ("--python", sys.executable) in pairwise(command)
    assert (("--with-editable", str(export)) in pairwise(command)) is not marker_matches


def _script(tmp_path: Path, dependencies: str, extra: str = "") -> Path:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        f'# /// script\n# requires-python = ">=3.11"\n# dependencies = {dependencies}\n'
        f"{extra}# ///\nimport marimo\n",
        encoding="utf-8",
    )
    return notebook


def test_marimo_starts_in_the_notebook_s_script_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SANDBOX_ENV, raising=False)
    notebook = _script(
        tmp_path,
        '["marimo==0.26.0", "pandas", "marimo-studio==0.0.1"]',
        '#\n# [tool.uv]\n# index-url = "https://pypi.example/simple"\n',
    )

    command = marimo_command(None, notebook)

    assert command[:2] == ("uv", "run")
    assert command[-2:] == ("--", "marimo")
    flags = list(command[2:-2])
    assert [
        flags[index + 1] for index, flag in enumerate(flags) if flag == "--with"
    ] == [
        "marimo==0.26.0",
        "pandas",
    ]
    assert ("--python", ">=3.11") in pairwise(flags)
    assert ("--index-url", "https://pypi.example/simple") in pairwise(flags)


STUDIO_WHEEL = "https://example.com/marimo_studio-0.0.1-py3-none-any.whl"


@pytest.mark.parametrize(
    ("declaration", "studio"),
    [
        ('dependencies = ["numpy"]', f"marimo-studio=={version('marimo-studio')}"),
        (
            'dependencies = ["numpy", "marimo-studio==0.0.1"]',
            "marimo-studio==0.0.1",
        ),
        (
            'dependencies = ["numpy", "marimo-studio"]\n[tool.uv.sources]\n'
            f'marimo-studio = {{ url = "{STUDIO_WHEEL}" }}',
            f"marimo-studio @ {STUDIO_WHEEL}",
        ),
    ],
    ids=["undeclared", "version", "source"],
)
def test_the_script_environment_adds_only_studio_to_the_one_marimo_starts_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declaration: str, studio: str
) -> None:
    monkeypatch.delenv(SANDBOX_ENV, raising=False)
    monkeypatch.setattr(environment_module.shutil, "which", lambda _: "/usr/bin/uv")
    monkeypatch.setattr(environment_module, "package_source_root", lambda: None)
    monkeypatch.setattr(environment_module, "invoking_studio", lambda: None)
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "analysis"\nversion = "0.1"\n{declaration}\n',
        encoding="utf-8",
    )
    notebook = _script(
        tmp_path,
        '["marimo==0.26.0", "pandas"]',
        '#\n# [tool.uv]\n# index-url = "https://pypi.example/simple"\n',
    )
    marimo = marimo_command(None, notebook)

    script = script_environment(_Target(tmp_path, notebook))
    assert script is not None
    command = environment_command(script, ["marimo-studio", "doctor"])

    assert command == [
        *marimo[: marimo.index("--")],
        *("--with", studio, "--", "marimo-studio", "doctor"),
    ]


@pytest.mark.parametrize(
    "dependencies", ['["pandas"]', None], ids=["without-marimo", "without-block"]
)
def test_marimo_comes_from_path_without_a_script_that_lists_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dependencies: str | None
) -> None:
    monkeypatch.delenv(SANDBOX_ENV, raising=False)
    notebook = (
        _script(tmp_path, dependencies)
        if dependencies is not None
        else tmp_path / "plain.py"
    )
    notebook.touch()

    assert marimo_command(None, notebook) == ("marimo",)


def test_marimo_comes_from_path_inside_the_notebook_s_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SANDBOX_ENV, "1")
    notebook = _script(tmp_path, '["marimo"]')

    assert marimo_command(None, notebook) == ("marimo",)
    assert marimo_command(("uvx", "marimo"), notebook) == ("uvx", "marimo")
