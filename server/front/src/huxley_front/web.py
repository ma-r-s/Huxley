"""The front's HTTP side: invite links, the app's API, the app itself.

Routes (docs/multi-user.md "The front"):

    GET  /join/{token}       a page that signs in with a POST (link previews only GET)
    POST /join/{token}       spends one use of the link (a new person joins with their
                             name and timezone), sets the sign-in cookie, -> /
    GET  /api/me             who's signed in, their allowance, their persona and the others; 401 if nobody
    POST /api/me/persona     their persona, on every device of theirs
    POST /api/me/timezone    the phone's timezone, once; their Huxley restarts with it
    POST /api/me/name        what Huxley calls them; their Huxley restarts with it
    POST /api/feedback       "Report a problem"
    GET  /ws                 the call (proxy.py)
    GET  /privacy            what happens to what people say
    GET  /api/health         {"ok": true}, nothing else
    GET  /*                  the built app (clients/pwa/dist), index.html for app routes

aiohttp's access log is off: it would write invite tokens from URLs.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import structlog
from aiohttp import web

from huxley_front import pages
from huxley_front.admin import serve_admin
from huxley_front.changes import ChangeError, NothingChangesError, apply, parse, plan
from huxley_front.config import PersonaOffer
from huxley_front.db import Database, clean_name, now_utc, token_id, valid_timezone
from huxley_front.people import Units, render_person, settings_path, their_personas
from huxley_front.person_file import PersonFileError, PersonSettings, load_settings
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


def _switching_from(front: FrontState, request: web.Request, person: Person) -> str | None:
    """The name this phone is signed in as, if it's someone else: the page
    says that Start switches it (the owner trying an invite on his phone)."""
    current, reason = _signed_in(front, request)
    if current is not None and reason == "ok" and current.id != person.id:
        return current.name
    return None


def _already_in(front: FrontState, request: web.Request, person: Person) -> bool:
    current, reason = _signed_in(front, request)
    return current is not None and reason == "ok" and current.id == person.id


def _refused(front: FrontState, reason: str) -> web.Response:
    return _no_store(
        web.Response(
            status=410,
            text=pages.join_refused_page(reason, front.cfg.owner_name),
            content_type="text/html",
        )
    )


async def join_get(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    token = request.match_info["token"]
    person, reason = front.db.check_invite(token)
    if person is not None and reason == "ok" and _already_in(front, request, person):
        logger.info("front.join.already_in", person=person.id, token=token_id(token))
        raise web.HTTPSeeOther("/")
    logger.info(
        "front.join.page",
        token=token_id(token),
        reason=reason,
        person=person.id if person is not None else None,
        joining=person is not None and person.status == "invited",
    )
    if person is None or reason != "ok":
        return _refused(front, reason)
    page = pages.join_page(
        token,
        name=person.name,
        joining=person.status == "invited",
        signed_in_as=_switching_from(front, request, person),
    )
    return _no_store(web.Response(text=page, content_type="text/html"))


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
    form = await request.post()
    before, _ = front.db.check_invite(token)
    if before is not None and _already_in(front, request, before):
        # A second tap on Start, or a reload: no second use of the link.
        logger.info("front.join.already_in", person=before.id, token=token_id(token))
        raise web.HTTPSeeOther("/")
    joining = before is not None and before.status == "invited"
    name = clean_name(form.get("name")) if joining else None
    timezone = valid_timezone(form.get("tz")) if joining else None
    if joining and name is None:
        assert before is not None
        logger.info(
            "front.join.refused", token=token_id(token), reason="bad_name", person=before.id
        )
        page = pages.join_page(
            token,
            name=str(form.get("name") or "")[:40],
            joining=True,
            signed_in_as=_switching_from(front, request, before),
            error="Please type a name (up to 40 letters).",
        )
        return _no_store(web.Response(status=400, text=page, content_type="text/html"))
    if joining:
        assert before is not None and name is not None
        # Their files first: if rendering fails nothing is spent, and the
        # retry still joins them (the owner's timezone wins, as in the DB).
        render_person(
            front.cfg,
            replace(before, name=name, timezone=before.timezone or timezone, status="active"),
        )
    person, reason, session = front.db.redeem_invite(
        token, session_days=front.cfg.session_days, name=name, timezone=timezone
    )
    if person is None or reason != "ok":
        logger.info(
            "front.join.refused",
            token=token_id(token),
            reason=reason,
            person=person.id if person is not None else None,
        )
        return _refused(front, reason)
    if joining:
        # Enabled and a start queued, in the background: the app opens
        # now and its first call waits on this ("Waking up your Huxley").
        front.start_now(person.id)
        logger.info(
            "front.join.joined",
            person=person.id,
            renamed=before is not None and before.name != person.name,
            timezone=person.timezone,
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


def _offer(cfg: FrontConfig, name: str) -> PersonaOffer:
    return cfg.persona(name) or PersonaOffer(name, name.replace("_", " ").title(), "")


def _their_settings(front: FrontState, person: Person) -> PersonSettings:
    try:
        return load_settings(settings_path(front.cfg, person.id))
    except PersonFileError as exc:
        logger.warning("front.persona.unread", person=person.id, error=str(exc)[:200])
        return PersonSettings()


def _me(front: FrontState, person: Person) -> dict[str, Any]:
    cfg = front.cfg
    settings = _their_settings(front, person)
    names, persona = their_personas(cfg, settings)
    offers = [_offer(cfg, name) for name in names]
    return {
        "person": {"id": person.id, "name": person.name},
        "allowance": front.db.allowance(person).as_json(),
        "personas": [{"name": p.name, "label": p.label, "blurb": p.blurb} for p in offers],
        # Theirs on every device; `default_persona` too, for apps from before it was.
        "persona": persona,
        "default_persona": persona,
        # The app shows its Skills screen, and the proxy lets it work.
        "manage_skills": settings.manage_skills,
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
    sent = body.get("timezone") if body else None
    name = valid_timezone(sent)
    if name is None:
        logger.info("front.timezone.refused", person=person.id, value=str(sent)[:64])
        return _no_store(web.json_response({"error": "bad_timezone"}, status=400))
    if person.timezone is not None:
        # Once, from the phone: each change would be a fresh "today" for
        # the daily allowance and a restart. Later ones: huxley-users set.
        if name != person.timezone:
            logger.info(
                "front.timezone.kept", person=person.id, timezone=person.timezone, sent=name
            )
        return _no_store(web.json_response({"timezone": person.timezone, "restarting": False}))
    render_person(front.cfg, replace(person, timezone=name))
    person = front.db.update_person(person.id, timezone=name)
    front.db.record_change(person.id, "timezone", None, json.dumps(name), by="them")
    # In the background: the app connects meanwhile, and its call waits
    # for this restart (proxy.py) instead of reaching the old process.
    front.restart_now(person.id)
    logger.info("front.timezone.set", person=person.id, timezone=name)
    return _no_store(web.json_response({"timezone": name, "restarting": True}))


def _set_persona(cfg: FrontConfig, person_id: str, sent: object) -> tuple[str, str, bool, str]:
    """(outcome, was, protected, error) for their pick, in a thread with its own
    connection: a plan renders every persona of theirs, twice. The person is
    read here, under the change lock, so a rename just applied isn't undone."""
    db = Database(cfg.db_path, any_thread=True)
    try:
        person = db.person(person_id)
        if person is None:
            return "unknown", "", False, ""
        try:
            settings = load_settings(settings_path(cfg, person_id))
        except PersonFileError as exc:
            return "file", "", False, str(exc)
        names, current = their_personas(cfg, settings)
        if not isinstance(sent, str) or sent not in names:
            return "unknown", current, settings.protected, ""
        if sent == current:
            return "same", current, settings.protected, ""
        try:
            change = plan(cfg, db, person, parse([f"persona={sent}"]))
        except NothingChangesError:
            return "same", current, settings.protected, ""
        except (ChangeError, PersonFileError) as exc:
            return "file", current, settings.protected, str(exc)
        # Theirs to choose, protected or not: no restart, nothing of Mario's changes
        # (before, any device of theirs could ask for any persona of theirs).
        person = apply(db, cfg, change, by="them")
        if person.status == "active":
            # Their boot persona, for their next start; the running one swaps on connect.
            try:
                render_person(cfg, person)
            except (PersonFileError, OSError) as exc:
                return "unrendered", current, change.protected, str(exc)
        return "set", current, change.protected, ""
    finally:
        db.close()


