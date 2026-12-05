"""The front's HTTP side: invite links, the app's API, the app itself.

Routes (docs/multi-user.md "The front"):

    GET  /join/{token}       a page that signs in with a POST (link previews only GET)
    POST /join/{token}       spends one use of the link, sets the sign-in cookie, -> /
    GET  /api/me             who's signed in, their allowance and personas; 401 if nobody
    POST /api/me/timezone    the phone's timezone, once; their Huxley restarts with it
    POST /api/feedback       "Report a problem"
    GET  /ws                 the call (proxy.py)
    GET  /privacy            what happens to what people say
    GET  /api/health         {"ok": true}, nothing else
    GET  /*                  the built app (clients/pwa/dist), index.html for app routes

aiohttp's access log is off: it would write invite tokens from URLs.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from aiohttp import web

from huxley_front import pages
from huxley_front.db import Database, now_utc, token_id
from huxley_front.people import Units, render_person
from huxley_front.proxy import handle_ws
from huxley_front.spend import read_all
from huxley_front.state import COOKIE, STATE, FrontState, origin_ok, origin_seen

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person

logger = structlog.get_logger()

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    # Not no-referrer: with it browsers send `Origin: null` on the app's
    # own POSTs. same-origin still sends nothing to other sites.
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
}


@web.middleware
async def _headers(
    request: web.Request, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]
) -> web.StreamResponse:
    cfg = request.app[STATE].cfg
    if cfg.secure_cookies and request.headers.get("X-Forwarded-Proto") == "http":
        # Plain http at Cloudflare's edge (the zone doesn't force https):
        # the sign-in would fail there (wrong origin, a Secure cookie).
        # 308 keeps a POST a POST.
        raise web.HTTPPermanentRedirect(f"{cfg.public_origin}{request.rel_url}")
    response = await handler(request)
    if not response.prepared:
        for key, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        if cfg.secure_cookies:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


def _no_store(response: web.Response) -> web.Response:
    response.headers["Cache-Control"] = "no-store"
    return response


def _set_cookie(response: web.StreamResponse, cfg: FrontConfig, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=cfg.session_days * 86400,
        path="/",
        httponly=True,
        secure=cfg.secure_cookies,
        samesite="Lax",
    )


def _signed_in(front: FrontState, request: web.Request) -> tuple[Person | None, str]:
    return front.db.session_person(front.session_token(request))


# -- invite links ---------------------------------------------------------


async def join_get(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    token = request.match_info["token"]
    person, reason = front.db.check_invite(token)
    current, current_reason = _signed_in(front, request)
    if (
        current is not None
        and current_reason == "ok"
        and person is not None
        and current.id == person.id
    ):
        logger.info("front.join.already_in", person=person.id, token=token_id(token))
        raise web.HTTPSeeOther("/")
    logger.info(
        "front.join.page",
        token=token_id(token),
        reason=reason,
        person=person.id if person is not None else None,
    )
    if person is None or reason != "ok":
        return _no_store(
            web.Response(
                status=410,
                text=pages.join_refused_page(reason, front.cfg.owner_name),
                content_type="text/html",
            )
        )
    return _no_store(
        web.Response(text=pages.join_page(person.name, token), content_type="text/html")
    )


async def join_post(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    token = request.match_info["token"]
    if not origin_ok(request, front.cfg):
        logger.warning(
            "front.join.refused",
            token=token_id(token),
            reason="origin",
            origin=origin_seen(request),
        )
        return web.Response(status=403, text="forbidden\n")
    person, reason, session = front.db.redeem_invite(token, session_days=front.cfg.session_days)
    if person is None or reason != "ok":
        logger.info(
            "front.join.refused",
            token=token_id(token),
            reason=reason,
            person=person.id if person is not None else None,
        )
        return _no_store(
            web.Response(
                status=410,
                text=pages.join_refused_page(reason, front.cfg.owner_name),
                content_type="text/html",
            )
        )
    logger.info(
        "front.join.redeemed",
        person=person.id,
        token=token_id(token),
        uses=front.db.invite_uses(token),
        ua=request.headers.get("User-Agent", "")[:120],
    )
    response = web.HTTPSeeOther("/")
    _set_cookie(response, front.cfg, session)
    raise response


# -- the app's API --------------------------------------------------------


def _me(front: FrontState, person: Person) -> dict[str, Any]:
    cfg = front.cfg
    return {
        "person": {"id": person.id, "name": person.name},
        "allowance": front.db.allowance(person).as_json(),
        "personas": [{"name": p.name, "label": p.label, "blurb": p.blurb} for p in cfg.personas],
        "default_persona": cfg.default_persona,
        "timezone": person.timezone,
        "privacy_url": "/privacy",
    }


async def api_me(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    session = front.session_token(request)
    person, reason = front.db.session_person(session)
    if person is None or reason != "ok":
        if reason != "no_cookie":
            logger.info("front.auth.refused", path="/api/me", reason=reason)
        return _no_store(web.json_response({"error": reason}, status=401))
    response = _no_store(web.json_response(_me(front, person)))
    # Sliding sign-in: a day of use pushes the end out again.
    expires = front.db.session_expires(session)
    full = timedelta(days=front.cfg.session_days)
    if expires is not None and expires - now_utc() < full - timedelta(days=1):
        front.db.extend_session(session, days=front.cfg.session_days)
        _set_cookie(response, front.cfg, session)
    front.db.touch_person(person.id)
    return response


async def _json_body(request: web.Request) -> dict[str, Any] | None:
    try:
        body = await request.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


async def _api_person(request: web.Request) -> tuple[FrontState, Person] | web.Response:
    front = request.app[STATE]
    if not origin_ok(request, front.cfg):
        logger.warning(
            "front.auth.refused", path=request.path, reason="origin", origin=origin_seen(request)
        )
        return web.Response(status=403, text="forbidden\n")
    person, reason = _signed_in(front, request)
    if person is None or reason != "ok":
        logger.info("front.auth.refused", path=request.path, reason=reason)
        return _no_store(web.json_response({"error": reason}, status=401))
    return front, person


async def api_timezone(request: web.Request) -> web.StreamResponse:
    got = await _api_person(request)
    if isinstance(got, web.Response):
        return got
    front, person = got
    body = await _json_body(request)
    name = body.get("timezone") if body else None
    valid = isinstance(name, str) and 0 < len(name) <= 64
    if valid:
        try:
            ZoneInfo(str(name))
        except (ZoneInfoNotFoundError, ValueError):
            valid = False
    if not valid:
        logger.info("front.timezone.refused", person=person.id, value=str(name)[:64])
        return _no_store(web.json_response({"error": "bad_timezone"}, status=400))
    assert isinstance(name, str)
    if person.timezone is not None:
        # Once, from the phone: each change would be a fresh "today" for
        # the daily allowance and a restart. Later ones: huxley-users set.
        if name != person.timezone:
            logger.info(
                "front.timezone.kept", person=person.id, timezone=person.timezone, sent=name
            )
        return _no_store(web.json_response({"timezone": person.timezone, "restarting": False}))
    person = front.db.update_person(person.id, timezone=name)
    render_person(front.cfg, person)
    # In the background: the app connects meanwhile, and its call waits
    # for this restart (proxy.py) instead of reaching the old process.
    front.restarts[person.id] = asyncio.create_task(front.units.arestart(person.id))
    logger.info("front.timezone.set", person=person.id, timezone=name)
    return _no_store(web.json_response({"timezone": name, "restarting": True}))


async def api_feedback(request: web.Request) -> web.StreamResponse:
    got = await _api_person(request)
    if isinstance(got, web.Response):
        return got
    front, person = got
    body = await _json_body(request) or {}
    note = body.get("note")
    persona = body.get("persona")
    turn = body.get("turn_id")
    if not isinstance(note, str) or not note.strip() or len(note) > 2000:
        return _no_store(web.json_response({"error": "bad_note"}, status=400))
    persona_s = persona[:32] if isinstance(persona, str) else None
    turn_s = turn[:64] if isinstance(turn, str) else None
    front.db.add_feedback(person.id, note=note.strip(), persona=persona_s, turn_id=turn_s)
    logger.info(
        "front.feedback",
        person=person.id,
        persona=persona_s,
        turn_id=turn_s,
        note=note.strip()[:500],
    )
    return _no_store(web.json_response({"ok": True}))


async def api_health(request: web.Request) -> web.StreamResponse:
    return _no_store(web.json_response({"ok": True}))


async def privacy(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    return web.Response(text=pages.privacy_page(front.cfg.owner_name), content_type="text/html")


# -- the app --------------------------------------------------------------


# The app tells "served by the front" from this tag, so a failed /api/me
# on bad cellular shows "can't reach" and never the developer workbench.
FRONT_META = '<meta name="huxley-front" content="1">'


def _index_html(index: Path) -> str:
    html = index.read_text(encoding="utf-8")
    head = html.find("<head>")
    if head < 0:
        return FRONT_META + html
    cut = head + len("<head>")
    return html[:cut] + FRONT_META + html[cut:]


async def static(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    dist = front.cfg.web_dist.resolve()
    rel = request.match_info.get("path", "")
    index = dist / "index.html"
    if rel and rel != "index.html":
        target = (dist / rel).resolve()
        if target.is_relative_to(dist) and target.is_file():
            response = web.FileResponse(target)
            if rel.startswith("assets/"):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.headers["Cache-Control"] = "no-cache"
            return response
        if "." in rel.rsplit("/", 1)[-1]:
            raise web.HTTPNotFound
    if not index.is_file():
        return web.Response(status=503, text=pages.no_app_page(), content_type="text/html")
    page = web.Response(text=_index_html(index), content_type="text/html")
    page.headers["Cache-Control"] = "no-cache"
    return page


# -- the process ----------------------------------------------------------


async def _spend_loop(front: FrontState) -> None:
    while True:
        try:
            read_all(front.db, front.cfg)
        except Exception as exc:  # the loop must outlive one bad pass
            logger.exception("front.spend.loop_failed", error=str(exc)[:200])
        await asyncio.sleep(front.cfg.spend_seconds)


def build_app(
    cfg: FrontConfig,
    *,
    db: Database | None = None,
    units: Units | None = None,
    read_spend: bool = True,
) -> web.Application:
    app = web.Application(middlewares=[_headers], client_max_size=64 * 1024)
    front = FrontState(cfg=cfg, db=db or Database(cfg.db_path), units=units or Units(cfg))
    app[STATE] = front

    async def lifecycle(app: web.Application) -> AsyncIterator[None]:
        task = asyncio.create_task(_spend_loop(front)) if read_spend else None
        yield
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await front.close()

    app.cleanup_ctx.append(lifecycle)
    app.router.add_get("/ws", handle_ws)
    app.router.add_get("/join/{token}", join_get)
    app.router.add_post("/join/{token}", join_post)
    app.router.add_get("/api/me", api_me)
    app.router.add_post("/api/me/timezone", api_timezone)
    app.router.add_post("/api/feedback", api_feedback)
    app.router.add_get("/api/health", api_health)
    app.router.add_get("/privacy", privacy)
    app.router.add_get("/{path:.*}", static)
    return app
