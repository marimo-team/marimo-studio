"""Show a page in the browser of the person who runs a command."""

import os
import shutil
import subprocess
import sys


def show(url: str) -> None:
    """Open `url` as marimo does, and leave a machine without a browser to its
    printed link. A process of its own opens it, so a slow browser holds up
    neither the command nor its Ctrl+C."""
    opener = shutil.which("xdg-open")
    subprocess.Popen(
        # -I keeps modules in the notebook's folder out of this Python.
        [opener, url]
        if opener is not None
        else [sys.executable, "-I", "-m", "webbrowser", url],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name == "posix",
    )
