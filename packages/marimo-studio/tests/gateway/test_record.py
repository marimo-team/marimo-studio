"""The record a script reads the gateway's address and token from."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import msgspec
import pytest

from marimo_studio._gateway.record import HostRecordFile
from marimo_studio._protocol import protocol
from marimo_studio._upstream.discovery import read_records

URL = "http://127.0.0.1:49152/api/marimo/v1"

posix = pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")


@pytest.fixture
def record(tmp_path: Path) -> HostRecordFile:
    return HostRecordFile(
        tmp_path / "state" / "hosts-v1", name="Marimo Studio", url=URL, token="t0ken"
    )


def test_a_written_record_names_this_process(record: HostRecordFile) -> None:
    record.write()

    written = msgspec.json.decode(record.path.read_bytes(), type=protocol.HostRecord)
    assert (written.name, written.url, written.token, written.process.pid) == (
        "Marimo Studio",
        URL,
        "t0ken",
        os.getpid(),
    )


@posix
def test_a_written_record_is_trusted_by_discovery(record: HostRecordFile) -> None:
    record.write()

    ((path, trusted),) = read_records(record.path.parent)
    assert (path, trusted.url, trusted.token) == (record.path, URL, "t0ken")


@posix
def test_the_record_and_its_directory_are_private(record: HostRecordFile) -> None:
    record.write()

    assert stat.S_IMODE(record.path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(record.path.stat().st_mode) == 0o600


@posix
def test_writing_tightens_an_existing_directory(record: HostRecordFile) -> None:
    record.path.parent.mkdir(parents=True, mode=0o755)

    record.write()

    assert stat.S_IMODE(record.path.parent.stat().st_mode) == 0o700


def test_the_directory_holds_only_the_complete_record(record: HostRecordFile) -> None:
    record.write()

    assert list(record.path.parent.iterdir()) == [record.path]


def test_a_failed_write_leaves_no_file(
    record: HostRecordFile, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_source: object, _target: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse)

    with pytest.raises(OSError, match="disk full"):
        record.write()

    assert list(record.path.parent.iterdir()) == []


def test_removing_withdraws_the_record(record: HostRecordFile) -> None:
    record.write()

    record.remove()
    record.remove()

    assert not record.path.exists()


def test_removing_an_unwritten_record_is_harmless(record: HostRecordFile) -> None:
    record.remove()

    assert not record.path.parent.exists()
