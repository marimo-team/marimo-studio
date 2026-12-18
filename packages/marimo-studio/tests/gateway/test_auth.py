"""Which requests the host surface admits."""

from __future__ import annotations

import pytest

from marimo_studio._gateway.auth import admit, bearer_matches, host_header_ok
from marimo_studio._protocol import protocol

TOKEN = "s3cret-token"
PORT = 49152


def scope(
    *, client: str = "127.0.0.1", host: str = f"127.0.0.1:{PORT}", **headers: str
) -> dict[str, object]:
    return {
        "client": (client, 50000),
        "headers": [
            (b"host", host.encode()),
            *((name.encode(), value.encode()) for name, value in headers.items()),
        ],
    }


def test_a_loopback_request_with_the_bearer_token_is_admitted() -> None:
    assert admit(scope(authorization=f"Bearer {TOKEN}"), token=TOKEN, port=PORT) is None


@pytest.mark.parametrize("client", ["192.168.1.20", "10.0.0.1", "example.com"])
def test_a_request_from_another_machine_is_forbidden(client: str) -> None:
    refused = admit(
        scope(client=client, authorization=f"Bearer {TOKEN}"), token=TOKEN, port=PORT
    )

    assert isinstance(refused, protocol.ForbiddenProblem)


@pytest.mark.parametrize(
    "host",
    [f"evil.example:{PORT}", "127.0.0.1:2718", "127.0.0.1", f"[::1]x:{PORT}"],
)
def test_a_host_header_naming_another_address_or_port_is_forbidden(host: str) -> None:
    refused = admit(
        scope(host=host, authorization=f"Bearer {TOKEN}"), token=TOKEN, port=PORT
    )

    assert isinstance(refused, protocol.ForbiddenProblem)


@pytest.mark.parametrize("host", [f"localhost:{PORT}", f"[::1]:{PORT}"])
def test_loopback_names_are_accepted_in_the_host_header(host: str) -> None:
    assert host_header_ok(host, PORT)


@pytest.mark.parametrize(
    "headers",
    [{}, {"authorization": "Bearer wrong"}, {"cookie": f"token={TOKEN}"}],
    ids=["missing", "wrong", "cookie"],
)
def test_a_request_without_the_bearer_token_is_unauthorized(
    headers: dict[str, str],
) -> None:
    refused = admit(scope(**headers), token=TOKEN, port=PORT)

    assert isinstance(refused, protocol.UnauthorizedProblem)


def test_the_bearer_scheme_is_case_insensitive() -> None:
    assert bearer_matches(f"bearer {TOKEN}", TOKEN)


def test_a_non_ascii_credential_is_a_mismatch() -> None:
    assert not bearer_matches("Bearer t\xf6ken", TOKEN)
