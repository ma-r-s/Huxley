"""Someone whose Huxley runs on its own server (T1.66 S1): one row among
everyone, their spend read from that server's log, and nothing the front
can't actually do to them offered or done."""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from structlog.testing import capture_logs

from huxley_front import cli
from huxley_front.admin import build_admin_app
from huxley_front.db import ELSEWHERE
from huxley_front.people import Units, person_dir, settings_path
from huxley_front.spend import read_all
from huxley_front.state import FrontState
from huxley_front.web import build_app
from tests.conftest import add, free_port

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

HOST = "127.0.0.1"


def _cost(usd: float, when: str) -> str:
    return json.dumps(
        {"event": "cost.response_done", "level": "info", "timestamp": when, "cost_usd": usd}
    )


@pytest.fixture
def their_logs(tmp_path: Path) -> Path:
    """Their server's logs: a rotated run with history, and the current one."""
    logs = tmp_path / "their-server" / "logs"
    logs.mkdir(parents=True)
    old = logs / "huxley_20261201T080000.log"
    old.write_text(_cost(0.02, "2026-12-01T13:00:00+00:00") + "\n")
    now = datetime.now(UTC).isoformat()
    (logs / "huxley.log").write_text(_cost(0.01, now) + "\n" + _cost(0.01, now) + "\n")
    return logs


def _adopt(cfg: FrontConfig, db: Database, logs: Path, port: int = 8765) -> Person:
    args = argparse.Namespace(
        id="grandpa", name="Grandpa", logs=str(logs), port=port, timezone="America/Bogota"
    )
    cli.cmd_adopt(cfg, db, Units(cfg), args)
    person = db.person("grandpa")
    assert person is not None
    return person


def test_adopt_lists_them_and_reads_their_history(
    cfg: FrontConfig, db: Database, their_logs: Path
) -> None:
    person = _adopt(cfg, db, their_logs)
    assert person.status == ELSEWHERE
    assert (person_dir(cfg, "grandpa") / "logs").resolve() == their_logs.resolve()
    while read_all(db, cfg):
        pass
    rows = [r for r in db.spend_rows() if r.person_id == "grandpa"]
    assert round(sum(r.usd for r in rows), 6) == 0.04
    assert sum(r.replies for r in rows) == 3
    assert "2026-12-01" in {r.day for r in rows}  # their history, in their day
    seen = db.person("grandpa")
    assert seen is not None and seen.last_seen_at is not None  # from the last reply
    # Everyone's month: theirs counts with the rest.
    other = add(db)
    assert other.id != "grandpa"
    assert db.month_usd() >= 0.02


def test_adopt_refuses_a_taken_id_or_no_log(
    cfg: FrontConfig, db: Database, their_logs: Path, tmp_path: Path
) -> None:
    _adopt(cfg, db, their_logs)
    with pytest.raises(cli.CliError, match="taken"):
        _adopt(cfg, db, their_logs)
    args = argparse.Namespace(
        id="other", name="Other", logs=str(tmp_path), port=8766, timezone="UTC"
    )
    with pytest.raises(cli.CliError, match="no huxley.log"):
        cli.cmd_adopt(cfg, db, Units(cfg), args)


def test_nothing_the_front_cant_do_to_them(
    cfg: FrontConfig, db: Database, their_logs: Path
) -> None:
    _adopt(cfg, db, their_logs)
    units = Units(cfg)
    who = argparse.Namespace(who="grandpa", yes=True)
    for command in (cli.cmd_revoke, cli.cmd_restore, cli.cmd_wipe):
        with pytest.raises(cli.CliError, match="its own server"):
            command(cfg, db, units, who)
    limits = argparse.Namespace(
        who="grandpa", settings=[], daily="1", total=None, until=None, no_end=False,
        name=None, email=None, timezone=None,
        yes=False, dry_run=False, now=False, no_restart=False, wait=0,
    )  # fmt: skip
    with pytest.raises(cli.CliError, match="its own server"):
        cli.cmd_set(cfg, db, units, limits)
    person = db.person("grandpa")
    assert person is not None and person.status == ELSEWHERE
    assert (their_logs / "huxley.log").is_file()
    # A deploy's render --restart passes them by: no personas in their folder.
    cli.cmd_render(
        cfg,
        db,
        units,
        argparse.Namespace(who=None, ring=None, restart=True, when_idle=False, wait=0),
    )
    assert not (person_dir(cfg, "grandpa") / "personas").exists()
    # A new name is fine: it's the one the page shows.
    rename = argparse.Namespace(**{**vars(limits), "daily": None, "name": "Abuelo"})
    cli.cmd_set(cfg, db, units, rename)
    renamed = db.person("grandpa")
    assert renamed is not None and renamed.name == "Abuelo"


