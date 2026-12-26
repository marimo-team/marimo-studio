"""Attaching to a notebook finds the host that runs it or starts one, and
Studio runs cells only on a host it started."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio
import pytest
from marimo_export.host import HostRecord

from marimo_studio import _attach, _composition
from marimo_studio._attach import attach
from marimo_studio._composition import (
    compose_host,
    create_notebook_runner,
    starts_notebook,
)
from marimo_studio._gateway.startup import Ran
from marimo_studio._host.keys import RequestKey
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving
from marimo_studio._upstream.discovery import Locator
from marimo_studio._upstream.port import (
    Launch,
    PrivateCopy,
    UpstreamHost,
)
from marimo_studio.errors import ConfigurationError

from .live_support import SMALL
from .upstream.support import FakeHost
from .upstream.test_discovery import record_data, write

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(os.name != "posix", reason="records are private files on POSIX"),
]


class Host(FakeHost):
    """A `FakeHost` that serves the notebook and counts the runs it accepted."""

    def __init__(self, notebook: Path) -> None:
        super().__init__(notebook.parent)
        self.notebook_id = self.add_notebook(notebook.name, ("answer",))
        self.script_cell(self.notebook_id, "answer")
        self.runs = 0

    async def run(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.RunRequest,
        key: RequestKey,
    ) -> protocol.Run:
        self.runs += 1
        return await super().run(notebook_id, request, key)

    async def ran(self) -> None:
        """Give the notebook results, as its author does."""
        await self.start_runtime(
            self.notebook_id, protocol.StartRuntimeRequest(), RequestKey("start")
        )
        await super().run(
            self.notebook_id,
            protocol.RunRequest(
                cells=(protocol.RequestedCell(id=protocol.CellId("cell-answer")),)
            ),
            RequestKey("author"),
        )


class Machine:
    """The marimo hosts of one machine. `running` holds each discovered host
    by record ID, and `started` each host Studio started and its copy, where
    the notebook's cell ends in `outcome`."""

    def __init__(self, notebook: Path) -> None:
        self.notebook = notebook
        self.launch = Launch(
            ("marimo",), environment={"XDG_STATE_HOME": str(notebook.parent / "state")}
        )
        self.running: dict[str, Host] = {}
        self.started: list[tuple[Host, PrivateCopy | None]] = []
        self.launches: list[Launch] = []
        self.outcome: protocol.ExecutionOutcome | None = None

    def runs(self, name: str) -> Host:
        """Start a host outside Studio, whose record has the ID `name`."""
        self.record(name)
        self.running[name] = Host(self.notebook)
        return self.running[name]

    def record(self, name: str) -> None:
        write(
            self.notebook.parent / "state" / "marimo" / "hosts-v1",
            f"{name}.json",
            record_data(),
        )

    def connect(self, record: HostRecord) -> UpstreamHost:
        return self.running[record.id].connection()

    @asynccontextmanager
    async def start(
        self,
        notebook: Path,
        launch: Launch,
        *,
        private: PrivateCopy | None,
        **_options: object,
    ) -> AsyncGenerator[tuple[UpstreamHost, tuple[protocol.NotebookId, ...]]]:
        host = Host(self.notebook)
        host.script_cell(host.notebook_id, "answer", outcome=self.outcome)
        async with host:
            self.started.append((host, private))
            self.launches.append(launch)
            yield host, (host.notebook_id,)


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Machine:
    notebook = tmp_path / "small.py"
    notebook.write_text(SMALL, encoding="utf-8")
    machine = Machine(notebook)
    monkeypatch.setattr(_attach, "start_upstream", machine.start)

    class Connecting(Locator):
        def __init__(self, *arguments: Any, **options: Any) -> None:
            super().__init__(*arguments, connect=machine.connect, **options)

    monkeypatch.setattr(_attach, "Locator", Connecting)
    monkeypatch.setattr(_composition, "Locator", Connecting)
    return machine


async def test_a_file_attaches_to_the_host_that_runs_it(machine: Machine) -> None:
    host = machine.runs("a")

    async with attach(machine.notebook, machine.launch) as attachment:
        assert not attachment.started
        assert attachment.reference == NotebookRef(host.notebook_id)
        assert attachment.notebook == host.notebook_id

    assert machine.started == []


async def test_a_file_no_host_runs_starts_one(machine: Machine) -> None:
    async with attach(machine.notebook, machine.launch) as attachment:
        ((host, private),) = machine.started
        assert (attachment.host, attachment.started) == (host, True)
        assert attachment.notebook == host.notebook_id

    assert private is None


async def test_a_folder_gets_a_host_of_its_own_and_no_notebook(
    machine: Machine,
) -> None:
    machine.runs("a")

    async with attach(machine.notebook.parent, machine.launch) as attachment:
        assert (attachment.started, attachment.notebook) == (True, None)


async def test_a_private_copy_leaves_the_running_host_alone(machine: Machine) -> None:
    host = machine.runs("a")
    private = PrivateCopy()

    async with attach(machine.notebook, machine.launch, private=private) as attachment:
        assert attachment.started
        with pytest.raises(ConfigurationError, match="needs the notebook's file"):
            async with attach(
                NotebookRef(host.notebook_id), machine.launch, private=private
            ):
                pass

    assert [copy for _host, copy in machine.started] == [private]


