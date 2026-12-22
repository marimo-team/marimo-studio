from __future__ import annotations

import json
import os
import subprocess
import sysconfig
from dataclasses import dataclass
from importlib.metadata import requires, version
from itertools import pairwise
from pathlib import Path
from typing import cast

import pytest
from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from marimo_studio._cli.environment import (
    SANDBOX_ENV,
    _notebook_environment_flags,
    environment_command,
)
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
from marimo_studio.errors import ConfigurationError, DependencyError
from marimo_studio.view_providers import ProviderAvailability

from ..helpers import notebook_source, script_metadata
from ..provider_test_support import (
    ProviderStub,
    candidate,
    install_registry,
)


@dataclass(frozen=True)
class _Target:
    root: Path
    notebook: Path


@pytest.mark.native_process
def test_fresh_reentry_installs_react_svelte_and_external_provider_requirements(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        _deno,
        "deno_availability",
        lambda: ProviderAvailability(True),
    )
    package = notebook_path.parent / "example-suite"
    (package / "src" / "example_suite").mkdir(parents=True)
    (package / "pyproject.toml").write_text(
        """\
[project]
name = "example-suite"
version = "1.0.0"

[build-system]
requires = ["uv_build==0.12.2"]
build-backend = "uv_build"
""",
        encoding="utf-8",
    )
    (package / "src" / "example_suite" / "__init__.py").write_text(
        'VALUE = "external-provider"\n',
        encoding="utf-8",
    )
    notebook_path.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = ["example-suite"]

[tool.uv.sources]
example-suite = { path = "./example-suite" }
"""
        )
        + "\n"
        + notebook_path.read_text(encoding="utf-8"),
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
    command = environment_command(
        load_studio(notebook_path),
        [
            "python",
            "-c",
            "from importlib.metadata import version; import example_suite; "
            "from marimo_studio._providers.builtin.deno_react import "
            "provider as react; "
            "from marimo_studio._providers.builtin.deno_svelte import "
            "provider as svelte; "
            "print(':'.join((version('marimo-studio'), version('deno'), "
            "version('example-suite'), example_suite.VALUE, react.info.title, "
            "svelte.info.title)))",
        ],
    )

    result = subprocess.run(
        command,
        cwd=notebook_path.parent,
        check=False,
        capture_output=True,
        text=True,
        # Fresh resolution downloads from the package index. uv retries a stalled
        # download three times with a 30 s read timeout, so the guard outlasts that.
        timeout=300,
    )

    assert result.returncode == 0, result.stderr
    studio_version, deno_version, *details = result.stdout.strip().split(":")
    deno = next(
        requirement
        for requirement in map(Requirement, requires("marimo-studio") or ())
        if canonicalize_name(requirement.name) == "deno"
    )
    assert studio_version == version("marimo-studio")
    assert deno.specifier.contains(deno_version)
    assert details == [
        "1.0.0",
        "external-provider",
        react_provider.info.title,
        svelte_provider.info.title,
    ]
    assert "--isolated" in command
    assert "--no-project" in command


def test_config_only_pyproject_keeps_the_inline_environment_isolated(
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
    (tmp_path / "pyproject.toml").write_text(
        """\
[tool.marimo.runtime]
auto_instantiate = true
""",
        encoding="utf-8",
    )

    command = environment_command(_Target(tmp_path, notebook), ["python", "-V"])

    assert "--project" not in command
    assert "--isolated" in command
    assert "--no-project" in command


def test_config_only_pyproject_bounds_outer_workspace_discovery(
    tmp_path: Path,
) -> None:
    inner = tmp_path / "workspace" / "notebooks"
    inner.mkdir(parents=True)
    notebook = inner / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = ["marimo-studio"]
"""
        ),
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        """\
[tool.uv.workspace]
members = []
""",
        encoding="utf-8",
    )
    (inner / "pyproject.toml").write_text(
        """\
[tool.marimo.runtime]
auto_instantiate = true
""",
        encoding="utf-8",
    )

    command = environment_command(_Target(inner, notebook), ["python", "-V"])

    assert "--project" not in command
    assert "--isolated" in command
    assert "--no-project" in command


