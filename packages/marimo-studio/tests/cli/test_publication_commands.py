from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from marimo_studio._cli.main import cli
from marimo_studio._views.create import prepare_view
from marimo_studio.authoring import open_workspace
from marimo_studio.errors import (
    ConfigurationError,
    SourceConflictError,
    ViewNotFoundError,
    ViewProjectError,
)


def test_cli_coordinates_filesystem_edits_with_saved_workspace_api(
    notebook_path: Path,
) -> None:
    setup = prepare_view(notebook_path)
    runner = CliRunner()

    view = open_workspace(notebook_path).view("dashboard")
    first = asyncio.run(view.build())
    held = runner.invoke(
        cli,
        [
            "view",
            "hold",
            "dashboard",
            "--target",
            str(notebook_path),
            "--owner",
            "filesystem-editor",
            "--json",
        ],
    )
    assert held.exit_code == 0, held.output
    token = json.loads(held.stdout)["token"]

    async def edit() -> None:
        original = await view.read("index.html")
        path = setup.root / "index.html"
        path.write_text(
            original.content.replace("<title>", "<title>Revised "), encoding="utf-8"
        )
        current = await view.read("index.html")
        with pytest.raises(SourceConflictError):
            await view.write(
                "index.html", original.content, expected_revision=original.revision
            )
        with pytest.raises(ViewProjectError):
            await view.build()
        inspected = await view.inspect()
        assert inspected.build is not None
        assert inspected.build.revision == first.revision
        await view.release_publication(token)
        updated = await view.build()
        assert updated.revision != first.revision
        await view.write(
            "index.html", original.content, expected_revision=current.revision
        )
        restored = await view.build()
        assert restored.revision == first.revision

    asyncio.run(edit())


def test_cli_release_rejects_another_editors_token(notebook_path: Path) -> None:
    prepare_view(notebook_path)
    view = open_workspace(notebook_path).view("dashboard")
    hold = asyncio.run(view.hold_publication(owner="author"))
    runner = CliRunner()
    rejected = runner.invoke(
        cli,
        [
            "view",
            "release",
            "dashboard",
            "--target",
            str(notebook_path),
            "--token",
            "unrelated",
        ],
    )
    assert isinstance(rejected.exception, ConfigurationError)
    released = runner.invoke(
        cli,
        [
            "view",
            "release",
            "dashboard",
            "--target",
            str(notebook_path),
            "--token",
            hold.token,
            "--json",
        ],
    )
    assert released.exit_code == 0, released.output
    assert json.loads(released.stdout)["hold"]["status"] == "released"


@pytest.mark.parametrize("invalid_view", ["dashboard", "other"])
def test_publication_coordination_survives_incomplete_view_manifests(
    notebook_path: Path,
    invalid_view: str,
) -> None:
    setup = prepare_view(notebook_path)
    prepare_view(notebook_path, "other")
    view = open_workspace(notebook_path).view("dashboard")
    hold = asyncio.run(view.hold_publication(owner="source editor"))
    manifest = setup.root.parent / invalid_view / "view.toml"
    manifest.write_text("provider = [", encoding="utf-8")

    if invalid_view == "dashboard":
        repair = open_workspace(notebook_path).view("dashboard")
        inspected = asyncio.run(repair.inspect())
        assert inspected.publication_hold == hold

    released = asyncio.run(view.release_publication(hold.token))
    assert released is not None
    assert released.status == "released"
    retry = asyncio.run(view.hold_publication(owner="repair editor"))
    result = CliRunner().invoke(
        cli,
        [
            "view",
            "release",
            "dashboard",
            "--target",
            str(notebook_path),
            "--token",
            retry.token,
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["hold"]["status"] == "released"
    assert manifest.read_text(encoding="utf-8") == "provider = ["


def test_absent_view_handle_cannot_hold_a_later_view(notebook_path: Path) -> None:
    prepare_view(notebook_path)
    absent = open_workspace(notebook_path).view("later")
    prepare_view(notebook_path, "later")

    with pytest.raises(ViewNotFoundError):
        asyncio.run(absent.hold_publication(owner="stale editor"))
    with pytest.raises(ViewNotFoundError):
        asyncio.run(absent.release_publication("token"))


def test_a_maximum_length_view_name_builds_and_holds_publication(
    notebook_path: Path,
) -> None:
    view_name = "v" * 238
    prepare_view(notebook_path, view_name)

    built = _invoke(notebook_path, "build", view_name)
    held = _invoke(notebook_path, "hold", view_name, "--owner", "editor", "--json")
    released = _invoke(
        notebook_path, "release", view_name, "--token", json.loads(held.stdout)["token"]
    )

    assert built.exit_code == 0, built.output
    assert held.exit_code == 0, held.output
    assert released.exit_code == 0, released.output


def _invoke(notebook: Path, *args: str):
    return CliRunner().invoke(cli, ["view", *args, "--target", str(notebook)])


def test_cli_hold_reports_a_missing_view(notebook_path: Path) -> None:
    prepare_view(notebook_path)

    result = _invoke(notebook_path, "hold", "dashbaord", "--owner", "editor")

    assert isinstance(result.exception, ViewNotFoundError)
    assert "dashbaord" in str(result.exception)


@pytest.mark.parametrize(
    "owner",
    ("", " ", "x" * 257),
    ids=("empty", "blank", "too-long"),
)
def test_cli_hold_rejects_an_unusable_owner(notebook_path: Path, owner: str) -> None:
    prepare_view(notebook_path)

    result = _invoke(notebook_path, "hold", "dashboard", "--owner", owner)

    assert result.exit_code == 2
    assert "--owner" in result.output


@pytest.mark.parametrize("ttl", ("nan", "0"), ids=("non-finite", "zero"))
def test_cli_hold_rejects_an_unusable_ttl(notebook_path: Path, ttl: str) -> None:
    prepare_view(notebook_path)

    result = _invoke(
        notebook_path, "hold", "dashboard", "--owner", "editor", "--ttl", ttl
    )

    assert result.exit_code == 2
    assert "--ttl" in result.output


def test_cli_release_without_a_hold_says_nothing_was_held(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)

    result = _invoke(notebook_path, "release", "dashboard", "--token", "unknown")

    assert result.exit_code == 0, result.output
    assert result.stdout == "View dashboard has no publication hold to release\n"