async def api_persona(request: web.Request) -> web.StreamResponse:
    """Their persona, from the app: the one every device of theirs talks
    to. Written to their person file (a change by them, recorded). No
    restart: each connect asks their Huxley for it and it swaps there."""
    got = await _api_person(request)
    if isinstance(got, web.Response):
        return got
    front, person = got
    body = await _json_body(request)
    sent = body.get("persona") if body else None
    async with front.change_lock(person.id):
        outcome, was, protected, error = await asyncio.to_thread(
            _set_persona, front.cfg, person.id, sent
        )
    if outcome == "unknown":
        logger.info("front.persona.refused", person=person.id, reason="unknown")
        return _no_store(web.json_response({"error": "bad_persona"}, status=400))
    if outcome == "file":
        logger.warning("front.persona.refused", person=person.id, reason="file", error=error[:200])
        return _no_store(web.json_response({"error": "unchangeable"}, status=409))
    if outcome == "same":
        return _no_store(web.json_response({"persona": sent, "changed": False}))
    if outcome == "unrendered":
        # Written: the next connect swaps to it; only their next start's default lags.
        logger.warning("front.persona.unrendered", person=person.id, error=error[:200])
    logger.info("front.persona.set", person=person.id, persona=sent, was=was, protected=protected)
    return _no_store(web.json_response({"persona": sent, "changed": True}))


