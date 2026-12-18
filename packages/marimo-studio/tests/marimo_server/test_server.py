"""What Studio reads from marimo's server application."""

from __future__ import annotations

from starlette.applications import Starlette

from marimo_studio._marimo_server.server import (
    Editor,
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
