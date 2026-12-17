"""What Studio reads from marimo's server application.

marimo hands each server extension its Starlette application, both under
`marimo edit` and under `marimo run`. `editor` reads whether marimo serves
its editor, from the session mode of marimo's session manager, and where,
from the `host`, `port`, and `base_url` marimo's server keeps in
`app.state`. `editor_access_token` reads the token that opens marimo's
editor routes, which marimo keeps as internal state of its session manager,
as it keeps the skew protection token its server requires on every request
that changes state. `admitted` reads the verdict of marimo's authentication
on one request, which marimo's middleware leaves in the request's scope
before Studio's middleware runs.
These functions are the only places Studio reads marimo's application state.
"""

from __future__ import annotations

import ipaddress
import secrets
from dataclasses import dataclass

from starlette.applications import Starlette
from starlette.types import Scope

_LOOPBACK_NAMES = frozenset({"localhost"})
SKEW_HEADER = "Marimo-Server-Token"


@dataclass(frozen=True)
class Editor:
    """marimo's editor on `port`, below path prefix `base`, which is empty
    or starts with `/` and ends without one.

    `host` is the address marimo listens on, or the public host its
    `--proxy` names. `headers` are those marimo's server requires on a
    request that changes state.
    """

    port: int
    base: str
    host: str = "127.0.0.1"
    headers: tuple[tuple[str, str], ...] = ()

    def path(self, below: str) -> str:
        """The path of `below`, which starts with `/`, under the prefix."""
        return f"{self.base}{below}"

    @property
    def at_loopback(self) -> bool:
        """Whether browsers reach marimo at a loopback address and at the
        root of its origin, where Studio's loopback origins are reachable
        beside it."""
        return self.base == "" and _loopback(self.host)


def editor(app: Starlette) -> Editor | None:
    """Where marimo's server serves its editor, or None when it serves none:
    under `marimo run`, and when its state names no session mode, port, or
    prefix.

    marimo's session manager keeps the mode as `mode`, a string enum whose
    editor member equals `"edit"`. Unless marimo runs without skew
    protection (`app.state.skew_protection` false), its server refuses a
    request that changes state without `Marimo-Server-Token`, whose value
    the session manager keeps as `skew_protection_token`.
    """
    manager = getattr(app.state, "session_manager", None)
    port = getattr(app.state, "port", None)
    base = getattr(app.state, "base_url", None)
    if getattr(manager, "mode", None) != "edit":
        return None
    if type(port) is not int or not isinstance(base, str):
        return None
    host = getattr(app.state, "host", None)
    return Editor(
        port,
        base.rstrip("/"),
        host if isinstance(host, str) and host else "127.0.0.1",
        _required_headers(app, manager),
    )


def _required_headers(app: Starlette, manager: object) -> tuple[tuple[str, str], ...]:
    if getattr(app.state, "skew_protection", True) is False:
        return ()
    token = getattr(manager, "skew_protection_token", None)
    return () if token is None or not str(token) else ((SKEW_HEADER, str(token)),)


def editor_access_token(app: Starlette) -> str | None:
    """The access token of marimo's editor, which opens its editor routes
    to Studio's host client, or None when marimo keeps none Studio can read.

    marimo keeps it as `app.state.session_manager.auth_token`, whose text is
    the `access_token` marimo prints in its URL. Under `--no-token`, marimo
    sets `app.state.enable_auth` false and checks no credential on its
    editor routes, so any value opens them.
    """
    if getattr(app.state, "enable_auth", True) is False:
        return secrets.token_urlsafe(32)
    manager = getattr(app.state, "session_manager", None)
    token = getattr(manager, "auth_token", None)
    if token is None:
        return None
    return str(token) or None


def admitted(scope: Scope) -> bool:
    """Whether marimo's authentication admitted the request to its editor.

    marimo's authentication middleware sets the request's `auth` to
    credentials whose scopes include `edit` for a viewer it admits to the
    editor, and to none for any other request. Under `--no-token` every
    request carries `edit`.
    """
    scopes = getattr(scope.get("auth"), "scopes", ())
    return isinstance(scopes, (list, tuple, frozenset, set)) and "edit" in scopes


def _loopback(host: str) -> bool:
    name = host.strip("[]").lower()
    if name in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False
