"""Studio's dock on marimo's origin, through the entry points marimo loads.

The dock adds one script to marimo's editor document and answers its own
two paths. Every other response reaches the browser as marimo sent it.
"""

from __future__ import annotations

from pathlib import Path

import anyio
import httpx
import pytest

from marimo_studio._marimo_server.compose import open_dock as production_dock

from .support import (
    DOCUMENT,
    ETAG,
    PORT,
    SIGNED_OUT,
    Fakes,
    Stream,
    dock_key,
    dock_over,
    exchange,
    serving,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def assets(tmp_path: Path) -> Path:
    directory = tmp_path / "assets"
    directory.mkdir()
    (directory / "dock.js").write_text("export {};", encoding="utf-8")
    return directory


@pytest.fixture
def fakes(tmp_path: Path) -> Fakes:
    return Fakes(
        {None: tmp_path / "analysis.py", "sub/b.py": tmp_path / "sub" / "b.py"}
    )


async def test_the_editor_document_carries_one_dock_script(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        response = await http.get("/")

    body = response.text
    assert response.status_code == 200
    assert body.count("<script") == 1
    assert body.count('data-marimo-studio-dock="_studio/dock"') == 1
    assert '<script type="module" src="_studio/dock.js"' in body
    assert body.index("<script") < body.index("</body>")
    assert body.replace(body[body.index("<script") : body.index("</body>")], "") == (
        DOCUMENT
    )
    assert int(response.headers["content-length"]) == len(response.content)


async def test_each_editor_document_carries_a_fresh_key(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        first = await http.get("/")
        # A browser that kept marimo's document from before Studio was
        # installed revalidates it with marimo's ETag.
        again = await http.get("/", headers={"If-None-Match": ETAG})

    assert again.status_code == 200
    assert dock_key(again.text) != dock_key(first.text)
    assert "etag" not in first.headers
    assert first.headers["cache-control"] == "no-store"


async def test_marimos_redirects_on_the_editor_path_pass_through(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        redirect = await http.get("/", params={"access_token": "t"})

    assert redirect.status_code == 303
    assert redirect.headers["location"] == "/"
    assert "cache-control" not in redirect.headers


async def test_other_responses_reach_the_browser_as_marimo_sent_them(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    stream = Stream()
    async with serving(monkeypatch, dock_over(fakes, assets, []), stream) as http:
        data = await http.get("/api/data")
        login = await http.get("/auth/login")
        async with http.stream("GET", "/events") as events:
            chunks = events.aiter_raw()
            # The second chunk waits for the first to arrive, so a buffered
            # stream would never end.
            with anyio.fail_after(5):
                first = await anext(chunks)
            stream.release.set()
            rest = b"".join([chunk async for chunk in chunks])

    assert data.content == b'{"answer":42}'
    assert data.headers["content-length"] == "13"
    assert login.text == DOCUMENT
    assert first == b"data: first\n\n"
    assert rest == b"data: second\n\n"


@pytest.mark.parametrize("host", ["192.168.1.5", "[::1]", "marimo.example.com"])
async def test_a_page_reached_at_another_address_gets_no_dock(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path, host: str
) -> None:
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        response = await http.get("/", headers={"Host": f"{host}:{PORT}"})

    assert response.text == DOCUMENT


async def test_a_host_studio_started_serves_marimos_own_editor_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MARIMO_STUDIO_UPSTREAM", "1")
    async with serving(monkeypatch, production_dock) as http:
        response = await http.get("/")
        script = await http.get("/_studio/dock.js")

    assert response.text == DOCUMENT
    assert script.status_code == 404


async def test_a_dock_key_opens_the_shell_once_at_the_pages_loopback_name(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    page = {"Host": f"localhost:{PORT}"}
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        document = await http.get("/", headers=page)
        key = dock_key(document.text)
        opened = await exchange(http, key, host=f"localhost:{PORT}")
        again = await exchange(http, key, host=f"localhost:{PORT}")

    assert opened.json() == {
        "state": "ready",
        "shell": "http://localhost:4100/open#key=shell-1",
    }
    assert opened.headers["cache-control"] == "no-store"
    assert again.status_code == 404


async def test_a_page_opens_studio_again_after_it_stopped_by_itself(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    crash, closing = anyio.Event(), anyio.Event()
    fakes.crash, fakes.closing = crash, closing
    reports: list[str] = []
    async with serving(monkeypatch, dock_over(fakes, assets, reports)) as http:
        first = await exchange(http, dock_key((await http.get("/")).text))
        fakes.crash = fakes.closing = None
        key = dock_key((await http.get("/")).text)
        crash.set()
        # The stopped composition now holds its exit.
        await anyio.wait_all_tasks_blocked()
        answers: list[httpx.Response] = []
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(lambda: _answer(http, key, answers))
            await anyio.wait_all_tasks_blocked()
            closing.set()

    assert first.json()["shell"] == "http://127.0.0.1:4100/open#key=shell-1"
    assert [answer.json() for answer in answers] == [
        {"state": "ready", "shell": "http://127.0.0.1:4100/open#key=shell-2"}
    ]
    assert len(reports) == 1
    assert reports[0].startswith("Studio could not serve analysis.py: ")


async def test_concurrent_exchanges_of_one_key_open_the_shell_once(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    fakes.opening = anyio.Event()
    answers: list[httpx.Response] = []
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        key = dock_key((await http.get("/")).text)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(lambda: _answer(http, key, answers))
            tasks.start_soon(lambda: _answer(http, key, answers))
            await anyio.wait_all_tasks_blocked()
            fakes.opening.set()

    assert sorted(answer.status_code for answer in answers) == [200, 404]
    assert [answer.json()["state"] for answer in answers if answer.is_success] == [
        "ready"
    ]


async def _answer(
    http: httpx.AsyncClient, key: str, answers: list[httpx.Response]
) -> None:
    answers.append(await exchange(http, key, wait=5))


async def test_a_folder_page_opens_studio_for_its_file(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path, tmp_path: Path
) -> None:
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        document = await http.get("/", params={"file": "sub/b.py"})
        opened = await exchange(http, dock_key(document.text))

    assert opened.json()["state"] == "ready"
    assert fakes.files == ["sub/b.py"]
    assert fakes.composed == [tmp_path / "sub" / "b.py"]


async def test_a_page_without_a_notebook_answers_absent(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        document = await http.get("/", params={"file": "elsewhere.py"})
        key = dock_key(document.text)
        answered = await exchange(http, key)
        again = await exchange(http, key)

    assert answered.json() == {"state": "absent"}
    assert again.status_code == 404
    assert fakes.composed == []


async def test_a_page_waits_while_studio_opens(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    fakes.opening = anyio.Event()
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        key = dock_key((await http.get("/")).text)
        starting = await exchange(http, key, wait=0)
        fakes.opening.set()
        opened = await exchange(http, key)

    assert starting.json() == {"state": "starting"}
    assert opened.json()["state"] == "ready"


async def test_two_pages_of_one_notebook_share_one_studio(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        first = dock_key((await http.get("/")).text)
        second = dock_key((await http.get("/")).text)
        one = await exchange(http, first)
        two = await exchange(http, second)

    assert len(fakes.composed) == 1
    assert one.json()["state"] == two.json()["state"] == "ready"


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site", "Origin": "http://127.0.0.1:4100"},
    ],
    ids=["another site", "another origin"],
)
async def test_an_exchange_from_another_page_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    fakes: Fakes,
    assets: Path,
    headers: dict[str, str],
) -> None:
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        key = dock_key((await http.get("/")).text)
        refused = await http.get(
            "/_studio/dock", headers={"Marimo-Studio-Dock": key, **headers}
        )
        opened = await exchange(http, key)

    assert refused.status_code == 403
    assert opened.json()["state"] == "ready"


async def test_an_unknown_key_is_not_found(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        guessed = await exchange(http, "guessed")
        missing = await http.get(
            "/_studio/dock", headers={"Sec-Fetch-Site": "same-origin"}
        )

    assert guessed.status_code == 404
    assert missing.status_code == 404
    assert fakes.composed == []


async def test_the_dock_script_comes_from_studios_assets(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, assets: Path
) -> None:
    async with serving(monkeypatch, dock_over(fakes, assets, [])) as http:
        script = await http.get("/_studio/dock.js")

    assert script.status_code == 200
    assert script.text == "export {};"
    assert script.headers["content-type"] == "text/javascript"


# Studio on the editor's origin


@pytest.fixture
def mounted(tmp_path: Path) -> Fakes:
    return Fakes({None: tmp_path / "analysis.py"}, mounted=True)


@pytest.mark.parametrize("host", ["192.168.1.5:2718", "notebooks.example.com"])
async def test_on_the_editors_origin_a_page_at_any_address_gets_the_dock(
    monkeypatch: pytest.MonkeyPatch, mounted: Fakes, assets: Path, host: str
) -> None:
    base = "/proxy/abc"
    async with serving(
        monkeypatch, dock_over(mounted, assets, [], base=base), base=base
    ) as http:
        document = await http.get(f"{base}/", headers={"Host": host})
        opened = await exchange(http, dock_key(document.text), host=host, base=base)
        script = await http.get(f"{base}/_studio/dock.js", headers={"Host": host})

    assert 'src="_studio/dock.js"' in document.text
    assert opened.json() == {"state": "ready", "shell": "s/shell-1/"}
    assert script.status_code == 200


async def test_on_the_editors_origin_studio_answers_below_its_token(
    monkeypatch: pytest.MonkeyPatch, mounted: Fakes, assets: Path
) -> None:
    async with serving(monkeypatch, dock_over(mounted, assets, [])) as http:
        document = await http.get("/")
        await exchange(http, dock_key(document.text))
        shell = await http.get("/_studio/s/shell-1/api/workspace")
        unknown = await http.get("/_studio/s/someone-else/")
        marimo = await http.get("/api/data")

    assert shell.text == "s/shell-1/api/workspace"
    assert unknown.status_code == 404
    assert marimo.json() == {"answer": 42}


@pytest.mark.parametrize("base", ["/café", "/my notebooks/analysis"])
async def test_studio_links_work_below_a_prefix_browsers_percent_encode(
    monkeypatch: pytest.MonkeyPatch, mounted: Fakes, assets: Path, base: str
) -> None:
    async with serving(
        monkeypatch, dock_over(mounted, assets, [], base=base), base=base
    ) as http:
        document = await http.get(f"{base}/")
        await exchange(http, dock_key(document.text), base=base)
        shell = await http.get(f"{base}/_studio/s/shell-1/views/caf%C3%A9%2Freport")

    assert shell.text == "s/shell-1/views/caf%C3%A9%2Freport"


async def test_on_the_editors_origin_studio_needs_marimos_admission(
    monkeypatch: pytest.MonkeyPatch, mounted: Fakes, assets: Path
) -> None:
    async with serving(monkeypatch, dock_over(mounted, assets, [])) as http:
        document = await http.get("/")
        key = dock_key(document.text)
        refused = await exchange(http, key, headers=SIGNED_OUT)
        opened = await exchange(http, key)
        shell = await http.get("/_studio/s/shell-1/", headers=SIGNED_OUT)

    assert refused.status_code == 401
    assert "Reload marimo's editor" in refused.json()["detail"]
    assert opened.json()["state"] == "ready"
    assert shell.status_code == 401
