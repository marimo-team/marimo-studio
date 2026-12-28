"""Check the built wheel and source distribution against the checkout."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from email.message import Message
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
from tarfile import TarFile
from tarfile import open as open_tar
from zipfile import ZipFile

import pytest
from metadata import REPOSITORY, declared_project, verify_metadata

_PACKAGE = REPOSITORY / "packages" / "marimo-studio"
_BROWSER = PurePosixPath("marimo_studio/_static/browser")
_BUILTIN_PROVIDERS = PurePosixPath("marimo_studio/_providers/builtin")


@dataclass(frozen=True)
class _Archive:
    path: Path
    names: list[str]
    read: Callable[[str], bytes]
    metadata: Message
    license_root: str
    package_root: str


def _wheel(path: Path, archive: ZipFile) -> _Archive:
    names = [name for name in archive.namelist() if not name.endswith("/")]
    metadata = next(name for name in names if name.endswith(".dist-info/METADATA"))
    return _Archive(
        path=path,
        names=names,
        read=archive.read,
        metadata=BytesParser().parsebytes(archive.read(metadata)),
        license_root=f"{metadata.removesuffix('METADATA')}licenses/",
        package_root="",
    )


def _sdist(path: Path, archive: TarFile) -> _Archive:
    members = {item.name: item for item in archive.getmembers() if item.isfile()}

    def read(name: str) -> bytes:
        stream = archive.extractfile(members[name])
        assert stream is not None, name
        return stream.read()

    root = next(iter(members)).split("/", 1)[0]
    return _Archive(
        path=path,
        names=list(members),
        read=read,
        metadata=BytesParser().parsebytes(read(f"{root}/PKG-INFO")),
        license_root=f"{root}/",
        package_root=f"{root}/src/",
    )


@pytest.fixture(params=["wheel", "sdist"])
def archive(request: pytest.FixtureRequest, dist: Path) -> Iterator[_Archive]:
    if request.param == "wheel":
        [path] = dist.glob("marimo_studio-*.whl")
        with ZipFile(path) as wheel:
            yield _wheel(path, wheel)
        return
    [path] = dist.glob("marimo_studio-*.tar.gz")
    with open_tar(path, "r:gz") as sdist:
        yield _sdist(path, sdist)


def test_archive_paths_are_unique(archive: _Archive) -> None:
    assert len(archive.names) == len(set(archive.names))


def test_archive_metadata_matches_the_pyproject(archive: _Archive) -> None:
    verify_metadata(archive.metadata, declared_project(), archive.path)


def test_archive_licenses_match_the_checkout(archive: _Archive) -> None:
    for name in declared_project()["license-files"]:
        packaged = archive.read(f"{archive.license_root}{name}")
        assert packaged == (_PACKAGE / name).read_bytes(), name


def test_archive_agent_plugin_matches_the_checkout(archive: _Archive) -> None:
    selected = [name for name in archive.names if ".agent-plugin/" in name]
    packaged = {
        name.split(".agent-plugin/", 1)[1]: archive.read(name) for name in selected
    }
    sources = [
        REPOSITORY / "plugin.json",
        *(
            path
            for path in sorted((REPOSITORY / "skills" / "marimo-studio").rglob("*"))
            if path.is_file()
        ),
    ]
    expected = {
        source.relative_to(REPOSITORY).as_posix(): source.read_bytes()
        for source in sources
    }
    assert len(packaged) == len(selected)
    assert sorted(packaged) == sorted(expected)
    assert [name for name in expected if packaged[name] != expected[name]] == []


def test_archive_ships_the_coin_lab_example(archive: _Archive) -> None:
    example = REPOSITORY / "examples/multi-notebook"
    prefix = f"{archive.package_root}marimo_studio/_static/coin-lab/"
    packaged = {
        name.removeprefix(prefix).removesuffix(".in"): archive.read(name)
        for name in archive.names
        if name.startswith(prefix)
    }
    expected = {
        path.relative_to(example).as_posix(): path.read_bytes()
        for pattern in (
            "*.py",
            "studio.toml",
            "views/*/index.html",
            "views/*/style.css",
            "views/*/view.toml",
            "views/*/states.*.yaml",
        )
        for path in example.glob(pattern)
    }
    assert packaged == expected


def test_archive_ships_builtin_provider_resources(archive: _Archive) -> None:
    source_root = _PACKAGE / "src"
    providers = source_root / _BUILTIN_PROVIDERS
    patterns = (
        "*/starters/*/icon.svg",
        "*/starters/*/preview.webp",
        "*/starters/*/files/**/*",
        "*/analyzer.ts",
        "*/analyzers/**/*.ts",
        "quarto/_extension/**/*",
        "quarto/marimo-hosts.lua",
        "typst/_compile.py",
    )
    present = set(archive.names)
    for pattern in patterns:
        sources = sorted(
            path
            for path in providers.glob(pattern)
            if path.is_file() and "__pycache__" not in path.parts
        )
        assert sources, pattern
        for source in sources:
            name = f"{archive.package_root}{source.relative_to(source_root).as_posix()}"
            assert name in present, name
            assert archive.read(name) == source.read_bytes(), name


def test_archive_ships_every_file_its_browser_manifests_name(archive: _Archive) -> None:
    present = set(archive.names)
    for directory, manifest in (
        (_BROWSER, "runtime-manifest.json"),
        (_BROWSER, "studio-manifest.json"),
        (_BROWSER, "dock-manifest.json"),
        (_BROWSER / "renderer", "manifest.json"),
    ):
        root = f"{archive.package_root}{directory}"
        chunks = json.loads(archive.read(f"{root}/{manifest}"))
        named = {
            f"{root}/{file}"
            for chunk in chunks.values()
            for file in (chunk["file"], *chunk.get("css", ()), *chunk.get("assets", ()))
        }
        assert sorted(named - present) == []
    assert f"{archive.package_root}{_BROWSER}/runtime.d.ts" in present
