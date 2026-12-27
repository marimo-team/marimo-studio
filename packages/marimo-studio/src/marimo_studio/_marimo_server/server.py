"""What Studio reads from marimo's server application.

marimo hands each server extension its Starlette application, both under
`marimo edit` and under `marimo run`. `editor` reads whether marimo serves
its editor, from the session mode of marimo's session manager, and where,
from the `port` and `base_url` marimo's server keeps in `app.state`.
`editor_access_token` reads the token that opens marimo's editor routes,
which marimo keeps as internal state of its session manager. These two
functions are the only places Studio reads marimo's application state.
"""

from __future__ import annotations

from dataclasses import dataclass

from starlette.applications import Starlette


@dataclass(frozen=True)
class Editor:
    """marimo's editor on loopback `port`, below path prefix `base`, which
    is empty or starts with `/` and ends without one."""

    port: int
    base: str

    def path(self, below: str) -> str:
        """The path of `below`, which starts with `/`, under the prefix."""
        return f"{self.base}{below}"


def editor(app: Starlette) -> Editor | None:
    """Where marimo's server serves its editor, or None when it serves none:
    under `marimo run`, and when its state names no session mode, port, or
    prefix.

    marimo's session manager keeps the mode as `mode`, a string enum whose
    editor member equals `"edit"`.
    """
    manager = getattr(app.state, "session_manager", None)
    port = getattr(app.state, "port", None)
    base = getattr(app.state, "base_url", None)
    if getattr(manager, "mode", None) != "edit":
        return None
    if type(port) is not int or not isinstance(base, str):
        return None
    return Editor(port, base.rstrip("/"))


def editor_access_token(app: Starlette) -> str | None:
    """The access token of marimo's editor, which opens its editor routes
    to Studio's host client, or None when marimo keeps none Studio can read.

    marimo keeps it as `app.state.session_manager.auth_token`, whose text is
    the `access_token` marimo prints in its URL.
    """
    manager = getattr(app.state, "session_manager", None)
    token = getattr(manager, "auth_token", None)
    if token is None:
        return None
    return str(token) or None
