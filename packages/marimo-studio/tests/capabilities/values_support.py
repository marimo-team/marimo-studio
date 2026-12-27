"""`FakeValueReader` and the contract kit every `ValueReader` passes.

Run the kit by subclassing `ValueReaderContract`, or `TransformContract`
for a reader that runs transforms and rules, and providing two fixtures:
`kit`, a `Kit` whose notebook ran the cells of `KIT_CELLS`, and `reader`,
the reader under test for that notebook.

```python
class TestFakeValueReader(TransformContract):
    @pytest.fixture
    def kit(self) -> Kit:
        return self.fake.run(KIT_CELLS)
```
"""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import msgspec
import pytest
from marimo_export import ReadSpec, Rules, Transform
from marimo_export.host.program import read_program_source
from marimo_export.recording import (
    MediaInfo,
    MediaValue,
    ReadInfo,
    Revision,
    SourceInfo,
)
from msgspec import UNSET

from marimo_studio._capabilities.values.port import ValueReader
from marimo_studio._host.errors import (
    Invalid,
    NoRuntime,
    NotFound,
    Rejected,
    Unreachable,
    ValueProblem,
)
from marimo_studio._protocol import protocol

KIT_CELLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        'metrics = {"total": 42, "rows": [1, 2, 3], "label": "a<b>&\\"\\u2603 '
        '\\U0001F600", "big": 2**63 + 1, "ratio": 0.1, "none": None}',
        ("metrics",),
    ),
    (
        'nested = {"regions": [{"name": "north", "sales": [1, 2]}], '
        '"a/b": {"~k": True}}',
        ("nested",),
    ),
    (
        "class Point:\n"
        "    def __init__(self):\n"
        "        self.x = 3\n"
        "        self._hidden = 4\n"
        "\n"
        "point = Point()",
        ("Point", "point"),
    ),
    (
        "from fractions import Fraction\n"
        'ledger = {"rows": [{"region": "north", "total": Fraction(5, 2)}]}',
        ("Fraction", "ledger"),
    ),
)
"""Cells of the kit's notebook: each cell's code and the names it binds."""

METRICS: Mapping[str, Any] = {
    "total": 42,
    "rows": [1, 2, 3],
    "label": 'a<b>&"☃ \U0001f600',
    "big": 2**63 + 1,
    "ratio": 0.1,
    "none": None,
}
"""The value `metrics` binds in the kit's notebook."""

FRACTION_RULES = Rules(
    'def register(rules):\n    rules.data("fractions:Fraction", float)\n',
    filename="rules.py",
)
"""Rules that turn a `Fraction`, which has no JSON form by default, into a
number."""


def kit_notebook(extra: Sequence[tuple[str, tuple[str, ...]]] = ()) -> str:
    """A marimo notebook file with the kit's cells and `extra` ones."""
    cells = "".join(
        "\n\n@app.cell\ndef _():\n"
        + "".join(f"    {line}\n" if line else "\n" for line in code.splitlines())
        + f"    return ({', '.join(names)},)\n"
        for code, names in (*KIT_CELLS, *extra)
    )
    return (
        f"import marimo\n\napp = marimo.App()\n{cells}\n\n"
        'if __name__ == "__main__":\n    app.run()\n'
    )


ARROW = "application/vnd.apache.arrow.stream"

# The status and title of each read program failure, as marimo-export's
# value reader answers it.
_READ_PROBLEMS: Mapping[str, tuple[int, str]] = {
    "not-acceptable": (406, "Not acceptable"),
    "nondeterministic": (409, "Nondeterministic"),
    "too-large": (413, "Content too large"),
    "read-failed": (500, "Read failed"),
}

FAKE_NOTEBOOK = protocol.NotebookId("nb-fake")
"""The notebook `FakeValueReader.run` defines values in by default."""


@dataclass(frozen=True)
class Kit:
    """The kit's notebook as a reader sees it: its id and the `variable`
    records its cells bound, by name."""

    notebook_id: protocol.NotebookId
    variables: Mapping[str, protocol.Variable]


