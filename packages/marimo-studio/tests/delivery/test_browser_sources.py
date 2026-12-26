from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import marimo_studio._delivery.pages.assets as assets_module
from marimo_studio._composition import compose_host
from marimo_studio._serving import serving
from marimo_studio._upstream.port import Launch
from marimo_studio.errors import ProtocolError

OUTPUT = "packages/marimo-studio/src/marimo_studio/_static/browser"
SOURCES = {
    "packages/protocol/src/projections.ts": b"export const site = 1;\n",
    "packages/studio/src/main.tsx": b"render();\n",
}


def write_checkout(
    root: Path,
    *,
    output: str = OUTPUT,
    record: dict[str, object] | None = None,
) -> Path:
    """Write sources and the record a browser build leaves beside its assets."""
    (root / "pnpm-workspace.yaml").write_text("packages: []\n", encoding="utf-8")
    for path, content in SOURCES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(content)
    browser = root / output
    browser.mkdir(parents=True)
    (browser / "studio.js").write_text("", encoding="utf-8")
    (browser.parent / "build-sources.json").write_text(
        json.dumps(
            record
            or {
                "schema": 1,
                "output": OUTPUT,
                "files": {
                    path: hashlib.sha256(content).hexdigest()
                    for path, content in SOURCES.items()
                },
            }
        ),
        encoding="utf-8",
    )
    return browser


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(assets_module, "browser_assets_path", lambda: tmp_path / OUTPUT)
    return tmp_path


def test_checkout_serves_assets_built_from_its_sources(checkout: Path) -> None:
    write_checkout(checkout)

    assets_module.validate_browser_sources()


def test_checkout_rejects_assets_built_from_other_sources(checkout: Path) -> None:
    write_checkout(checkout)
    (checkout / "packages/protocol/src/projections.ts").write_text(
        "export const site = 2;\n", encoding="utf-8"
    )
    (checkout / "packages/studio/src/main.tsx").unlink()

    with pytest.raises(ProtocolError) as error:
        assets_module.validate_browser_sources()

    message = str(error.value)
    assert error.value.code == "protocol-error"
    assert "packages/protocol/src/projections.ts and 1 other file" in message
    assert f"Run `pnpm build` in {checkout.resolve()}" in message


@pytest.mark.anyio
async def test_open_refuses_assets_built_from_other_sources(checkout: Path) -> None:
    write_checkout(checkout)
    (checkout / "packages/studio/src/main.tsx").write_text("render(2);\n")
    notebook = checkout / "notebook.py"
    notebook.write_text("import marimo\n", encoding="utf-8")

    with pytest.raises(ProtocolError, match=r"packages/studio/src/main\.tsx changed"):
        async with compose_host(
            notebook, Launch(("marimo-not-started",)), serve=serving
        ):
            pass


def test_crlf_checkout_matches_the_digest_of_its_lf_content(checkout: Path) -> None:
    # The browser build test pins the same digest for "a\nb\n".
    write_checkout(
        checkout,
        record={
            "schema": 1,
            "output": OUTPUT,
            "files": {
                "packages/studio/src/main.tsx": (
                    "911169ddaaf146aff539f58c26c489af3b892dff0fe283c1c264c65ae5aa59a2"
                )
            },
        },
    )
    (checkout / "packages/studio/src/main.tsx").write_bytes(b"a\r\nb\r\n")

    assets_module.validate_browser_sources()


@pytest.mark.parametrize(
    "record",
    [
        {"schema": True, "output": OUTPUT, "files": {}},
        {"schema": 1, "output": OUTPUT, "files": {"../outside.ts": "0" * 64}},
        {"schema": 1, "output": OUTPUT, "files": {"/etc/hosts": "0" * 64}},
        {"schema": 1, "output": OUTPUT, "files": {"src/main.tsx": "not-a-digest"}},
        {"schema": 1, "output": "../browser", "files": {}},
    ],
)
def test_checkout_rejects_an_invalid_source_record(
    checkout: Path, record: dict[str, object]
) -> None:
    write_checkout(checkout, record=record)

    with pytest.raises(ProtocolError) as error:
        assets_module.validate_browser_sources()

    assert str((checkout / OUTPUT).parent / "build-sources.json") in str(error.value)
    assert "pnpm build" in str(error.value)


def test_assets_without_a_source_record_are_served(checkout: Path) -> None:
    browser = write_checkout(checkout)
    (browser.parent / "build-sources.json").unlink()
    (checkout / "packages/protocol/src/projections.ts").unlink()

    assets_module.validate_browser_sources()


def test_assets_installed_outside_their_checkout_are_served(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = "lib/python3.12/site-packages/marimo_studio/_static/browser"
    write_checkout(tmp_path, output=installed)
    monkeypatch.setattr(
        assets_module, "browser_assets_path", lambda: tmp_path / installed
    )
    (tmp_path / "packages/protocol/src/projections.ts").unlink()

    assets_module.validate_browser_sources()


def test_package_copied_outside_a_workspace_is_served(checkout: Path) -> None:
    write_checkout(checkout)
    (checkout / "pnpm-workspace.yaml").unlink()
    (checkout / "packages/protocol/src/projections.ts").unlink()

    assets_module.validate_browser_sources()