def test_invalid_nearest_pyproject_blocks_inline_environment(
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
    (tmp_path / "pyproject.toml").write_text(
        """\
[project]
name = "analysis"
dependencies = [
""",
        encoding="utf-8",
    )

    with pytest.raises(DependencyError, match="Invalid project metadata"):
        environment_command(_Target(tmp_path, notebook), ["python", "-V"])


@pytest.mark.native_process
def test_notebook_environment_composes_project_and_pep_723_sources(
    tmp_path: Path,
) -> None:
    project_package = tmp_path / "project-demo"
    (project_package / "src" / "project_demo").mkdir(parents=True)
    (project_package / "pyproject.toml").write_text(
        """\
[project]
name = "project-demo"
version = "1.0.0"
""",
        encoding="utf-8",
    )
    (project_package / "src" / "project_demo" / "__init__.py").write_text(
        'VALUE = "project-source"\n',
        encoding="utf-8",
    )
    notebook_package = tmp_path / "notebook,demo"
    (notebook_package / "src" / "notebook_demo").mkdir(parents=True)
    (notebook_package / "pyproject.toml").write_text(
        """\
[project]
name = "notebook-demo"
version = "1.0.0"
""",
        encoding="utf-8",
    )
    (notebook_package / "src" / "notebook_demo" / "__init__.py").write_text(
        'VALUE = "notebook-source"\n',
        encoding="utf-8",
    )
    notebook_dir = tmp_path / "notebooks"
    notebook_dir.mkdir()
    notebook = notebook_dir / "analysis.py"
    notebook.write_text(
        notebook_source(
            notebook_dir / "executed",
            dependencies=("notebook-demo",),
        ).replace(
            "# ///\nimport marimo",
            "#\n# [tool.uv.sources]\n"
            '# notebook-demo = { path = "../notebook,demo" }\n'
            "# ///\nimport marimo",
        ),
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        """\
[project]
name = "analysis"
version = "0.0.1"
dependencies = ["project-demo"]

[tool.uv.sources]
project-demo = { path = "./project-demo" }
""",
        encoding="utf-8",
    )
    studio = prepare_view(notebook).workspace
    assert studio is not None

    command = environment_command(
        studio,
        [
            "python",
            "-c",
            "import notebook_demo, project_demo; "
            "print(f'{project_demo.VALUE}:{notebook_demo.VALUE}')",
        ],
    )
    result = subprocess.run(
        command,
        cwd=notebook_dir,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "project-source:notebook-source"


@pytest.mark.native_process
def test_the_dependency_check_misses_what_only_the_project_installs(
    tmp_path: Path,
) -> None:
    package = tmp_path / "project-demo"
    (package / "src" / "project_demo").mkdir(parents=True)
    (package / "pyproject.toml").write_text(
        '[project]\nname = "project-demo"\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (package / "src" / "project_demo" / "__init__.py").touch()
    (tmp_path / "pyproject.toml").write_text(
        """\
[project]
name = "analysis"
version = "0.0.1"
dependencies = ["marimo", "project-demo"]

[tool.uv.sources]
project-demo = { path = "./project-demo" }
""",
        encoding="utf-8",
    )
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata('dependencies = ["marimo"]\n')
        + "import marimo\nimport project_demo\n",
        encoding="utf-8",
    )
    environment = {
        name: value for name, value in os.environ.items() if name != SANDBOX_ENV
    }

    result = subprocess.run(
        [
            str(Path(sysconfig.get_path("scripts")) / "marimo-studio"),
            *("doctor", "--dependencies", "--target", str(notebook), "--json"),
        ],
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )

    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)
    assert report["environment"] == "script"
    assert {module["module"]: module["available"] for module in report["imports"]} == {
        "marimo": True,
        "project_demo": False,
    }
    assert {issue["code"] for issue in report["issues"]} == {
        "metadata-drift",
        "missing-import",
    }


def test_inline_environment_preserves_the_notebook_studio_source(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = ["humanize>=4", "marimo-studio==1.2.3"]

[tool.uv.sources]
marimo-studio = { git = "https://example.test/old.git" }

[[tool.uv.index]]
name = "private"
url = "https://packages.example/simple"
"""
        ),
        encoding="utf-8",
    )

    flags = _notebook_environment_flags(
        notebook,
        (f"marimo-studio=={version('marimo-studio')}",),
        compose_project=False,
        marker_environment=None,
    )
    requirements = [value for flag, value in pairwise(flags) if flag == "--with"]

    assert set(requirements) == {
        "humanize>=4",
        "marimo-studio @ git+https://example.test/old.git",
    }
    assert flags[flags.index("--index") + 1] == "https://packages.example/simple"


def test_inline_environment_encodes_local_path_sources_and_keeps_markers(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        "# /// script\n"
        '# dependencies = ["local-package"]\n'
        "#\n"
        "# [tool.uv.sources]\n"
        '# local-package = { path = "local,package", '
        "marker = \"python_version >= '3.10'\" }\n"
        "# ///\n",
        encoding="utf-8",
    )
    source = tmp_path / "local,package"

    flags = _notebook_environment_flags(
        notebook,
        (f"marimo-studio=={version('marimo-studio')}",),
        compose_project=False,
        marker_environment=None,
    )

    requirements = [value for flag, value in pairwise(flags) if flag == "--with"]
    assert (
        f"local-package @ {source.as_uri().replace(',', '%2C')}; "
        "python_version >= '3.10'"
    ) in requirements


@pytest.mark.parametrize(
    "launch_requirement",
    (
        "marimo-studio==0.1.0",
        "marimo-studio[deno]==0.1.0",
    ),
)
def test_inline_environment_preserves_exact_pin_and_declared_provider_extras(
    tmp_path: Path,
    launch_requirement: str,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = ["marimo-studio[deno]==1.2.3"]
"""
        ),
        encoding="utf-8",
    )

    flags = _notebook_environment_flags(
        notebook,
        (launch_requirement,),
        compose_project=False,
        marker_environment=None,
    )
    requirements = [value for flag, value in pairwise(flags) if flag == "--with"]

    assert "marimo-studio[deno]==1.2.3" in requirements