class FakeValueReader:
    """A `ValueReader` over values defined in memory.

    It answers through marimo-export's read program, so pointers,
    transforms, rules, representations, and limits behave as in a kernel.
    The runtime's own rendering is `text/plain` with the value's `repr`.
    """

    def __init__(self, *, limit: int = 64 * 1024 * 1024) -> None:
        self._limit = limit
        self._program: dict[str, Any] = {"__name__": "__main__"}
        exec(read_program_source(), self._program)
        self._namespaces: dict[str, dict[str, Any]] = {}
        self._variables: dict[str, dict[str, protocol.Variable]] = {}
        self._executions = 0
        self.reads: list[tuple[protocol.NotebookId, ReadSpec, tuple[Rules, ...]]] = []

    def run(
        self,
        cells: Sequence[tuple[str, tuple[str, ...]]],
        notebook_id: protocol.NotebookId = FAKE_NOTEBOOK,
    ) -> Kit:
        """Run each cell's code in the notebook's namespace and bind its names
        under new `variable` items, removing the items they replace."""
        namespace = self._namespaces.setdefault(notebook_id, {"__name__": "__main__"})
        variables = self._variables.setdefault(notebook_id, {})
        for code, names in cells:
            self._executions += 1
            execution = protocol.ExecutionId(f"e{self._executions}")
            exec(code, namespace)
            for name in names:
                variables[name] = protocol.Variable(
                    execution_id=execution,
                    id=protocol.ItemId(f"v-{name}-{self._executions}"),
                    name=name,
                    preview=None,
                    revision=protocol.Revision(execution_id=execution, update=0),
                    type=None,
                )
        return Kit(notebook_id, dict(variables))

    def stop(self, notebook_id: protocol.NotebookId) -> None:
        """End the notebook's runtime: its values are gone."""
        self._namespaces.pop(notebook_id, None)

    async def read(
        self,
        notebook_id: protocol.NotebookId,
        spec: ReadSpec,
        *,
        rules: Sequence[Rules] = (),
    ) -> tuple[ReadInfo, MediaValue]:
        self.reads.append((notebook_id, spec, tuple(rules)))
        variable = self._variables.get(notebook_id, {}).get(spec.variable)
        if variable is None:
            raise NotFound(f"The notebook has no variable {spec.variable!r}.")
        namespace = self._namespaces.get(notebook_id)
        if namespace is None:
            raise NoRuntime(f"Notebook {notebook_id} has no runtime")
        transform = spec.transform
        answer = self._program["read_value"](
            {key: value for key, value in namespace.items() if key != "__builtins__"},
            {
                "nonce": "fake",
                "name": spec.variable,
                "tokens": [
                    token.replace("~1", "/").replace("~0", "~")
                    for token in spec.pointer.split("/")[1:]
                ]
                if spec.pointer
                else [],
                "accept": list(spec.accept),
                "size": None
                if spec.size is None
                else {"width": spec.size.width, "height": spec.size.height},
                "limit": self._limit,
                "start": 0,
                # Bytes come back whole, as the slices a kernel read would join.
                "slice": self._limit or 1,
                "transform": None
                if transform is None
                else {
                    "source": transform.source,
                    "call": transform.call,
                    "filename": transform.filename,
                },
                "rules": [
                    {"source": item.source, "filename": item.filename} for item in rules
                ],
            },
        )
        if not hasattr(answer, "_mime_"):
            value = MediaValue("text/plain", len(repr(answer)), repr(answer).encode())
            return self._info(spec, variable, "*/*", value), value
        envelope = json.loads(answer._mime_()[1])
        if envelope["kind"] == "error":
            code, message = envelope["code"], envelope["message"]
            if code == "not-found":
                raise NotFound(message)
            if code == "invalid-request":
                raise Invalid(message)
            status, title = _READ_PROBLEMS[code]
            fields: dict[str, Any] = {}
            if "path" in envelope:
                fields = {
                    "path": envelope["path"],
                    "value_type": envelope.get("value_type") or UNSET,
                    "accept": tuple(spec.accept),
                    "available": tuple(envelope["available"]),
                    "fix": envelope["fix"] or UNSET,
                }
            problem = ValueProblem(
                type=f"urn:marimo-studio:problem:{code}",
                title=title,
                status=status,
                detail=message,
                **fields,
            )
            if status >= 500:
                raise Unreachable(message, problem)
            raise Rejected(problem)
        data = base64.b64decode(envelope["data"])
        value = MediaValue(
            envelope["mimetype"],
            len(data),
            data,
            envelope["width"],
            envelope["height"],
        )
        return self._info(spec, variable, envelope["mimetype"], value), value

    @staticmethod
    def _info(
        spec: ReadSpec, variable: protocol.Variable, accepted: str, value: MediaValue
    ) -> ReadInfo:
        transform = spec.transform
        return ReadInfo(
            variable=spec.variable,
            variable_id=variable.id,
            pointer=spec.pointer,
            transform=None
            if transform is None
            else SourceInfo(transform.language, transform.sha256),
            accept=spec.accept,
            accepted=accepted,
            revision=Revision(variable.revision.execution_id, variable.revision.update),
            media=MediaInfo(value.mimetype, value.size, value.width, value.height),
        )


# Contract kit


def _json(value: MediaValue) -> Any:
    assert value.mimetype == "application/json"
    return msgspec.json.decode(value.bytes)


