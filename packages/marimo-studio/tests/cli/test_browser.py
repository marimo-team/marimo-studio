"""`open` and `serve` show a page without waiting for the browser."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from marimo_studio._cli.browser import show

pytestmark = pytest.mark.skipif(os.name != "posix", reason="BROWSER runs a script")


def test_a_slow_browser_holds_up_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened, closed, ended = (tmp_path / name for name in ("opened", "closed", "ended"))
    browser = tmp_path / "browser"
    browser.write_text(
        f'#!/bin/sh\nps -o pgid= -p $$ > {opened}.new\necho "$1" >> {opened}.new\n'
        f"mv {opened}.new {opened}\n"
        f"for _ in $(seq 100); do [ -e {closed} ] && exit; sleep 0.1; done\n"
        f"touch {ended}\n",
        encoding="utf-8",
    )
    browser.chmod(0o755)
    monkeypatch.setenv("BROWSER", str(browser))
    # A module of this name in the notebook's folder stays unread.
    (tmp_path / "webbrowser.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    try:
        show("http://127.0.0.1:1000/#key=a")
        assert not ended.exists()
        deadline = time.monotonic() + 20
        while not opened.exists():
            assert time.monotonic() < deadline
            time.sleep(0.02)
        group, url = opened.read_text(encoding="utf-8").splitlines()
    finally:
        closed.touch()

    assert url == "http://127.0.0.1:1000/#key=a"
    # The terminal sends Ctrl+C to the command's group alone.
    assert int(group) != os.getpgrp()
