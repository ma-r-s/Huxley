"""Updates and logs for a companion app (T1.67).

A companion app runs on the user's own phone, beside or instead of the
hardware client. Nobody near the user can service it, so it looks after
itself through this server: it asks what it should be running, downloads
that, and hands in its log when asked. Gated by the device token (the app
is a voice client and holds it), never by address: it comes through the
Cloudflare tunnel, where every request arrives from loopback.

- `GET /companion/manifest.json`: the offered build, if any, and the id of
  the log somebody wants, if any.
- `GET /companion/<version_code>.apk?from=<offset>`: the offered build's
  file from there on, at most CHUNK_BYTES: on a weak mobile link a whole
  file would be cut off and start over.
- `GET /companion/log?id=&part=&parts=&data=`: one slice of a gzipped log,
  base64url. GET because websockets refuses bodies; slices because the
  tunnel refuses long URLs.

No admin route: the operator writes the files in the directory over ssh
(`clients/hotspot-keeper/ota.sh`). The phone itself refuses a build not
signed with the app's own key or older than the one it runs, so this
server can't make it run anything else.

Wire contract: docs/protocol.md "HTTP: /companion".
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import re
from http import HTTPStatus
from typing import TYPE_CHECKING
from urllib.parse import parse_qs

import structlog

from huxley.server.auth import (
    HeaderLookup,
    bearer_token_state,
    configured_token,
    forwarded_for,
)
from huxley.server.firmware import HttpAnswer

if TYPE_CHECKING:
    from pathlib import Path

    from pydantic import SecretStr

logger = structlog.get_logger()

COMPANION_PREFIX = "/companion/"
MANIFEST_PATH = "/companion/manifest.json"
LOG_PATH = "/companion/log"
OFFER_FILE = "offer.json"  # {"version_code": 24}
WANT_LOG_FILE = "want-log"  # the id the log should come back with
LOGS_DIR = "logs"
_APK = re.compile(r"/companion/([1-9][0-9]{0,8})\.apk")
# Names a file, so no separators and no dots.
_LOG_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
CHUNK_BYTES = 256 * 1024
MAX_PART_BYTES = 12 * 1024
MAX_PARTS = 64
# The app sends one a day by itself: about two months, then the oldest go.
MAX_LOG_FILES = 400


def is_companion_path(path: str) -> bool:
    return path.startswith(COMPANION_PREFIX)


def _answer(status: HTTPStatus, payload: dict[str, object]) -> HttpAnswer:
    return HttpAnswer(status, (json.dumps(payload) + "\n").encode())


def _not_found() -> HttpAnswer:
    return _answer(HTTPStatus.NOT_FOUND, {"error": "not found"})


class CompanionService:
    """The `/companion/*` routes over one directory."""

    def __init__(self, directory: Path, device_token: SecretStr | None) -> None:
        self._dir = directory
        self._token = configured_token(device_token)

    async def http(self, path: str, query: str, headers: HeaderLookup, remote: str) -> HttpAnswer:
        remote = forwarded_for(headers) or remote
        state = bearer_token_state(headers, self._token)
        if state != "valid":
            reason = "unconfigured" if self._token is None else state
            logger.warning("companion.refused", reason=reason, path=path[:64], remote=remote)
            return HttpAnswer(
                HTTPStatus.UNAUTHORIZED,
                b'{"error": "device token required"}\n',
                headers=(("WWW-Authenticate", "Bearer"),),
            )
        if path == MANIFEST_PATH:
            return await asyncio.to_thread(self._manifest)
        if path == LOG_PATH:
            return await asyncio.to_thread(self._take_log, query)
        match = _APK.fullmatch(path)
        if match is not None:
            return await asyncio.to_thread(self._apk, int(match[1]), query, remote)
        return _not_found()

    def _offered(self) -> int | None:
        """The offered version code, None when there is none (or it is
        unreadable: logged, never guessed)."""
        try:
            raw = (self._dir / OFFER_FILE).read_text()
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as exc:
            logger.error("companion.offer_unreadable", error=str(exc))
            return None
        try:
            code = json.loads(raw)["version_code"]
        except (ValueError, KeyError, TypeError) as exc:
            logger.error("companion.offer_unreadable", error=f"{type(exc).__name__}: {exc}")
            return None
        if not isinstance(code, int) or isinstance(code, bool) or code < 1:
            logger.error("companion.offer_unreadable", error="bad version_code")
            return None
        return code

    def _wanted_log(self) -> str | None:
        try:
            wanted = (self._dir / WANT_LOG_FILE).read_text().strip()
        except (OSError, UnicodeDecodeError):
            return None
        return wanted if _LOG_ID.fullmatch(wanted) else None

    def _manifest(self) -> HttpAnswer:
        payload: dict[str, object] = {"app": None, "log": self._wanted_log()}
        code = self._offered()
        if code is not None:
            try:
                body = (self._dir / f"{code}.apk").read_bytes()
            except OSError as exc:
                logger.error("companion.apk_unreadable", version_code=code, error=str(exc))
            else:
                payload["app"] = {
                    "version_code": code,
                    "url": f"{COMPANION_PREFIX}{code}.apk",
                    "size": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(),
                }
        logger.debug("companion.manifest", offered=code, wanted_log=payload["log"])
        return _answer(HTTPStatus.OK, payload)

    def _apk(self, code: int, query: str, remote: str) -> HttpAnswer:
        try:
            start = int(parse_qs(query, max_num_fields=8).get("from", ["0"])[0])
        except ValueError:
            start = -1
        if code != self._offered():
            logger.warning("companion.apk_refused", version_code=code, remote=remote)
            return _not_found()
        try:
            with (self._dir / f"{code}.apk").open("rb") as file:
                size = file.seek(0, 2)
                if not 0 <= start < size:
                    return _answer(HTTPStatus.BAD_REQUEST, {"error": "bad offset"})
                file.seek(start)
                body = file.read(CHUNK_BYTES)
        except OSError as exc:
            logger.error("companion.apk_unreadable", version_code=code, error=str(exc))
            return _not_found()
        logger.info(
            "companion.apk_served", version_code=code, start=start, bytes=len(body), size=size
        )
        return HttpAnswer(
            HTTPStatus.OK,
            body,
            content_type="application/vnd.android.package-archive",
            long_send=True,
        )

    def _take_log(self, query: str) -> HttpAnswer:
        bad = _answer(HTTPStatus.BAD_REQUEST, {"error": "bad log part"})
        try:
            fields = parse_qs(query, max_num_fields=8)
            log_id = fields["id"][0]
            part, parts = int(fields["part"][0]), int(fields["parts"][0])
            data = base64.b64decode(fields["data"][0], altchars=b"-_", validate=True)
        except (KeyError, ValueError, binascii.Error):
            logger.warning("companion.log_refused", reason="bad_part")
            return bad
        if (
            _LOG_ID.fullmatch(log_id) is None
            or not 0 <= part < parts <= MAX_PARTS
            or not 0 < len(data) <= MAX_PART_BYTES
        ):
            logger.warning("companion.log_refused", reason="bad_part")
            return bad
        logs = self._dir / LOGS_DIR
        try:
            logs.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Slices of one gzip file: `cat <id>.*` in name order is the log.
            # A first slice starts it over: a retry can have another count.
            if part == 0:
                for old in logs.glob(f"{log_id}.*"):
                    old.unlink(missing_ok=True)
            (logs / f"{log_id}.{part:02d}-{parts:02d}").write_bytes(data)
            files = sorted(logs.iterdir(), key=lambda f: f.stat().st_mtime)
            for old in files[: max(0, len(files) - MAX_LOG_FILES)]:
                old.unlink(missing_ok=True)
        except OSError as exc:
            logger.error("companion.log_write_failed", log_id=log_id, error=str(exc))
            return _answer(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "not stored"})
        if part == parts - 1:
            logger.info("companion.log_received", log_id=log_id, parts=parts)
            if self._wanted_log() == log_id:
                (self._dir / WANT_LOG_FILE).unlink(missing_ok=True)
        return _answer(HTTPStatus.OK, {"ok": True})