@pytest.mark.anyio
class ValueReaderContract:
    """Behavior every `ValueReader` adapter guarantees on the kit's notebook."""

    @pytest.fixture
    def kit(self) -> Kit:
        raise NotImplementedError

    @pytest.fixture
    async def reader(self, kit: Kit) -> AsyncIterator[ValueReader]:
        raise NotImplementedError
        yield

    async def _read(
        self,
        reader: ValueReader,
        kit: Kit,
        name: str,
        pointer: str = "",
        accept: tuple[str, ...] = ("application/json",),
        *,
        transform: Transform | None = None,
        rules: Sequence[Rules] = (),
    ) -> tuple[ReadInfo, MediaValue]:
        return await reader.read(
            kit.notebook_id, ReadSpec(name, pointer, transform, accept), rules=rules
        )

    async def test_a_pointer_selects_a_scalar_as_exact_json(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        _info, value = await self._read(reader, kit, "metrics", "/total")

        assert value.bytes == b"42"

    async def test_a_read_carries_the_item_and_revision_of_the_variable(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        info, _value = await self._read(reader, kit, "metrics", "/total")

        variable = kit.variables["metrics"]
        assert info.variable_id == variable.id
        assert (info.revision.execution_id, info.revision.update) == (
            variable.revision.execution_id,
            variable.revision.update,
        )

    async def test_a_whole_value_reads_as_exact_json(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        _info, value = await self._read(reader, kit, "metrics")

        assert _json(value) == METRICS

    async def test_text_keeps_every_character(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        _info, value = await self._read(reader, kit, "metrics", "/label")

        assert _json(value) == 'a<b>&"☃ \U0001f600'

    async def test_an_integer_beyond_64_bits_keeps_its_digits(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        _info, value = await self._read(reader, kit, "metrics", "/big")

        assert value.bytes == b"9223372036854775809"

    async def test_a_pointer_steps_through_sequences_and_mappings(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        _info, value = await self._read(reader, kit, "nested", "/regions/0/name")

        assert _json(value) == "north"

    async def test_escaped_tokens_name_keys_with_slashes_and_tildes(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        _info, value = await self._read(reader, kit, "nested", "/a~1b/~0k")

        assert _json(value) is True

    async def test_a_pointer_reads_an_attribute_of_an_object(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        _info, value = await self._read(reader, kit, "point", "/x")

        assert _json(value) == 3

    @pytest.mark.parametrize(
        ("name", "pointer"),
        [
            ("metrics", "/missing"),
            ("metrics", "/rows/3"),
            ("metrics", "/rows/-1"),
            ("metrics", "/rows/01"),
            ("metrics", "/rows/first"),
            ("point", "/_hidden"),
            ("point", "/__class__"),
        ],
    )
    async def test_a_pointer_that_selects_nothing_is_not_found(
        self, reader: ValueReader, kit: Kit, name: str, pointer: str
    ) -> None:
        with pytest.raises(NotFound):
            await self._read(reader, kit, name, pointer)

    async def test_an_unbound_variable_is_not_found(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        with pytest.raises(NotFound):
            await self._read(reader, kit, "unbound")

    async def test_a_value_without_an_accepted_type_names_where_it_fails(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        with pytest.raises(Rejected) as raised:
            await self._read(reader, kit, "ledger")

        problem = raised.value.problem
        assert isinstance(problem, ValueProblem)
        assert (problem.type, problem.status) == (
            "urn:marimo-studio:problem:not-acceptable",
            406,
        )
        assert "/rows/0/total" in str(problem.detail)
        assert (problem.path, problem.value_type, problem.accept) == (
            "/rows/0/total",
            "fractions:Fraction",
            ("application/json",),
        )
        assert problem.fix == 'rules.data("fractions:Fraction", lambda value: {...})'

    async def test_accepting_the_runtime_s_rendering_reads_any_value(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        info, value = await self._read(
            reader, kit, "point", accept=("application/json", "*/*")
        )

        assert info.accepted == "*/*"
        assert value.mimetype != "application/json"

    async def test_without_accept_a_value_reads_as_the_runtime_renders_it(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        rendered = await self._read(reader, kit, "point", accept=())
        asked = await self._read(reader, kit, "point", accept=("*/*",))

        assert rendered[1].bytes
        assert rendered[1].bytes == asked[1].bytes
        assert rendered[0].accepted == asked[0].accepted == "*/*"

    async def test_the_first_accepted_type_the_value_has_answers(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        info, value = await self._read(
            reader, kit, "metrics", "/rows", ("image/png", "application/json")
        )

        assert _json(value) == [1, 2, 3]
        assert info.accepted == "application/json"


@pytest.mark.anyio
class TransformContract(ValueReaderContract):
    """Behavior of a `ValueReader` that runs a read's transform and rules
    where the value lives."""

    async def test_a_transform_applies_to_the_selected_value(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        transform = Transform("lambda rows: sum(rows)")

        info, value = await self._read(
            reader, kit, "metrics", "/rows", transform=transform
        )

        assert _json(value) == 6
        assert info.transform == SourceInfo("python", transform.sha256)

    async def test_rules_convert_a_type_inside_the_value(
        self, reader: ValueReader, kit: Kit
    ) -> None:
        _info, value = await self._read(reader, kit, "ledger", rules=(FRACTION_RULES,))

        assert _json(value) == {"rows": [{"region": "north", "total": 2.5}]}
