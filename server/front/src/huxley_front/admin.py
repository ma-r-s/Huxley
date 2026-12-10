"""The owner's People page: everyone, their spend, invites, names, limits.

Its own listener on the box's Tailscale address (`admin_bind`), never
behind the public tunnel: a separate web.Application, so no route of
one answers on the other. Being on the tailnet isn't being the owner
(devices shared from other accounts are on it, and every process and
host-network container on the box can reach the address), so:

- only `admin_peers` (the owner's own devices' tailnet addresses) get an
  answer; the box itself is never one of them;
- Host must be the page's own (DNS rebinding);
- a POST must carry the page's Origin (a site the owner visits can't
  submit a form to it);
- no script at all, and a CSP that says so.

The all-testers monthly cap is not on the page: it stays in front.toml,
so a lost phone can't raise the ceiling on the shared OpenAI credit.
Wipe and restore stay in `huxley-users`.

    GET  /                    everyone, this month, invite, notes
    POST /invite              a new person who hasn't joined yet, and their message
    POST /p/{id}/name         what Huxley calls them
    POST /p/{id}/limits       daily and total allowance
    GET  /p/{id}/revoke       are you sure?
    POST /p/{id}/revoke       signed out, links dead, their Huxley stopped
    GET  /manifest.json, /icon.png   for Add to Home Screen
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
from dataclasses import replace
from html import escape
from importlib import resources
from typing import TYPE_CHECKING
from urllib.parse import quote

import structlog
from aiohttp import web

from huxley_front.db import clean_name, local_day, now_utc, parse_iso
from huxley_front.people import invite, invite_message, render_person
from huxley_front.state import STATE

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person
    from huxley_front.state import FrontState

logger = structlog.get_logger()

RETRY_BIND_SECONDS = 30.0

_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
        "manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # same-origin, not no-referrer: with no-referrer browsers send
    # `Origin: null` on the page's own POSTs and the check below fails.
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}


def admin_hosts(cfg: FrontConfig) -> frozenset[str]:
    return frozenset((f"{cfg.admin_bind}:{cfg.admin_port}", *cfg.admin_hosts))


@web.middleware
async def _guard(
    request: web.Request, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]
) -> web.StreamResponse:
    cfg = request.app[STATE].cfg
    peer = request.remote or ""
    host = request.headers.get("Host", "")
    reason = None
    if peer not in cfg.admin_peers:
        reason = "peer"
    elif host not in admin_hosts(cfg):
        reason = "host"
    elif request.method == "POST" and request.headers.get("Origin") not in {
        f"http://{h}" for h in admin_hosts(cfg)
    }:
        reason = "origin"
    if reason is not None:
        logger.warning(
            "front.admin.refused",
            reason=reason,
            peer=peer,
            host=host[:80],
            origin=request.headers.get("Origin", "")[:80],
            method=request.method,
            path=request.path[:80],
        )
        return web.Response(status=403, text="forbidden\n")
    response = await handler(request)
    for key, value in _HEADERS.items():
        response.headers.setdefault(key, value)
    return response


# -- the page ---------------------------------------------------------------

_STYLE = """
:root { color-scheme: light dark; }
body { font: 17px/1.45 -apple-system, system-ui, sans-serif; margin: 0;
  background: #0f1115; color: #e9e9ee; }
main { max-width: 36rem; margin: 0 auto; padding: 1.25rem 1rem 3rem; }
h1 { font-size: 1.7rem; margin: .5rem 0 .25rem; }
h2 { font-size: 1.15rem; margin: 0; }
.muted, small { color: #9a9caa; }
.month { margin: 0 0 1.25rem; }
.card { background: #181b22; border-radius: 1rem; padding: 1rem; margin: 0 0 .9rem; }
.row { display: flex; gap: .5rem; align-items: center; margin-top: .6rem; }
.row input { flex: 1; min-width: 0; }
input, textarea { font: inherit; box-sizing: border-box; padding: .55rem .75rem;
  border-radius: .6rem; border: 1px solid #3a3d47; background: #0f1115; color: #e9e9ee; }
textarea { width: 100%; }
button, .button { font: inherit; font-weight: 600; padding: .55rem 1rem; border: 0;
  border-radius: 999px; background: #e9e9ee; color: #0f1115; text-decoration: none;
  display: inline-block; }
.danger { background: #5a1f24; color: #ffd9dc; }
.tag { font-size: .8rem; padding: .1rem .5rem; border-radius: 999px; background: #2a2e38; }
.note { border-left: 3px solid #3a3d47; padding-left: .75rem; margin: .75rem 0; }
.error { color: #ff9b9b; }
a { color: #8fb4ff; }
"""

_HEAD = (
    '<meta name=viewport content="width=device-width,initial-scale=1">'
    '<meta name=robots content="noindex">'
    '<link rel=manifest href="/manifest.json">'
    '<link rel=apple-touch-icon href="/icon.png">'
    '<meta name=apple-mobile-web-app-title content="People">'
    '<meta name=apple-mobile-web-app-capable content="yes">'
)


def _page(title: str, body: str) -> web.Response:
    html = (
        f"<!doctype html><html lang=en><head><meta charset=utf-8>{_HEAD}"
        f"<title>{escape(title)}</title><style>{_STYLE}</style></head>"
        f"<body><main>{body}</main></body></html>"
    )
    return web.Response(text=html, content_type="text/html")


def _money(usd: float) -> str:
    return f"${usd:.2f}" if usd >= 0.01 or usd == 0 else f"${usd:.3f}"


def _when(text: str | None) -> str:
    if not text:
        return "never"
    local = parse_iso(text).astimezone()  # the box's timezone
    if local.date() == now_utc().astimezone().date():
        return f"today {local:%H:%M}"
    return f"{local:%b %d, %H:%M}"


def _person_card(front: FrontState, person: Person) -> str:
    db = front.db
    rows = [r for r in db.spend_rows() if r.person_id == person.id]
    today = local_day(person.timezone, now_utc())
    today_usd = sum(r.usd for r in rows if r.day == today)
    total_usd = sum(r.usd for r in rows)
    replies = sum(r.replies for r in rows)
    pid = escape(person.id)
    name = escape(person.name) if person.name else "<span class=muted>(no name yet)</span>"
    status = {
        "active": "",
        "invited": " <span class=tag>invited, not joined yet</span>",
        "revoked": " <span class=tag>revoked</span>",
    }.get(person.status, f" <span class=tag>{escape(person.status)}</span>")
    head = f'<h2 id="p-{pid}">{name}{status}</h2><small>{pid} · last seen {_when(person.last_seen_at)}</small>'
    if person.status == "revoked":
        return f"<section class=card>{head}</section>"
    spend = (
        f"<p>{_money(today_usd)} today of {_money(person.daily_usd)} · "
        f"{_money(total_usd)} of {_money(person.total_usd)} in all · {replies} replies</p>"
    )
    rename = (
        f'<form method=post action="/p/{pid}/name" class=row>'
        f'<input name=name value="{escape(person.name)}" maxlength=40 aria-label="Name" required>'
        "<button>Rename</button></form>"
    )
    limits = (
        f'<form method=post action="/p/{pid}/limits" class=row>'
        f'<small>Day $</small><input name=daily inputmode=decimal value="{person.daily_usd:g}" aria-label="Daily allowance">'
        f'<small>All $</small><input name=total inputmode=decimal value="{person.total_usd:g}" aria-label="Total allowance">'
        "<button>Save</button></form>"
    )
    revoke = f'<p><a href="/p/{pid}/revoke" class=muted>Revoke</a></p>'
    return f"<section class=card>{head}{spend}{rename}{limits}{revoke}</section>"


async def people_page(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    cfg = front.cfg
    people = front.db.people()
    cards = "".join(_person_card(front, p) for p in people) or "<p>Nobody yet.</p>"
    invite_form = (
        "<section class=card><h2>Invite someone</h2>"
        "<p class=muted>They type their own name when they open the link; yours is just a hint.</p>"
        "<form method=post action=/invite>"
        '<div class=row><input name=name maxlength=40 placeholder="Their name (optional)" aria-label="Name"></div>'
        "<div class=row><small>Day $</small>"
        f'<input name=daily inputmode=decimal value="{cfg.daily_usd:g}" aria-label="Daily allowance">'
        f'<small>All $</small><input name=total inputmode=decimal value="{cfg.total_usd:g}" aria-label="Total allowance"></div>'
        "<div class=row><button>Make an invite</button></div></form></section>"
    )
    notes = front.db.feedback(10)
    notes_html = ""
    if notes:
        items = "".join(
            f"<div class=note><small>{escape(_when(str(n['at'])))} · {escape(str(n['person_id']))}"
            f" · {escape(str(n['persona'] or '-'))}</small><br>{escape(str(n['note']))}</div>"
            for n in notes
        )
        notes_html = f"<section class=card><h2>Reported problems</h2>{items}</section>"
    caregiver = (
        f'<p><a href="{escape(cfg.caregiver_url)}">Grandpa\'s walkie: the caregiver page</a></p>'
        if cfg.caregiver_url
        else ""
    )
    month = (
        f"<p class='month muted'>This month, everyone: {_money(front.db.month_usd())} "
        f"of {_money(cfg.monthly_all_usd)}</p>"
    )
    return _page("People", f"<h1>People</h1>{month}{cards}{invite_form}{notes_html}{caregiver}")


def _error(message: str) -> web.Response:
    response = _page(
        "People", f'<h1>People</h1><p class=error>{escape(message)}</p><p><a href="/">Back</a></p>'
    )
    response.set_status(400)
    return response


def _allowance(value: object, cfg: FrontConfig) -> float | None:
    """A dollar amount from a form: 0 to the monthly cap (more is pointless)."""
    try:
        amount = float(str(value).strip().lstrip("$"))
    except ValueError:
        return None
    if not math.isfinite(amount) or amount < 0 or amount > cfg.monthly_all_usd:
        return None
    return round(amount, 2)


def _found(front: FrontState, request: web.Request) -> Person:
    person = front.db.person(request.match_info["id"])
    if person is None:
        raise web.HTTPNotFound
    return person


async def make_invite(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    cfg = front.cfg
    form = await request.post()
    raw_name = str(form.get("name") or "").strip()
    hint = clean_name(raw_name) if raw_name else None
    if raw_name and hint is None:
        return _error("That name can't be used: one line, up to 40 characters.")
    daily = _allowance(form.get("daily", cfg.daily_usd), cfg)
    total = _allowance(form.get("total", cfg.total_usd), cfg)
    if daily is None or total is None:
        return _error(f"Allowances are dollar amounts from 0 to {cfg.monthly_all_usd:g}.")
    person, token = invite(cfg, front.db, name=hint, daily_usd=daily, total_usd=total)
    logger.info(
        "front.admin.invited",
        person=person.id,
        peer=request.remote,
        hint=hint is not None,
        daily_usd=daily,
        total_usd=total,
    )
    message = invite_message(cfg, person, token)
    who = escape(hint) if hint else "them"
    body = (
        "<h1>Invite ready</h1>"
        f"<p>Send this to {who}. It works on up to {cfg.invite_uses} phones for "
        f"{cfg.invite_days} days. This is the only time it's shown.</p>"
        f"<textarea readonly rows=9>{escape(message)}</textarea>"
        "<div class=row>"
        f'<a class=button href="sms:&amp;body={escape(quote(message))}">Text message</a>'
        f'<a class=button href="https://wa.me/?text={escape(quote(message))}">WhatsApp</a>'
        "</div>"
        "<p class=muted>Or press and hold the text to copy it.</p>"
        '<p><a href="/">Back to People</a></p>'
    )
    return _page("Invite ready", body)


async def rename(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    form = await request.post()
    name = clean_name(form.get("name"))
    if name is None:
        return _error("That name can't be used: one line, up to 40 characters.")
    if name != person.name and person.status != "revoked":
        now = None
        if person.status == "active":
            # Their files first: a failed render changes nothing.
            render_person(front.cfg, replace(person, name=name))
        person = front.db.update_person(person.id, name=name)
        if person.status == "active":
            now = front.restart_soon(person.id)
        logger.info(
            "front.name.set",
            person=person.id,
            by="owner",
            peer=request.remote,
            length=len(name),
            restarted_now=now,
        )
    raise web.HTTPSeeOther(f"/#p-{person.id}")


async def limits(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    cfg = front.cfg
    person = _found(front, request)
    form = await request.post()
    daily = _allowance(form.get("daily"), cfg)
    total = _allowance(form.get("total"), cfg)
    if daily is None or total is None:
        return _error(f"Allowances are dollar amounts from 0 to {cfg.monthly_all_usd:g}.")
    front.db.update_person(person.id, daily_usd=daily, total_usd=total)
    logger.info(
        "front.admin.limits",
        person=person.id,
        peer=request.remote,
        daily_usd=daily,
        total_usd=total,
        was_daily_usd=person.daily_usd,
        was_total_usd=person.total_usd,
    )
    raise web.HTTPSeeOther(f"/#p-{person.id}")


async def revoke_confirm(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    pid = escape(person.id)
    who = escape(person.name or person.id)
    body = (
        f"<h1>Revoke {who}?</h1>"
        "<p>Signed out on every phone now, their links stop working, their Huxley stops. "
        "Their conversations stay until you wipe them (huxley-users wipe).</p>"
        f'<form method=post action="/p/{pid}/revoke"><button class=danger>Revoke {who}</button></form>'
        '<p><a href="/">Cancel</a></p>'
    )
    return _page(f"Revoke {person.name or person.id}?", body)


async def revoke(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    front.db.revoke(person.id)
    front.restart_after_call.discard(person.id)
    await front.units.astop_disable(person.id)
    logger.info("front.admin.revoked", person=person.id, peer=request.remote, was=person.status)
    raise web.HTTPSeeOther(f"/#p-{person.id}")


async def manifest(request: web.Request) -> web.StreamResponse:
    body = {
        "name": "Huxley People",
        "short_name": "People",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0f1115",
        "theme_color": "#0f1115",
        "icons": [{"src": "/icon.png", "sizes": "180x180", "type": "image/png"}],
    }
    return web.Response(text=json.dumps(body), content_type="application/manifest+json")


async def icon(request: web.Request) -> web.StreamResponse:
    data = resources.files("huxley_front").joinpath("people-icon.png").read_bytes()
    return web.Response(body=data, content_type="image/png")


def build_admin_app(front: FrontState) -> web.Application:
    app = web.Application(middlewares=[_guard], client_max_size=16 * 1024)
    app[STATE] = front
    app.router.add_get("/", people_page)
    app.router.add_post("/invite", make_invite)
    app.router.add_post("/p/{id}/name", rename)
    app.router.add_post("/p/{id}/limits", limits)
    app.router.add_get("/p/{id}/revoke", revoke_confirm)
    app.router.add_post("/p/{id}/revoke", revoke)
    app.router.add_get("/manifest.json", manifest)
    app.router.add_get("/icon.png", icon)
    return app


async def serve_admin(front: FrontState) -> None:
    """Listen on `admin_bind:admin_port` until cancelled. A failed bind
    (tailscaled not up yet after a power cut) is retried every 30 s and
    never holds up or takes down the public side."""
    cfg = front.cfg
    bind = f"{cfg.admin_bind}:{cfg.admin_port}"
    runner = web.AppRunner(build_admin_app(front), access_log=None)
    await runner.setup()
    try:
        while True:
            site = web.TCPSite(runner, cfg.admin_bind, cfg.admin_port)
            try:
                await site.start()
            except Exception as exc:  # any bind failure: retry, never die quietly
                logger.warning("front.admin.bind_failed", bind=bind, error=repr(exc)[:160])
                await site.stop()  # unregistered, or the runner keeps one per try
                await asyncio.sleep(RETRY_BIND_SECONDS)
                continue
            logger.info("front.admin.listening", bind=bind, peers=len(cfg.admin_peers))
            await asyncio.Event().wait()
    finally:
        with contextlib.suppress(Exception):
            await runner.cleanup()
