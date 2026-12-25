"""A site's configured hosts resolve their tokens and addresses before any
page opens, and each failure names the host and its fix."""

from __future__ import annotations

from pathlib import Path

import pytest

from marimo_studio import _composition
from marimo_studio._workspace.site import load_site
from marimo_studio.errors import ConfigurationError

pytestmark = pytest.mark.anyio


def site_with(tmp_path: Path, host: str) -> Path:
    root = tmp_path / "site"
    page = root / "views" / "results"
    page.mkdir(parents=True)
    (page / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\n'
        "[sources.lab]\ncapabilities = []\n"
    )
    (page / "index.html").write_text("<html><body></body></html>")
    (root / "studio.toml").write_text(
        'title = "Lab"\ndefault = "results"\n'
        '[sources.lab]\nhost = "hub"\nnotebook_id = "p:n"\n'
        '[pages.results]\ntitle = "Results"\n'
        f"[hosts.hub]\n{host}"
    )
    return root


async def test_a_token_comes_from_the_named_variable(tmp_path: Path) -> None:
    site = load_site(
        site_with(
            tmp_path,
            'url = "http://127.0.0.1:9/hub/api/host/v1"\ntoken_env = "HUB_TOKEN"\n',
        )
    )

    (host,) = await _composition.configured_hosts(
        site.hosts, {"HUB_TOKEN": " secret\n"}
    )

    assert (host.id, host.url, host.token) == (
        "hub",
        "http://127.0.0.1:9/hub/api/host/v1",
        "secret",
    )
    assert "secret" not in repr(host)


async def test_a_missing_variable_names_it(tmp_path: Path) -> None:
    site = load_site(
        site_with(tmp_path, 'url = "http://127.0.0.1:9/api"\ntoken_env = "HUB_TOKEN"\n')
    )

    with pytest.raises(ConfigurationError, match=r"Set HUB_TOKEN .* host 'hub'"):
        await _composition.configured_hosts(site.hosts, {})


async def test_a_token_file_is_read_when_studio_connects(tmp_path: Path) -> None:
    token = tmp_path / "hub-token"
    site = load_site(
        site_with(tmp_path, f'url = "http://127.0.0.1:9/api"\ntoken_file = "{token}"\n')
    )
    with pytest.raises(ConfigurationError, match="Could not read the token"):
        await _composition.configured_hosts(site.hosts, {})

    token.write_text("from-file\n")
    (host,) = await _composition.configured_hosts(site.hosts, {})

    assert host.token == "from-file"


async def test_a_host_on_another_machine_is_reached_over_https(
    tmp_path: Path,
) -> None:
    url = "https://hub.example.com/api/host/v1"
    site = load_site(site_with(tmp_path, f'url = "{url}"\ntoken_env = "HUB_TOKEN"\n'))

    (host,) = await _composition.configured_hosts(site.hosts, {"HUB_TOKEN": "t"})

    assert host.url == url
    async with host.connect() as connection:
        assert connection.client.api_url == url


async def test_a_token_is_never_sent_to_another_machine_in_cleartext(
    tmp_path: Path,
) -> None:
    site = load_site(
        site_with(
            tmp_path,
            'url = "http://hub.example.com/api/host/v1"\ntoken_env = "HUB_TOKEN"\n',
        )
    )

    with pytest.raises(ConfigurationError) as refused:
        await _composition.configured_hosts(site.hosts, {"HUB_TOKEN": "t"})

    message = str(refused.value)
    assert "host 'hub' at http://hub.example.com/api/host/v1" in message
    assert "must use https" in message


async def test_an_address_the_host_client_refuses_names_the_host(
    tmp_path: Path,
) -> None:
    site = load_site(
        site_with(tmp_path, 'url = "ftp://hub.example/api"\ntoken_env = "HUB_TOKEN"\n')
    )

    with pytest.raises(ConfigurationError) as refused:
        await _composition.configured_hosts(site.hosts, {"HUB_TOKEN": "t"})

    message = str(refused.value)
    assert "host 'hub' at ftp://hub.example/api" in message
    assert "refused to contact" in message
    assert "[hosts.hub]" in refused.value.public_hint
    assert "t" not in message.split()
