from __future__ import annotations

import asyncio
import shutil
import socket
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from aiohttp import WSMsgType, web

from huxley_front.config import FrontConfig, config_from_dict
from huxley_front.db import Database, Person

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO = Path(__file__).resolve().parents[3]
ORIGIN = "http://front.test"
SECRET_HEADER = "X-Huxley-Connect-Secret"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A checkout with the real tester personas and the shared sounds dir."""
    root = tmp_path / "repo"
    personas = root / "server" / "personas"
    for name in ("chief", "librarian", "buddy"):
        (personas / name).mkdir(parents=True)
        shutil.copy(REPO / "server" / "personas" / name / "persona.yaml", personas / name)
    (personas / "_shared" / "sounds").mkdir(parents=True)
    dist = root / "clients" / "pwa" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><head><title>app</title></head></html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (dist / "manifest.webmanifest").write_text("{}")
    return root


@pytest.fixture
def cfg(tmp_path: Path, repo: Path) -> FrontConfig:
    return config_from_dict(
        {
            "public_origin": ORIGIN,
            "db_path": str(tmp_path / "front.db"),
            "people_root": str(tmp_path / "people"),
            "repo_root": str(repo),
            "stable_root": str(tmp_path / "stable"),
            "systemctl": False,
            "watch_seconds": 0.2,
            "spend_seconds": 0.2,
            "wake_timeout_seconds": 6,
            "port_base": free_port(),
        }
    )


@pytest.fixture
def db(cfg: FrontConfig) -> Iterator[Database]:
    database = Database(cfg.db_path)
    yield database
    database.close()


def add(db: Database, name: str = "Alex Kim", **kw: Any) -> Person:
    fields: dict[str, Any] = {
        "person_id": name.lower().replace(" ", "-"),
        "name": name,
        "email": None,
        "daily_usd": 1.0,
        "total_usd": 5.0,
        "expires_on": None,
        "timezone": "America/Los_Angeles",
        "port": free_port(),
    }
    fields.update(kw)
    return db.add_person(**fields)


def sign_in(db: Database, person: Person) -> str:
    token = db.create_invite(person.id, days=14, max_uses=3)
    _, reason, session = db.redeem_invite(token, session_days=180)
    assert reason == "ok"
    return session


class FakeHuxley:
    """A person's Huxley as the front sees it: the secret, a hello, messages."""

    def __init__(self, port: int, secret: str, hello_delay: float = 0.0) -> None:
        self.port = port
        self.secret = secret
        self.hello_delay = hello_delay
        self.connected_at: list[float] = []
        self.received: list[Any] = []
        self.queries: list[dict[str, str]] = []
        self.sockets: list[web.WebSocketResponse] = []
        self.transports: list[Any] = []
        self.pongs: list[bytes] = []
        self._runner: web.AppRunner | None = None

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        if request.headers.get(SECRET_HEADER) != self.secret:
            return web.Response(status=401, text="connect secret required\n")
        self.queries.append(dict(request.query))
        self.connected_at.append(asyncio.get_running_loop().time())
        ws = web.WebSocketResponse(autoping=False)  # its pongs are recorded
        await ws.prepare(request)
        self.sockets.append(ws)
        self.transports.append(request.transport)
        await asyncio.sleep(self.hello_delay)  # loading the persona
        await ws.send_json({"type": "hello", "protocol": 2, "current_persona": "chief"})
        async for msg in ws:
            if msg.type == WSMsgType.TEXT or msg.type == WSMsgType.BINARY:
                self.received.append(msg.data)
            elif msg.type == WSMsgType.PONG:
                self.pongs.append(msg.data)
            elif msg.type == WSMsgType.PING:
                await ws.pong(msg.data)
        return ws

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/", self._handle)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", self.port).start()

    def kill(self) -> None:
        """The process dies: connections drop with no close frame."""
        for transport in self.transports:
            if transport is not None:
                transport.abort()

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