def test_their_draft_not_reading_never_stops_a_deploy(
    cfg: FrontConfig, db: Database, their_logs: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Their file is a draft, not what runs: a deploy's busy check says it
    and goes on (a rollback to a front that doesn't know a newer setting
    must not need --force, which drops every idle wait)."""
    _adopt(cfg, db, their_logs)
    path = settings_path(cfg, "grandpa")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("a_setting_from_the_future: true\n")
    units = Units(cfg)
    args = argparse.Namespace(who=None, ring="edge", wait=0, verbose=False)
    assert cli.cmd_busy(cfg, db, units, args) == 0
    assert "their draft person file doesn't read" in capsys.readouterr().out
    # Someone it runs for: their file not reading stops a deploy.
    add(db, person_id="ann")
    other = settings_path(cfg, "ann")
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_text("a_setting_from_the_future: true\n")
    assert cli.cmd_busy(cfg, db, units, args) == cli.EXIT_UNREADABLE


# -- the People page ---------------------------------------------------------


@pytest.fixture
async def front(cfg: FrontConfig, db: Database) -> AsyncIterator[FrontState]:
    admin_cfg = replace(
        cfg,
        admin_bind=HOST,
        admin_port=free_port(),
        admin_peers=(HOST,),
        person_pages={"grandpa": "http://100.64.0.1:8780/app/"},
    )
    state = FrontState(cfg=admin_cfg, db=db, units=Units(admin_cfg))
    yield state
    await state.close()


@pytest.fixture
async def page(front: FrontState) -> AsyncIterator[TestClient]:  # type: ignore[type-arg]
    server = TestServer(build_admin_app(front), host=HOST, port=front.cfg.admin_port)
    async with TestClient(server) as c:
        yield c


async def _health_server(port: int) -> web.AppRunner:
    async def health(_request: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    app = web.Application()
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, HOST, port).start()
    return runner


def _row(html: str, pid: str) -> str:
    start = html.index(f'id="p-{pid}"')
    return html[start : html.index("</section>", start)]


async def test_their_page_link_is_a_setting(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
    their_logs: Path,
) -> None:
    """`page:` in their file wins over front.toml's person_pages (from
    before step 5); a file that doesn't read costs the link, not the page.
    Their name on the People page opens their person page."""
    _adopt(front.cfg, db, their_logs)
    assert 'href="/p/grandpa"' in await (await page.get("/")).text()
    path = settings_path(front.cfg, "grandpa")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("page: /theirs/\n")
    assert 'href="/theirs/"' in await (await page.get("/p/grandpa")).text()
    path.unlink()
    assert 'href="http://100.64.0.1:8780/app/"' in await (await page.get("/p/grandpa")).text()
    path.write_text("not: [a setting\n")
    response = await page.get("/p/grandpa")
    assert response.status == 200
    assert "doesn&#x27;t read" in await response.text()


async def test_one_row_among_everyone(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
    their_logs: Path,
) -> None:
    port = free_port()
    _adopt(front.cfg, db, their_logs, port=port)
    add(db)
    while read_all(db, front.cfg):
        pass
    html = await (await page.get("/")).text()
    assert "Grandpa&#x27;s walkie" not in html  # nobody set aside
    row = _row(html, "grandpa")
    assert "Server not answering" in row  # nothing on their port yet
    assert "of $" not in row  # no allowance the front could hold them to
    assert "$0.04" in row and ">3<" in row
    assert 'href="/p/grandpa"' in html  # their name opens their person page
    assert "<b>2</b>active" in html
    runner = await _health_server(port)
    try:
        row = _row(await (await page.get("/")).text(), "grandpa")
        assert "Active &middot; seen" in row
    finally:
        await runner.cleanup()


async def test_allowances_and_revoke_are_refused(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
    their_logs: Path,
) -> None:
    _adopt(front.cfg, db, their_logs)
    origin = {"Origin": f"http://{HOST}:{front.cfg.admin_port}"}
    with capture_logs() as logs:
        limits = await page.post(
            "/p/grandpa/limits", data={"daily": "1", "total": "5"}, headers=origin
        )
        assert "its own server" in await limits.text()
        confirm = await page.get("/p/grandpa/revoke")
        assert "its own server" in await confirm.text()
        revoke = await page.post("/p/grandpa/revoke", headers=origin, allow_redirects=False)
        assert "its own server" in await revoke.text()
    person = db.person("grandpa")
    assert person is not None
    assert (person.status, person.daily_usd) == (ELSEWHERE, 0.0)
    assert [e["action"] for e in logs if e["event"] == "front.admin.out_of_reach"] == [
        "limits",
        "revoke",
        "revoke",
    ]
    renamed = await page.post(
        "/p/grandpa/name", data={"name": "Abuelo"}, headers=origin, allow_redirects=False
    )
    assert renamed.status == 303
    after = db.person("grandpa")
    assert after is not None and after.name == "Abuelo"


async def test_the_reader_runs_beside_the_loop(
    cfg: FrontConfig, db: Database, their_logs: Path
) -> None:
    # The spend loop reads in a worker thread with its own connection.
    _adopt(cfg, db, their_logs)
    app = build_app(cfg, db=db)
    async with TestClient(TestServer(app)):
        for _ in range(50):
            if sum(r.replies for r in db.spend_rows()) == 3:
                break
            await asyncio.sleep(0.1)
    assert sum(r.replies for r in db.spend_rows()) == 3


async def test_every_running_person_gets_a_live_dot_asked_with_their_secret(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
) -> None:
    """T1.66 step 3: not only grandpa's server is asked; a tester's
    Huxley wants their connect secret on /health, so the page sends it."""
    person = add(db)
    row = _row(await (await page.get("/")).text(), person.id)
    assert "Not answering" in row
    # The secret their Huxley asks for, where the front renders it.
    secrets = person_dir(front.cfg, person.id) / "secrets.env"
    secrets.parent.mkdir(parents=True, exist_ok=True)
    secrets.write_text(f"HUXLEY_CONNECT_SECRET={person.connect_secret}\n")

    async def health(request: web.Request) -> web.Response:
        if request.headers.get("X-Huxley-Connect-Secret") != person.connect_secret:
            return web.Response(status=401)
        return web.json_response({"status": "ok"})

    app = web.Application()
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, HOST, person.port).start()
    try:
        row = _row(await (await page.get("/")).text(), person.id)
        assert "Active &middot; seen" in row
    finally:
        await runner.cleanup()