async def api_name(request: web.Request) -> web.StreamResponse:
    """What Huxley calls them, from the app. Huxley knows it from its
    persona, so a change restarts their Huxley (the app says so); the
    same name again changes nothing."""
    got = await _api_person(request)
    if isinstance(got, web.Response):
        return got
    front, person = got
    body = await _json_body(request)
    name = clean_name(body.get("name") if body else None)
    if name is None:
        logger.info("front.name.refused", person=person.id, by="self", reason="bad_name")
        return _no_store(web.json_response({"error": "bad_name"}, status=400))
    if name == person.name:
        return _no_store(web.json_response({"name": name, "restarting": False}))
    wait = front.rename_wait(person.id)
    if wait > 0:
        # Each rename restarts their Huxley, on a box grandpa's runs on too.
        logger.info("front.name.refused", person=person.id, by="self", reason="too_soon")
        return _no_store(
            web.json_response(
                {"error": "too_soon", "retry_after": round(wait)},
                status=429,
                headers={"Retry-After": str(max(1, round(wait)))},
            )
        )
    render_person(front.cfg, replace(person, name=name))
    old_name = person.name
    person = front.db.update_person(person.id, name=name)
    front.db.record_change(
        person.id, "name", json.dumps(old_name) if old_name else None, json.dumps(name), by="them"
    )
    front.renamed(person.id)
    front.restart_now(person.id)
    logger.info("front.name.set", person=person.id, by="self", length=len(name))
    return _no_store(web.json_response({"name": name, "restarting": True}))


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
    # Its own connection, read in a worker thread: a pass that reads a
    # lot (someone's history, 8 MB at a time) never holds up a call.
    reader = Database(front.db.path, any_thread=True)
    try:
        while True:
            try:
                await asyncio.to_thread(read_all, reader, front.cfg)
            except Exception as exc:  # the loop must outlive one bad pass
                logger.exception("front.spend.loop_failed", error=str(exc)[:200])
            await asyncio.sleep(front.cfg.spend_seconds)
    finally:
        reader.close()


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
        tasks = []
        if read_spend:
            tasks.append(asyncio.create_task(_spend_loop(front)))
        if cfg.admin_bind:
            tasks.append(asyncio.create_task(serve_admin(front)))
        yield
        for task in tasks:
            task.cancel()
        for result in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(result, Exception):
                logger.error("front.task.failed", error=repr(result)[:200])
        await front.close()

    app.cleanup_ctx.append(lifecycle)
    app.router.add_get("/ws", handle_ws)
    app.router.add_get("/join/{token}", join_get)
    app.router.add_post("/join/{token}", join_post)
    app.router.add_get("/api/me", api_me)
    app.router.add_post("/api/me/timezone", api_timezone)
    app.router.add_post("/api/me/name", api_name)
    app.router.add_post("/api/me/persona", api_persona)
    app.router.add_post("/api/feedback", api_feedback)
    app.router.add_get("/api/health", api_health)
    app.router.add_get("/privacy", privacy)
    app.router.add_get("/{path:.*}", static)
    return app