async def test_a_file_several_hosts_run_names_the_choices(machine: Machine) -> None:
    first, second = machine.runs("a"), machine.runs("b")

    with pytest.raises(ConfigurationError) as refused:
        async with attach(machine.notebook, machine.launch):
            pass

    assert f"--attach {first.notebook_id}" in str(refused.value)
    assert f"--attach {second.notebook_id}" in str(refused.value)
    assert machine.started == []


async def test_an_id_that_names_another_file_of_this_machine_is_refused(
    machine: Machine, tmp_path: Path
) -> None:
    host, linked = machine.runs("a"), machine.runs("b")
    other = tmp_path / "copy" / machine.notebook.name
    other.parent.mkdir()
    other.write_text(SMALL, encoding="utf-8")
    link = tmp_path / "link.py"
    link.symlink_to(machine.notebook)

    with pytest.raises(ConfigurationError) as refused:
        async with attach(NotebookRef(host.notebook_id), machine.launch, file=other):
            pass
    async with attach(
        NotebookRef(linked.notebook_id), machine.launch, file=link
    ) as attachment:
        assert attachment.notebook == linked.notebook_id

    assert str(machine.notebook) in str(refused.value)
    assert str(other) in str(refused.value)


async def test_an_id_whose_path_this_machine_does_not_have_is_trusted(
    machine: Machine, tmp_path: Path
) -> None:
    # A container lists the notebook at a path of its own.
    machine.running["a"] = Host(Path("/srv/container") / machine.notebook.name)
    host = machine.running["a"]
    machine.record("a")

    async with attach(
        NotebookRef(host.notebook_id), machine.launch, file=machine.notebook
    ) as attachment:
        assert attachment.notebook == host.notebook_id


async def test_an_id_no_host_serves_never_starts_a_host(machine: Machine) -> None:
    with pytest.raises(ConfigurationError, match="marimo pair list"):
        async with attach(NotebookRef("nb-1"), machine.launch):
            pass

    assert machine.started == []


async def test_opening_a_running_notebook_runs_nothing_uninvited(
    machine: Machine,
) -> None:
    host = machine.runs("a")

    async with compose_host(
        machine.notebook, machine.launch, serve=serving
    ) as assembly:
        assert assembly.opened == {}
        assert assembly.lacking == {None: "results"}
        snapshot = await host.notebook(host.notebook_id)

    assert snapshot.messages("runtime", protocol.RuntimeMessage) == ()
    assert host.runs == 0


async def test_opening_a_running_notebook_shows_the_results_it_has(
    machine: Machine,
) -> None:
    host = machine.runs("a")
    await host.ran()

    async with compose_host(
        machine.notebook, machine.launch, serve=serving
    ) as assembly:
        assert (assembly.opened, assembly.lacking) == ({}, {})

    assert host.runs == 0


async def test_opening_says_that_an_ended_runtime_left_saved_outputs_alone(
    machine: Machine,
) -> None:
    host = machine.runs("a")
    await host.ran()
    host.end_runtime(host.notebook_id)

    async with compose_host(
        machine.notebook, machine.launch, serve=serving
    ) as assembly:
        assert (assembly.opened, assembly.lacking) == ({}, {None: "runtime"})

    assert host.runs == 0


async def test_opening_reads_the_running_notebook_an_id_names(
    machine: Machine,
) -> None:
    other, host = machine.runs("a"), machine.runs("b")

    async with compose_host(
        machine.notebook,
        machine.launch,
        serve=serving,
        attach={None: NotebookRef(host.notebook_id)},
    ) as assembly:
        assert (assembly.opened, assembly.lacking) == ({}, {None: "results"})

    assert (host.runs, other.runs) == (0, 0)


async def test_opening_runs_the_cells_on_a_host_studio_started(
    machine: Machine,
) -> None:
    async with compose_host(
        machine.notebook, machine.launch, serve=serving
    ) as assembly:
        assert isinstance(await assembly.opened[None].wait(), Ran)

    ((host, _private),) = machine.started
    assert host.runs == 1


HEADER = '# /// script\n# dependencies = ["cvxpy"]\n# ///\n'
FAILED = "Some cells failed to execute. Cell 'answer' raised "


