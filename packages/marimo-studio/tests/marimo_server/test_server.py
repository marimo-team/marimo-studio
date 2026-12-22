"""What Studio reads from marimo's server application."""

from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.authentication import AuthCredentials

from marimo_studio._marimo_server.compose import on_editor_origin
from marimo_studio._marimo_server.server import (
    Editor,
    admitted,
    editor,
    editor_access_token,
)

from .support import SessionManager, SessionMode


class AuthToken:
    """marimo's token type, whose text is the token."""

    def __init__(self, text: str) -> None:
        self._text = text

    def __str__(self) -> str:
        return self._text


def application(**state: object) -> Starlette:
    app = Starlette()
    for name, value in state.items():
        setattr(app.state, name, value)
    return app


def test_the_editor_is_at_marimos_port_below_its_prefix() -> None:
    sessions = SessionManager(SessionMode.EDIT)

    assert editor(
        application(port=2718, base_url="", session_manager=sessions)
    ) == Editor(2718, "")
    assert editor(
        application(port=2718, base_url="/notebooks/", session_manager=sessions)
    ) == Editor(2718, "/notebooks")


def test_a_server_that_runs_apps_names_no_editor() -> None:
    sessions = SessionManager(SessionMode.RUN)

    assert editor(application(port=2718, base_url="", session_manager=sessions)) is None


def test_a_server_without_a_port_or_a_session_mode_names_no_editor() -> None:
    sessions = SessionManager(SessionMode.EDIT)

    assert editor(application(base_url="", session_manager=sessions)) is None
    assert (
        editor(application(port="2718", base_url="", session_manager=sessions)) is None
    )
    assert editor(application(port=2718, base_url="")) is None
    assert editor(application(port=2718, base_url="", session_manager=object())) is None


def test_the_access_token_is_the_one_marimo_prints() -> None:
    app = application(session_manager=SessionManager(auth_token=AuthToken("Wav32Qc2")))

    assert editor_access_token(app) == "Wav32Qc2"


def test_a_missing_piece_leaves_studio_without_the_access_token() -> None:
    assert editor_access_token(application()) is None
    assert editor_access_token(application(session_manager=object())) is None
    assert editor_access_token(application(session_manager=SessionManager())) is None
    assert (
        editor_access_token(
            application(session_manager=SessionManager(auth_token=AuthToken("")))
        )
        is None
    )


def test_the_editor_names_marimos_address_and_the_header_it_requires() -> None:
    sessions = SessionManager(SessionMode.EDIT)
    sessions.skew_protection_token = "skew-1"
    state = {"port": 2718, "base_url": "/proxy/abc", "host": "0.0.0.0"}

    protected = editor(application(**state, session_manager=sessions))
    unprotected = editor(
        application(**state, session_manager=sessions, skew_protection=False)
    )

    assert protected == Editor(
        2718, "/proxy/abc", "0.0.0.0", (("Marimo-Server-Token", "skew-1"),)
    )
    assert unprotected == Editor(2718, "/proxy/abc", "0.0.0.0")


@pytest.mark.parametrize(
    ("host", "base", "at_loopback"),
    [
        ("127.0.0.1", "", True),
        ("localhost", "", True),
        ("::1", "", False),
        ("127.0.0.2", "", False),
        ("127.0.0.1", "/notebooks", False),
        ("0.0.0.0", "", False),
        ("notebooks.example.com", "", False),
    ],
)
def test_studio_keeps_loopback_origins_where_its_dock_can_link_them(
    host: str, base: str, at_loopback: bool
) -> None:
    address = Editor(2718, base, host)

    assert on_editor_origin(address, "") is not at_loopback
    assert on_editor_origin(address, "editor") is True
    assert on_editor_origin(address, "loopback") is False


def test_without_a_token_marimo_opens_its_editor_routes_to_any_credential() -> None:
    app = application(
        enable_auth=False,
        session_manager=SessionManager(auth_token=AuthToken("")),
    )

    first, second = editor_access_token(app), editor_access_token(app)

    assert first and second


def test_a_request_marimo_admitted_to_its_editor_is_admitted() -> None:
    assert admitted({"type": "http", "auth": AuthCredentials(["read", "edit"])})
    assert not admitted({"type": "http", "auth": AuthCredentials(["read"])})
    assert not admitted({"type": "http", "auth": AuthCredentials()})
    assert not admitted({"type": "http"})
