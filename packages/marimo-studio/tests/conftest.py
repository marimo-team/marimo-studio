from __future__ import annotations

import ctypes
import errno
import os
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

# Rewrite assertions in the contract kits so failures display compared values.
pytest.register_assert_rewrite(
    f"{__package__}.upstream.support",
    f"{__package__}.capabilities.values_support",
    f"{__package__}.capabilities.widgets_support",
)

import marimo_studio._delivery.pages.assets as assets_module  # noqa: E402
import marimo_studio._filesystem._publish as publish  # noqa: E402

from .helpers import notebook_source  # noqa: E402

# `node scripts/package.ts` runs the distribution tests against built archives.
collect_ignore = ["distribution"]

_PROVIDER_CACHE = pytest.StashKey[tuple[tempfile.TemporaryDirectory[str], str | None]]()


def pytest_configure(config: pytest.Config) -> None:
    """Keep browsers closed, and give the whole run one provider cache in
    ``MARIMO_STUDIO_CACHE_DIR``.

    pytest-xdist workers, provider worker processes, and CLI children inherit
    the environment, so every test reuses the dependencies the first inspection
    or build downloads, and the developer's user cache stays untouched. The
    cache sits directly in the system temporary directory, because Deno's
    package paths beneath pytest's deeper base directory exceed Windows' path
    limit.
    """
    if hasattr(config, "workerinput"):
        return
    directory = tempfile.TemporaryDirectory(
        prefix="studio-cache-", ignore_cleanup_errors=True
    )
    config.stash[_PROVIDER_CACHE] = (
        directory,
        os.environ.get("MARIMO_STUDIO_CACHE_DIR"),
    )
    os.environ["MARIMO_STUDIO_CACHE_DIR"] = directory.name
    # `open` and `serve` show the browser, also from a child process.
    os.environ["BROWSER"] = "true"


def pytest_unconfigure(config: pytest.Config) -> None:
    owned = config.stash.get(_PROVIDER_CACHE, None)
    if owned is None:
        return
    directory, previous = owned
    if previous is None:
        os.environ.pop("MARIMO_STUDIO_CACHE_DIR", None)
    else:
        os.environ["MARIMO_STUDIO_CACHE_DIR"] = previous
    directory.cleanup()


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Run every Deno test on one xdist worker, in place of any other group.

    The run starts with an empty provider cache, and Deno processes that
    download the same npm packages at once fail on the registry's answers.
    One worker downloads each package once, and later tests reuse the cache.
    xdist names an item's group from all of its `xdist_group` marks, so this
    one replaces the item's own.
    """
    for item in items:
        if item.get_closest_marker("deno") is None:
            continue
        item.own_markers[:] = [
            mark for mark in item.own_markers if mark.name != "xdist_group"
        ]
        item.add_marker(pytest.mark.xdist_group("deno"))


def _reject_exclusive_flag(*_args: object) -> int:
    ctypes.set_errno(errno.EINVAL)
    return -1


def _reject_hard_link(*_args: object, **_kwargs: object) -> None:
    raise OSError(errno.EIO, "hard links unavailable")


@pytest.fixture(
    params=[
        "native",
        pytest.param(
            "nfs",
            marks=pytest.mark.skipif(
                os.name == "nt", reason="Windows renames refuse existing paths"
            ),
        ),
        pytest.param(
            "object-storage",
            marks=pytest.mark.skipif(
                os.name == "nt", reason="Windows renames refuse existing paths"
            ),
        ),
    ]
)
def filesystem_shape(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> str:
    """Run a test on each filesystem shape that Studio supports.

    NFS, FUSE, WSL drive mounts, and gVisor host mounts reject
    RENAME_NOREPLACE with EINVAL. Object-storage FUSE mounts also refuse hard
    links, here with EIO as rclone reports it.
    """
    shape = str(request.param)
    if shape != "native":
        monkeypatch.setattr(
            publish,
            "_native_exclusive_rename",
            lambda: (_reject_exclusive_flag, 1),
        )
    if shape == "object-storage":
        monkeypatch.setattr(publish.os, "link", _reject_hard_link)
    return shape


@pytest.fixture(autouse=True)
def without_cache_prefix() -> Iterator[None]:
    """Keep generated view state beside each test notebook.

    A developer's ``PYTHONPYCACHEPREFIX`` or ``MARIMO_STUDIO_STATE_DIR`` would
    otherwise move it, in the test process and in every child process.
    """
    with pytest.MonkeyPatch.context() as environment:
        environment.setattr(sys, "pycache_prefix", None)
        environment.delenv("PYTHONPYCACHEPREFIX", raising=False)
        environment.delenv("MARIMO_STUDIO_STATE_DIR", raising=False)
        yield


@pytest.fixture(autouse=True, scope="session")
def browser_assets(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Path]:
    assets = tmp_path_factory.mktemp("runtime-assets")
    for name in assets_module.BROWSER_ASSETS:
        (assets / name).parent.mkdir(parents=True, exist_ok=True)
        (assets / name).write_text("", encoding="utf-8")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(assets_module, "browser_assets_path", lambda: assets)
    yield assets
    monkeypatch.undo()


@pytest.fixture
def notebook_path(tmp_path: Path) -> Path:
    path = tmp_path / "analysis.py"
    path.write_text(
        notebook_source(tmp_path / "cell-executed"),
        encoding="utf-8",
    )
    return path
