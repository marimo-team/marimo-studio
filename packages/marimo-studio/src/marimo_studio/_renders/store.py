"""`Bundles`: rendered files on disk, stored once by content.

A render writes its bundle into a pending directory, and `keep` moves it to
`<root>/<bundle id>`, or discards it when identical files are stored
already. A bundle answers only for the views that rendered it. `recall`
finds the bundle that an earlier render made from the same inputs, so a
page that reloads shows its files again without running the provider.

The store keeps at most `max_bytes` of files. Past that, `keep` removes the
least recently used bundles that no current render record names.
"""

from __future__ import annotations

import secrets
import shutil
import threading
from collections import OrderedDict
from collections.abc import Collection, Hashable
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from marimo_studio._filesystem.files import FileTree
from marimo_studio._views.renders import RenderBundle

MAX_BYTES = 2 * 1024 * 1024 * 1024
"""Bytes of rendered files the store keeps."""

RESULTS = 4_096
"""Input sets remembered with the bundle they rendered. Many input sets
render identical files, so this bounds the map apart from the byte budget."""


@dataclass(frozen=True)
class StoredFile:
    """An open rendered file with its media type and content digest."""

    stream: BinaryIO
    media_type: str
    sha256: str
    size: int


@dataclass
class _Stored:
    bundle: RenderBundle
    views: set[str] = field(default_factory=set)


class Bundles:
    """Bundles beneath `root`, which the store owns and removes in `clear`.

    Safe for calls from the event loop and from render threads.
    """

    def __init__(self, root: Path, *, max_bytes: int = MAX_BYTES) -> None:
        self._root = root
        self._max_bytes = max_bytes
        self._lock = threading.Lock()
        self._bytes = 0
        self._stored: OrderedDict[str, _Stored] = OrderedDict()
        self._results: OrderedDict[Hashable, RenderBundle] = OrderedDict()

    def pending(self) -> Path:
        """A fresh path, not yet created, for one render to write a bundle to."""
        return self._root / f".pending-{secrets.token_hex(16)}"

    def keep(
        self, view: str, key: Hashable, bundle: RenderBundle, held: Collection[str]
    ) -> RenderBundle:
        """Store `bundle`, which `view` rendered from the inputs `key` names,
        and return it as stored, with its own warnings. Bundles named in
        `held` stay past the byte budget."""
        discard: Path | None = bundle.root
        evicted: list[Path] = []
        with self._lock:
            stored = self._stored.get(bundle.id)
            if stored is None:
                root = self._root / bundle.id
                bundle.root.rename(root)
                discard = None
                stored = _Stored(replace(bundle, root=root, warnings=()))
                self._stored[bundle.id] = stored
                self._bytes += bundle.size
            self._stored.move_to_end(bundle.id)
            stored.views.add(view)
            kept = replace(stored.bundle, warnings=bundle.warnings)
            self._results[key] = kept
            self._results.move_to_end(key)
            while len(self._results) > RESULTS:
                self._results.popitem(last=False)
            evicted = self._evict_locked({*held, bundle.id})
        if discard is not None:
            shutil.rmtree(discard, ignore_errors=True)
        for path in evicted:
            shutil.rmtree(path, ignore_errors=True)
        return kept

    def recall(self, key: Hashable) -> RenderBundle | None:
        """The bundle stored for the inputs `key` names, or None."""
        with self._lock:
            kept = self._results.get(key)
            if kept is None or kept.id not in self._stored:
                return None
            self._results.move_to_end(key)
            self._stored.move_to_end(kept.id)
            return kept

    def open_file(
        self, view: str, bundle_id: str, path: PurePosixPath
    ) -> StoredFile | None:
        """Open a file of a bundle `view` rendered. The caller closes it."""
        with self._lock:
            stored = self._stored.get(bundle_id)
            if stored is None or view not in stored.views:
                return None
            item = stored.bundle.file(path)
            if item is None:
                return None
            root = stored.bundle.root
            try:
                stream = FileTree(root).open(root.joinpath(*item.path.parts))
            except FileNotFoundError:
                return None
            self._stored.move_to_end(bundle_id)
            return StoredFile(stream, item.media_type, item.sha256, item.size)

    def clear(self) -> None:
        """Forget every bundle and remove the store's directory."""
        with self._lock:
            self._stored.clear()
            self._results.clear()
            self._bytes = 0
        shutil.rmtree(self._root, ignore_errors=True)

    def _evict_locked(self, held: Collection[str]) -> list[Path]:
        """Detach least recently used bundles past the budget. Each moves
        aside under the lock, so a render of identical files stores a fresh
        copy while the old one is removed."""
        evicted: list[Path] = []
        for bundle_id in list(self._stored):
            if self._bytes <= self._max_bytes:
                break
            if bundle_id in held:
                continue
            stored = self._stored.pop(bundle_id)
            self._bytes -= stored.bundle.size
            aside = stored.bundle.root.with_name(f".evicted-{secrets.token_hex(16)}")
            stored.bundle.root.rename(aside)
            evicted.append(aside)
        return evicted