def test_inline_environment_accepts_equivalent_exact_version_spellings(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = ["marimo-studio==1.0", "marimo-studio[deno]==1.0.0"]
"""
        ),
        encoding="utf-8",
    )

    flags = _notebook_environment_flags(
        notebook,
        (f"marimo-studio=={version('marimo-studio')}",),
        compose_project=False,
        marker_environment=None,
    )
    requirements = [value for flag, value in pairwise(flags) if flag == "--with"]

    assert "marimo-studio[deno]==1.0" in requirements


def test_inline_environment_pins_each_launch_requirement_in_isolation(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = ["marimo-studio[deno]>=0", "example-suite[runtime]>=0"]
"""
        ),
        encoding="utf-8",
    )

    flags = _notebook_environment_flags(
        notebook,
        (
            "marimo-studio[deno]==0.1.0",
            "example-suite==1.0.0",
        ),
        compose_project=False,
        marker_environment=None,
    )
    requirements = [value for flag, value in pairwise(flags) if flag == "--with"]

    assert set(requirements) == {
        "marimo-studio[deno]==0.1.0",
        "example-suite[runtime]==1.0.0",
    }
    assert "--isolated" in flags
    assert "--no-project" in flags


def test_inline_environment_ignores_a_false_external_provider_source(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = [
  "marimo-studio>=0",
  "example-suite[runtime] @ git+https://e.test/p.git@v1 ; python_version < '3.0'",
]

[tool.uv.sources]
example-suite = { path = "./inactive-provider" }
"""
        ),
        encoding="utf-8",
    )

    flags = _notebook_environment_flags(
        notebook,
        (
            "marimo-studio==0.1.0",
            "example-suite[render]==1.0.0",
        ),
        compose_project=False,
        marker_environment=cast(dict[str, str], default_environment()),
    )
    requirements = [value for flag, value in pairwise(flags) if flag == "--with"]

    assert "example-suite[render]==1.0.0" in requirements
    assert all("inactive-provider" not in value for value in requirements)


def test_inline_environment_ignores_a_false_studio_uv_source(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = [
  "marimo-studio ; python_version < '3.0'",
]

[tool.uv.sources]
marimo-studio = { path = "./inactive-studio" }
"""
        ),
        encoding="utf-8",
    )

    flags = _notebook_environment_flags(
        notebook,
        ("marimo-studio==0.1.0",),
        compose_project=False,
        marker_environment=cast(dict[str, str], default_environment()),
    )
    requirements = [value for flag, value in pairwise(flags) if flag == "--with"]

    assert "marimo-studio==0.1.0" in requirements
    assert all("inactive-studio" not in value for value in requirements)


def test_inline_environment_rejects_conflicting_external_provider_sources(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        script_metadata(
            """\
requires-python = ">=3.10"
dependencies = [
  "example-suite @ git+https://example.test/provider.git@v1",
  "example-suite @ git+https://example.test/provider.git@v2",
]
"""
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="conflicting direct sources"):
        _notebook_environment_flags(
            notebook,
            (
                "marimo-studio==0.1.0",
                "example-suite==1.0.0",
            ),
            compose_project=False,
            marker_environment=None,
        )
