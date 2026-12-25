"""Mark a Studio-owned generated directory for version control and backups.

A ``.gitignore`` that matches every name, itself included, makes Git skip the
directory without changes to the repository's own ignore rules. Python tools
mark their caches and virtual environments the same way.

A ``CACHEDIR.TAG`` follows the
`Cache Directory Tagging Specification <https://bford.info/cachedir/>`_.
Backup and archiving tools that honor it skip the directory's contents,
because Studio rebuilds them on demand.
"""

from __future__ import annotations

import logging
from pathlib import Path

from marimo_studio._filesystem.files import ABSENT, ConditionalWriteError, FileTree

IGNORE_FILE = ".gitignore"
IGNORE_ALL = "# marimo Studio generates this directory.\n*\n"
CACHE_DIRECTORY_TAG_FILE = "CACHEDIR.TAG"
CACHE_DIRECTORY_TAG = (
    b"Signature: 8a477f597d28d172789f06886806bc55\n"
    b"# marimo Studio recreates this directory on demand.\n"
)
_LOGGER = logging.getLogger("marimo.studio")


def ignore_generated_directory(tree: FileTree, directory: Path) -> None:
    """Add an ignore-everything ``.gitignore`` to ``directory`` when it has none."""
    path = directory / IGNORE_FILE
    if tree.stat(path) is not None:
        return
    try:
        tree.write(path, IGNORE_ALL.encode(), expect=ABSENT, mode=0o644)
    except ConditionalWriteError:
        return


def tag_cache_directory(tree: FileTree, directory: Path) -> None:
    """Add a ``CACHEDIR.TAG`` to ``directory`` when it has none.

    A directory that cannot be tagged still works, so a refused write logs a
    warning and returns.
    """
    path = directory / CACHE_DIRECTORY_TAG_FILE
    try:
        if tree.stat(path) is not None:
            return
        tree.write(path, CACHE_DIRECTORY_TAG, expect=ABSENT)
    except ConditionalWriteError:
        return
    except OSError as error:
        _LOGGER.warning(
            "Could not tag %s as a cache directory, so saved workspaces and "
            "backups include it. Check that the directory is writable: %s",
            directory,
            error,
        )