@pytest.mark.parametrize(
    ("header", "options", "name", "message", "told"),
    [
        (
            HEADER,
            (),
            "ModuleNotFoundError",
            "No module named 'cvxpy'",
            f"{FAILED}ModuleNotFoundError: No module named 'cvxpy'. The notebook's "
            "script header lists packages. Open it again with --sandbox to install "
            "them.",
        ),
        (
            HEADER,
            ("--sandbox",),
            "ModuleNotFoundError",
            "No module named 'cvxpy'",
            f"{FAILED}ModuleNotFoundError: No module named 'cvxpy'.",
        ),
        (
            "",
            (),
            "ModuleNotFoundError",
            "No module named 'cvxpy'",
            f"{FAILED}ModuleNotFoundError: No module named 'cvxpy'.",
        ),
        (HEADER, (), "ValueError", "bad", f"{FAILED}ValueError: bad."),
    ],
    ids=["listed-package", "in-a-sandbox", "no-header", "other-error"],
)
async def test_opening_says_in_one_line_that_cells_failed(
    machine: Machine,
    header: str,
    options: tuple[str, ...],
    name: str,
    message: str,
    told: str,
) -> None:
    machine.notebook.write_text(header + SMALL, encoding="utf-8")
    machine.outcome = protocol.ExecutionFailedOutcome(
        error=protocol.Error(
            kind="exception",
            message=message,
            name=name,
            range=None,
            related=(),
            severity="error",
            source=None,
            traceback=None,
        )
    )
    heard: list[tuple[str, str, str | None]] = []

    async with compose_host(
        machine.notebook,
        replace(machine.launch, options=options),
        serve=serving,
        report=lambda code, message, source: heard.append((code, message, source)),
    ):
        with anyio.fail_after(10):
            while not heard:
                await anyio.sleep(0.01)

    assert heard == [("cell-execution-error", told, None)]


async def test_a_command_starts_marimo_for_a_notebook_none_has_open(
    machine: Machine,
) -> None:
    async def starts(**options: Any) -> bool:
        return await starts_notebook(
            machine.notebook, machine.launch, options.pop("attach", {}), **options
        )

    assert await starts()
    host = machine.runs("a")
    assert not await starts()
    assert await starts(private=True)
    named = {None: NotebookRef(host.notebook_id)}
    assert not await starts(attach=named, private=True)
    # Two marimos have it open, which `attach` refuses.
    machine.runs("b")
    assert not await starts()


async def test_an_export_starts_no_marimo_for_a_notebook_its_pages_run(
    machine: Machine,
) -> None:
    config = '# /// script\n# [tool.marimo-studio]\n# runtime = "browser"\n# ///\n'
    machine.notebook.write_text(config + SMALL, encoding="utf-8")

    assert not await starts_notebook(machine.notebook, machine.launch, {}, private=True)
    assert await starts_notebook(machine.notebook, machine.launch, {})


async def test_a_runtime_check_reads_the_results_a_running_notebook_has(
    machine: Machine,
) -> None:
    host = machine.runs("a")
    await host.ran()
    read: list[str | None] = []

    run = await create_notebook_runner(
        machine.launch, machine.notebook, as_it_runs=read.append
    )(machine.notebook)

    assert (read, run.unsandboxed) == ([None], False)
    assert [cell.outcome for cell in run.cells.values()] == ["succeeded"]
    assert host.runs == 0
    assert machine.started == []


@pytest.mark.parametrize("ended", [False, True], ids=["never-ran", "runtime-ended"])
async def test_a_runtime_check_runs_a_private_copy_beside_a_notebook_without_a_live_run(
    machine: Machine, ended: bool
) -> None:
    host = machine.runs("a")
    if ended:
        await host.ran()
        host.end_runtime(host.notebook_id)

    run = await create_notebook_runner(machine.launch, machine.notebook)(
        machine.notebook
    )

    assert [cell.outcome for cell in run.cells.values()] == ["succeeded"]
    assert host.runs == 0
    ((copied, private),) = machine.started
    assert (copied.runs, private) == (1, PrivateCopy())


async def test_a_runtime_check_runs_a_notebook_no_host_serves(
    machine: Machine,
) -> None:
    read: list[str | None] = []
    run = await create_notebook_runner(
        machine.launch, machine.notebook, as_it_runs=read.append
    )(machine.notebook)

    assert (read, run.unsandboxed) == ([], True)
    ((host, private),) = machine.started
    # In place, where the notebook's relative paths and its project are.
    assert (host.runs, private) == (1, None)
    (launch,) = machine.launches
    assert launch.environment is not None
    assert launch.environment["XDG_STATE_HOME"] != str(
        machine.notebook.parent / "state"
    )
    assert not Path(launch.environment["XDG_STATE_HOME"]).exists()


async def test_a_runtime_check_reads_the_notebook_an_id_names(
    machine: Machine,
) -> None:
    other, host = machine.runs("a"), machine.runs("b")
    await host.ran()
    named = create_notebook_runner(
        machine.launch,
        machine.notebook,
        attach={None: NotebookRef(host.notebook_id)},
    )

    run = await named(machine.notebook)

    assert [cell.outcome for cell in run.cells.values()] == ["succeeded"]
    assert (host.runs, other.runs, machine.started) == (0, 0, [])


async def test_a_runtime_check_never_runs_beside_the_notebook_an_id_names(
    machine: Machine,
) -> None:
    host = machine.runs("a")
    named = create_notebook_runner(
        machine.launch,
        machine.notebook,
        attach={None: NotebookRef(host.notebook_id)},
    )

    with pytest.raises(ConfigurationError, match="leave out --attach"):
        await named(machine.notebook)

    assert (host.runs, machine.started) == (0, [])
