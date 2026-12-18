"""A uv project that declares an older Studio, run with a newer one, through
real uv and a marimo host of the pinned release."""

from __future__ import annotations

import base64
import hashlib
import os
import shlex
import subprocess
import sysconfig
import zipfile
from importlib.metadata import version
from pathlib import Path

import pytest

from marimo_studio._views.create import prepare_view

from ..helpers import script_metadata
from ..live_support import MARIMO, environment, processes_of

pytestmark = [
    pytest.mark.skipif(os.name != "posix", reason="hosts are verified on POSIX"),
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
]
STUDIO = str(Path(sysconfig.get_path("scripts")) / "marimo-studio")
DEADLINE = 180.0
NOTEBOOK = (
    script_metadata(
        """\
requires-python = ">=3.10"
dependencies = ["marimo-studio"]

[tool.marimo-studio]
default = "site"
host = "server"
"""
    )
    + """
import marimo

app = marimo.App()


@app.cell
def _():
    doubled = 21 * 2
    doubled
    return (doubled,)


if __name__ == "__main__":
    app.run()
"""
)


def _older_studio_wheel(directory: Path) -> Path:
    """Build a marimo-studio 0.0.1 wheel whose CLI predates `host`, as a
    release before this one does."""
    wheel = directory / "marimo_studio-0.0.1-py3-none-any.whl"
    files = {
        "older_studio.py": (
            "import sys\n\n\ndef main():\n"
            "    print(\"Error: Unsupported [tool.marimo-studio] field 'host'\", "
            "file=sys.stderr)\n"
            "    sys.exit(3)\n"
        ),
        "marimo_studio-0.0.1.dist-info/METADATA": (
            "Metadata-Version: 2.1\nName: marimo-studio\nVersion: 0.0.1\n"
        ),
        "marimo_studio-0.0.1.dist-info/WHEEL": (
            "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\n"
            "Tag: py3-none-any\n"
        ),
        "marimo_studio-0.0.1.dist-info/entry_points.txt": (
            "[console_scripts]\nmarimo-studio = older_studio:main\n"
        ),
    }
    records = []
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, text in files.items():
            data = text.encode()
            archive.writestr(name, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest())
            records.append(f"{name},sha256={digest.rstrip(b'=').decode()},{len(data)}")
        record = "marimo_studio-0.0.1.dist-info/RECORD"
        archive.writestr(record, "\n".join([*records, f"{record},,"]) + "\n")
    return wheel


def test_a_newer_studio_names_the_older_one_a_project_declares(
    tmp_path: Path,
) -> None:
    project = tmp_path / "blog"
    project.mkdir()
    wheel = _older_studio_wheel(tmp_path)
    (project / "pyproject.toml").write_text(
        f"""\
[project]
name = "blog"
version = "0.1.0"
requires-python = ">=3.10"
dependencies = ["marimo-studio"]

[tool.uv]
package = false

[tool.uv.sources]
marimo-studio = {{ path = "{wheel}" }}
""",
        encoding="utf-8",
    )
    notebook = project / "pid.py"
    notebook.write_text(NOTEBOOK, encoding="utf-8")
    prepare_view(notebook, "site")
    notebook.write_text(NOTEBOOK, encoding="utf-8")
    subprocess.run(
        ["uv", "lock", "--offline", "--quiet"], cwd=project, check=True, timeout=60
    )
    state = tmp_path / "state"
    arguments = [
        STUDIO,
        "view",
        "export",
        "site",
        "--target",
        "pid.py",
        "--output",
        "out",
        "--marimo",
        shlex.join(MARIMO),
    ]

    declared = subprocess.run(
        arguments,
        cwd=project,
        env=environment(state),
        capture_output=True,
        text=True,
        check=False,
        timeout=DEADLINE,
    )
    invoked = subprocess.run(
        [*arguments, "--studio", "invoked"],
        cwd=project,
        env=environment(state),
        capture_output=True,
        text=True,
        check=False,
        timeout=DEADLINE,
    )

    assert declared.returncode == 3, declared.stderr
    lines = declared.stderr.splitlines()
    assert lines[0] == (
        f"marimo-studio 0.0.1 runs this command instead of the invoked "
        f"{version('marimo-studio')}, because pyproject.toml declares it with "
        f'marimo-studio = {{path = "{wheel}"}} in [tool.uv.sources].'
    )
    assert "Pass --studio invoked" in lines[1]
    assert "Error: Unsupported [tool.marimo-studio] field 'host'" in lines
    assert lines[-1].startswith(
        "marimo-studio 0.0.1, which pyproject.toml declares, reported the error"
    )
    assert invoked.returncode == 0, invoked.stderr
    assert "runs this command instead" not in invoked.stderr
    assert (project / "out" / "index.html").is_file()
    assert processes_of(state) == []
