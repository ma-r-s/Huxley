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

The monthly cap for everyone is not on the page: it stays in front.toml,
so a lost phone can't raise the ceiling on the shared OpenAI credit.
Wipe stays in `huxley-users`.

    GET  /                    everyone, this month, invite, notes
    POST /invite              a new person who hasn't joined yet, and their message
    POST /p/{id}/name         what Huxley calls them
    POST /p/{id}/limits       daily and total allowance
    GET  /p/{id}              one person, all of it, as tiles (person_page.py)
    GET  /p/{id}/set?key=K    a form for one setting
    POST /p/{id}/plan         what it would change (nothing written)
    POST /p/{id}/set          apply what was shown, render, restart once idle
    POST /p/{id}/restart      once idle (now=1: anyway)
    POST /p/{id}/link         a new link to send them
    POST /p/{id}/restore      active (or invited) again, and a new link
    POST /p/{id}/firmware     offer a build the Pi has (after a confirm), or withdraw
    POST /p/{id}/wifi         the walkie's networks (adding one stays in the terminal)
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

import aiohttp
import structlog
from aiohttp import web

from huxley_front.changes import ChangeError, NothingChangesError, apply, parse, plan, read_raw
from huxley_front.db import ELSEWHERE, Database, clean_name, local_day, now_utc, parse_iso
from huxley_front.design import FONT_CSP, THEME_COLOR, page
from huxley_front.idle import check
from huxley_front.ops import SECRET_HEADER, OpsError, connect_secret
from huxley_front.people import invite, invite_message, render_person, settings_path
from huxley_front.person_file import PersonFileError
from huxley_front.person_page import CSS as PERSON_CSS
from huxley_front.person_page import (
    DONE,
    assignment,
    cap,
    confirm_page,
    current,
    find_unit,
    firmware_status,
    gather,
    link,
    meter,
    money,
    plan_digest,
    plan_page,
    settable,
    setting_form,
    wifi_page,
)
from huxley_front.person_page import body as person_body
from huxley_front.state import STATE
from huxley_front.walkie import WalkieError, call, console

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person
    from huxley_front.state import FrontState

logger = structlog.get_logger()

RETRY_BIND_SECONDS = 30.0

_HEADERS = {
    "Content-Security-Policy": (
        f"default-src 'none'; {FONT_CSP}; img-src 'self'; "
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
    elif (
        request.method == "GET"
        and request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")
        and request.headers.get("Sec-Fetch-Mode") != "navigate"
    ):
        # Another site's <img> or fetch: a person page costs systemctl,
        # docker, /health and a log read, so only a click gets one.
        reason = "fetch"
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

# The People page's own pieces on top of design.CSS: numbers as numbers,
# a meter per allowance, edits folded away until asked for.
_CSS = """
h1.title { margin-top: 4px; }
.num { font-family: var(--hux-serif); font-weight: 400; line-height: 1; letter-spacing: -.01em;
  font-variant-numeric: tabular-nums; }
.of { color: var(--hux-fg-dim); font-size: 13px; }
.meter { height: 6px; border-radius: 999px; background: var(--hux-fg-faint);
  border: 1px solid var(--hux-fg-line); overflow: hidden; }
.meter i { display: block; height: 100%; border-radius: inherit; background: var(--hux-fg);
  box-shadow: 0 0 10px color-mix(in oklab, var(--hux-fg) 50%, transparent); }
.meter.full i { background: repeating-linear-gradient(135deg, var(--hux-fg) 0 6px,
  color-mix(in oklab, var(--hux-fg) 60%, transparent) 6px 12px); }
.month .figure { display: flex; align-items: baseline; gap: 10px; }
.month .num { font-size: 56px; }
.month .meter { height: 10px; }
.counts { display: flex; gap: 18px; }
.counts b { font-family: var(--hux-serif); font-weight: 400; font-size: 22px; margin-right: 4px; }
.who { display: flex; align-items: center; gap: 12px; }
.who .dot { margin-top: 2px; }
.who h2 { font-family: var(--hux-serif); font-weight: 400; font-size: 28px; line-height: 1.05;
  margin: 0 0 4px; overflow-wrap: anywhere; }
.tiles { display: grid; grid-template-columns: 1fr 1fr .7fr; gap: 8px; }
.tiles.two { grid-template-columns: 1fr 1fr; }
.tile { border: 1px solid var(--hux-fg-line); border-radius: 14px; padding: 10px 11px;
  display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.tile .num { font-size: 30px; }
.tile .eyebrow { font-size: 10px; }
.person.revoked { opacity: .6; }
details.edit > summary { list-style: none; align-self: flex-start; }
details.edit > summary::-webkit-details-marker { display: none; }
details.edit[open] > summary { background: var(--hux-fg-faint); border-color: var(--hux-fg); }
.edit-body { display: flex; flex-direction: column; gap: 18px; margin-top: 14px; }
details.edit form { display: flex; flex-direction: column; gap: 10px; }
.row { display: flex; gap: 10px; align-items: flex-end; }
.row > .field { flex: 1; min-width: 0; }
.row .btn { flex: 0 0 auto; align-self: flex-end; padding: 15px 18px; }
.revoke { color: var(--hux-fg-dim); font-size: 12px; letter-spacing: .1em; text-transform: uppercase;
  align-self: flex-start; }
.cardtitle { font-family: var(--hux-serif); font-weight: 400; font-size: 30px; line-height: 1.05;
  margin: 0; }
.invite form { display: flex; flex-direction: column; gap: 14px; }
.note .quote { font-family: var(--hux-serif); font-style: italic; font-size: 19px; line-height: 1.3;
  overflow-wrap: anywhere; }
.ready textarea { min-height: 200px; }
.stack, .stack form { display: flex; flex-direction: column; gap: 10px; }
a.page { color: inherit; text-decoration: none; border-bottom: 1px solid var(--hux-fg-line); }
a.page:hover { border-bottom-color: var(--hux-fg); }
.layout, .primary, .side, .people { display: flex; flex-direction: column; gap: 18px; }
.people-head { display: none; }
.hint-fine { display: none; }
@media (hover: hover) and (pointer: fine) {
  .hint-touch { display: none; }
  .hint-fine { display: inline; }
}

/* Wide screens (the owner's Mac): the people as a table, one row each,
   columns shared across rows (subgrid). From 1100 px invite and notes move
   into a side column; between, they sit side by side under the table. */
@media (min-width: 760px) {
  main.wide { max-width: 1180px; padding-left: 40px; padding-right: 40px; gap: 22px; }
  main.wide h1.title { font-size: 56px; }
  .side { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; align-items: start; }
  .month { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center;
    column-gap: 32px; row-gap: 10px; padding: 18px 22px; }
  .month .eyebrow { grid-column: 1 / -1; }
  .month .num { font-size: 52px; }
  .people { display: grid; gap: 0; border: 1px solid var(--hux-fg-line);
    background: var(--hux-fg-faint); border-radius: 18px; overflow: hidden;
    grid-template-columns: minmax(0, 1.7fr) minmax(0, 1fr) minmax(0, 1fr) minmax(0, .55fr) auto; }
  .people-head { display: grid; grid-column: 1 / -1; grid-template-columns: subgrid;
    column-gap: 18px; padding: 14px 20px 12px; }
  .people > .person { grid-column: 1 / -1; display: grid; grid-template-columns: subgrid;
    column-gap: 18px; row-gap: 0; align-items: center; position: relative; border: 0;
    border-top: 1px solid var(--hux-fg-line); border-radius: 0; background: transparent;
    padding: 16px 20px; transition: background 160ms ease; }
  .people > .person:hover { background: var(--hux-fg-faint); }
  .people > .person.revoked { opacity: .55; }
  .person .who h2 { font-size: 24px; margin-bottom: 3px; }
  .person .tiles, .person .tiles.two { display: contents; }
  .person .tile { border: 0; border-radius: 0; padding: 0; gap: 5px; }
  .person .tile .eyebrow { display: none; }
  .person.invited .tile .eyebrow { display: block; }
  .person .tile .num { font-size: 26px; }
  .person .tile .meter { max-width: 150px; }
  /* The Edit button holds the last column; its panel opens under the row. */
  .people-head > span:last-child { width: 76px; }
  .person details.edit { grid-column: 1 / -1; }
  .person details.edit > summary { position: absolute; right: 20px; top: 22px;
    padding: 9px 18px; }
  .person .edit-body { flex-direction: row; flex-wrap: wrap; align-items: flex-end;
    gap: 16px 28px; margin-top: 16px; padding-top: 16px; border-top: 1px dashed var(--hux-fg-line); }
  .person .edit-body form { flex: 1 1 260px; }
  .person .edit-body .revoke { align-self: center; }
  .note .quote { font-size: 17px; }
}
@media (min-width: 1100px) {
  .layout { display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 28px;
    align-items: start; }
  .side { display: flex; flex-direction: column; position: sticky; top: 28px; }
}
"""

_HEAD = (
    '<link rel=manifest href="/manifest.json">'
    '<link rel=apple-touch-icon href="/icon.png">'
    '<meta name=apple-mobile-web-app-title content="People">'
    '<meta name=apple-mobile-web-app-capable content="yes">'
    '<meta name=mobile-web-app-capable content="yes">'
    '<meta name=apple-mobile-web-app-status-bar-style content="black-translucent">'
)


def _page(title: str, body: str, *, wide: bool = False) -> web.Response:
    html = page(title, body, head=_HEAD, css=_CSS + PERSON_CSS, main_class="wide" if wide else "")
    return web.Response(text=html, content_type="text/html")


def _top(front: FrontState, *, back: bool = False) -> str:
    """The wordmark, and Back on the pages under the list."""
    right = '<a class=chip href="/">Back</a>' if back else ""
    return f"<div class=top><span class=wordmark>huxley</span>{right}</div>"


def _when(text: str | None) -> str:
    if not text:
        return "never"
    local = parse_iso(text).astimezone()  # the box's timezone
    if local.date() == now_utc().astimezone().date():
        return f"today {local:%H:%M}"
    return f"{local:%b %d, %H:%M}"


def _tile(label: str, used: float, limit: float) -> str:
    return (
        f"<div class=tile><span class=eyebrow>{label}</span>"
        f"<span><b class=num>{money(used)}</b></span>"
        f"<span class=of>of {cap(limit)}</span>{meter(used, limit)}</div>"
    )


def _spent(label: str, used: float) -> str:
    """A tile with no allowance to measure against."""
    return (
        f"<div class=tile><span class=eyebrow>{label}</span>"
        f"<span><b class=num>{money(used)}</b></span></div>"
    )


async def _answers(front: FrontState, person: Person) -> bool:
    """Does their Huxley's /health answer? Asked with the connect secret
    it asks for, read from their env files as it reads them."""
    secret = connect_secret(front.cfg, person)
    headers = {SECRET_HEADER: secret} if secret else {}
    try:
        async with front.http().get(
            f"http://127.0.0.1:{person.port}/health",
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=1.5),
        ) as response:
            return bool(response.status == 200)
    except (aiohttp.ClientError, TimeoutError):
        return False


def _person_card(front: FrontState, person: Person, *, up: bool | None = None) -> str:
    db = front.db
    rows = [r for r in db.spend_rows() if r.person_id == person.id]
    today = local_day(person.timezone, now_utc())
    today_usd = sum(r.usd for r in rows if r.day == today)
    total_usd = sum(r.usd for r in rows)
    replies = sum(r.replies for r in rows)
    pid = escape(person.id)
    name = escape(person.name) if person.name else "<span class=dim>No name yet</span>"
    name = f'<a class=page href="{escape(link(person.id))}">{name}</a>'
    seen = _when(person.last_seen_at)
    dot, state = {
        "active": (
            ("dot", f"Active &middot; seen {seen}")
            if up
            else ("dot off", f"Not answering &middot; seen {seen}")
        ),
        "invited": ("dot hollow", "invited, not joined yet"),
        "revoked": ("dot off", "revoked"),
        ELSEWHERE: (
            ("dot", f"Active &middot; seen {seen}")
            if up
            else ("dot off", f"Server not answering &middot; seen {seen}")
        ),
    }.get(person.status, ("dot off", escape(person.status)))
    head = (
        f"<div class=who><span class='{dot}'></span><div>"
        f'<h2 id="p-{pid}">{name}</h2><p class=eyebrow>{state}</p></div></div>'
    )
    if person.status == "revoked":
        return f"<section class='card person revoked' role=listitem>{head}</section>"
    if person.status == ELSEWHERE:
        # Their Huxley runs on its own server: what it spent, no allowance
        # (the front doesn't carry its calls, so it can't hold it to one).
        tiles = (
            "<div class=tiles>"
            f"{_spent('Today', today_usd)}{_spent('In all', total_usd)}"
            f"<div class=tile><span class=eyebrow>Replies</span><span><b class=num>{replies}</b></span></div>"
            "</div>"
        )
        own = (
            "<p class='dim small'>Their Huxley runs on its own server, so allowances and revoking "
            "don't reach it yet; the name here is the one this page shows (T1.66).</p>"
        )
        edit = (
            "<details class=edit><summary class='btn ghost'>Edit</summary><div class=edit-body>"
            f"{_rename_form(person)}{own}</div></details>"
        )
        return f"<section class='card person' role=listitem>{head}{tiles}{edit}</section>"
    if person.status == "invited":
        # Nothing spent yet: just what they'll get.
        tiles = (
            "<div class='tiles two'>"
            f"<div class=tile><span class=eyebrow>A day</span><span><b class=num>{cap(person.daily_usd)}</b></span></div>"
            f"<div class=tile><span class=eyebrow>In all</span><span><b class=num>{cap(person.total_usd)}</b></span></div>"
            "</div>"
        )
    else:
        tiles = (
            "<div class=tiles>"
            f"{_tile('Today', today_usd, person.daily_usd)}"
            f"{_tile('In all', total_usd, person.total_usd)}"
            f"<div class=tile><span class=eyebrow>Replies</span><span><b class=num>{replies}</b></span></div>"
            "</div>"
        )
    edit = (
        "<details class=edit><summary class='btn ghost'>Edit</summary><div class=edit-body>"
        f"{_rename_form(person)}"
        f'<form method=post action="/p/{pid}/limits"><div class=row>'
        f"<div class=field><label class=eyebrow for='d-{pid}'>A day</label><div class=money>"
        f"<input id='d-{pid}' name=daily inputmode=decimal value=\"{person.daily_usd:g}\"></div></div>"
        f"<div class=field><label class=eyebrow for='t-{pid}'>In all</label><div class=money>"
        f"<input id='t-{pid}' name=total inputmode=decimal value=\"{person.total_usd:g}\"></div></div>"
        "<button class='btn ghost'>Save</button></div></form>"
        f'<a class=revoke href="/p/{pid}/revoke">Revoke</a>'
        "</div></details>"
    )
    klass = "card person invited" if person.status == "invited" else "card person"
    return f"<section class='{klass}' role=listitem>{head}{tiles}{edit}</section>"


def _rename_form(person: Person) -> str:
    pid = escape(person.id)
    return (
        f'<form method=post action="/p/{pid}/name"><div class=row>'
        f"<div class=field><label class=eyebrow for='n-{pid}'>Name</label>"
        f"<input id='n-{pid}' name=name value=\"{escape(person.name)}\" maxlength=40 required "
        "autocapitalize=words></div>"
        "<button class='btn ghost'>Rename</button></div></form>"
    )


def _month(front: FrontState, people: list[Person]) -> str:
    used = front.db.month_usd()
    ceiling = front.cfg.monthly_all_usd
    active = sum(1 for p in people if p.status in ("active", ELSEWHERE))
    invited = sum(1 for p in people if p.status == "invited")
    return (
        "<section class='card month'><span class=eyebrow>This month, everyone</span>"
        f"<div class=figure><b class=num>{money(used)}</b><span class=of>of {cap(ceiling)}</span></div>"
        f"{meter(used, ceiling)}"
        f"<div class='counts small dim'><span><b>{active}</b>active</span>"
        f"<span><b>{invited}</b>invited</span></div></section>"
    )


async def people_page(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    cfg = front.cfg
    people = front.db.people()
    names = {p.id: p.name or p.id for p in people}
    running = [p for p in people if p.status in ("active", ELSEWHERE)]
    answers = await asyncio.gather(*(_answers(front, p) for p in running), return_exceptions=True)
    up = {p.id: ok is True for p, ok in zip(running, answers, strict=True)}
    # Using it first, then invited, then revoked; each by when they came.
    rank = {"active": 0, ELSEWHERE: 0, "invited": 1}
    listed = sorted(people, key=lambda p: (rank.get(p.status, 2), p.created_at))
    rows = "".join(_person_card(front, p, up=up.get(p.id)) for p in listed)
    head_row = (
        "<div class=people-head aria-hidden=true>"
        "<span class=eyebrow>Person</span><span class=eyebrow>Today</span>"
        "<span class=eyebrow>In all</span><span class=eyebrow>Replies</span><span></span></div>"
    )
    cards = (
        f"<div class=people role=list aria-label=People>{head_row}{rows}</div>"
        if rows
        else "<p class=dim>Nobody yet.</p>"
    )
    invite_form = (
        "<section class='card invite' id=invite><h2 class=cardtitle>Invite someone</h2>"
        "<p class='dim small'>They type their own name when they open the link; yours is just a hint.</p>"
        "<form method=post action=/invite>"
        "<div class=field><label class=eyebrow for=i-name>Their name</label>"
        '<input id=i-name name=name maxlength=40 placeholder="Optional" autocapitalize=words></div>'
        "<div class=row>"
        "<div class=field><label class=eyebrow for=i-daily>A day</label><div class=money>"
        f'<input id=i-daily name=daily inputmode=decimal value="{cfg.daily_usd:g}"></div></div>'
        "<div class=field><label class=eyebrow for=i-total>In all</label><div class=money>"
        f'<input id=i-total name=total inputmode=decimal value="{cfg.total_usd:g}"></div></div>'
        "</div><button class='btn wide'>Make an invite</button></form></section>"
    )
    notes = front.db.feedback(10)
    notes_html = ""
    if notes:
        items = "".join(
            "<article class='card note'>"
            f"<p class=eyebrow>{escape(names.get(str(n['person_id']), str(n['person_id'])))}"
            f" &middot; {escape(str(n['persona'] or '-'))} &middot; {escape(_when(str(n['at'])))}</p>"
            f"<p class=quote>&ldquo;{escape(str(n['note']))}&rdquo;</p></article>"
            for n in notes
        )
        notes_html = f"<div class=stack><h2 class=eyebrow>Reported</h2>{items}</div>"
    body = (
        f"{_top(front)}<h1 class=title>People</h1>"
        "<div class=layout>"
        f"<div class=primary>{_month(front, people)}{cards}</div>"
        f"<aside class=side>{invite_form}{notes_html}</aside>"
        "</div>"
    )
    return _page("People", body, wide=True)


async def person_page(request: web.Request) -> web.StreamResponse:
    """One person, all of it (`huxley-users show`), as tiles."""
    front = request.app[STATE]
    person = _found(front, request)
    async with front.gathering:
        view = await _gathered(front, person)
    message = DONE.get(request.query.get("done", ""), "")  # a fixed text, never the request's
    return _page(person.name or person.id, person_body(view, message=message), wide=True)


async def _gathered(front: FrontState, person: Person) -> dict[str, object]:
    # Blocking (systemctl, docker, /health, their log, a database
    # connection of its own): off the loop that carries live calls.
    cfg = front.cfg
    view = await asyncio.to_thread(gather, cfg, person, find_unit=find_unit(cfg))
    settings = view.get("settings")
    if isinstance(settings, dict) and not settings.get("page"):
        # front.toml's person_pages, from before `page:` (step 5b drops it).
        settings["page"] = cfg.person_pages.get(person.id)
    return view


def _error(message: str, *, back: str = "/") -> web.Response:
    response = _page(
        "People",
        f"<h1 class=title>That didn&#x27;t work</h1><p class=error role=alert>{escape(message)}</p>"
        f'<a class="btn ghost" href="{escape(back)}">Back</a>',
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
    return _link_ready(front, person, token, escape(hint) if hint else "them")


def _link_ready(front: FrontState, person: Person, token: str, who: str) -> web.Response:
    """A link to send, shown once (a new invite, a new link, a restore)."""
    cfg = front.cfg
    message = invite_message(cfg, person, token)
    body = (
        f"{_top(front, back=True)}"
        "<h1 class=title>Invite ready</h1>"
        f"<p class=lede>Send this to {who}. This is the only time it&#x27;s shown.</p>"
        f"<p class=eyebrow>Works on up to {cfg.invite_uses} phones for {cfg.invite_days} days</p>"
        f"<div class=ready><textarea readonly rows=9 aria-label=Message>{escape(message)}</textarea></div>"
        "<div class=stack>"
        f'<a class="btn wide" href="sms:&amp;body={escape(quote(message))}">Text message</a>'
        f'<a class="btn ghost wide" href="https://wa.me/?text={escape(quote(message))}">WhatsApp</a>'
        "</div>"
        "<p class='dim small'><span class=hint-touch>Or press and hold the text to copy it.</span>"
        "<span class=hint-fine>Or click in the text, select all and copy it.</span></p>"
    )
    return _page("Invite ready", body)


async def rename(request: web.Request) -> web.StreamResponse:
    """The list's Rename: `set ID name=...`, as a person page's Apply."""
    front = request.app[STATE]
    person = _found(front, request)
    form = await request.post()
    name = clean_name(form.get("name"))
    if name is None:
        return _error("That name can't be used: one line, up to 40 characters.")
    async with front.change_lock(person.id):
        person = _found(front, request)
        try:
            outcome, _change, why = await asyncio.to_thread(
                _apply_in_thread, front.cfg, person, [f"name={name}"], None
            )
        except (ChangeError, PersonFileError, OSError) as exc:
            return _error(f"Not renamed: {exc}")
        result = None
        if outcome == "rendered":
            result, busy = await _restart_when_idle(front, person)
    logger.info(
        "front.name.set",
        person=person.id,
        by="owner",
        peer=request.remote,
        length=len(name),
        outcome=outcome,
        restart=result,
    )
    if outcome == "unrendered":
        return _error(f"Renamed, but their files didn't render ({why}): nothing restarted.")
    if result == "busy":
        return _busy_page(front, person, str(busy), applied=True)
    raise web.HTTPSeeOther(f"/#p-{person.id}")


async def limits(request: web.Request) -> web.StreamResponse:
    """The list's Day $ / All $: `set ID daily=... total=...`."""
    front = request.app[STATE]
    cfg = front.cfg
    person = _found(front, request)
    if person.status == ELSEWHERE:
        return _refused(person, "limits")
    form = await request.post()
    daily = _allowance(form.get("daily"), cfg)
    total = _allowance(form.get("total"), cfg)
    if daily is None or total is None:
        return _error(f"Allowances are dollar amounts from 0 to {cfg.monthly_all_usd:g}.")
    async with front.change_lock(person.id):
        person = _found(front, request)
        try:
            outcome, _change, _why = await asyncio.to_thread(
                _apply_in_thread, cfg, person, [f"daily={daily:g}", f"total={total:g}"], None
            )
        except (ChangeError, PersonFileError, OSError) as exc:
            return _error(str(exc))
    logger.info(
        "front.admin.limits",
        person=person.id,
        peer=request.remote,
        daily_usd=daily,
        total_usd=total,
        was_daily_usd=person.daily_usd,
        was_total_usd=person.total_usd,
        outcome=outcome,
    )
    raise web.HTTPSeeOther(f"/#p-{person.id}")


def _refused(person: Person, what: str) -> web.Response:
    logger.info("front.admin.out_of_reach", person=person.id, action=what, status=person.status)
    return _error(
        f"{person.name or person.id}'s Huxley runs on its own server: "
        "allowances and revoking don't reach it until it moves under the front (T1.66)."
    )


async def revoke_confirm(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    if person.status == ELSEWHERE:
        return _refused(person, "revoke")
    pid = escape(person.id)
    who = escape(person.name or person.id)
    body = (
        f"{_top(front, back=True)}"
        f"<h1 class=title>Revoke {who}?</h1>"
        "<p class=lede>Signed out on every phone now, their links stop working, their Huxley stops.</p>"
        "<p class='dim small'>Their conversations stay until you wipe them (huxley-users wipe).</p>"
        "<div class=stack>"
        f'<form method=post action="/p/{pid}/revoke"><button class="btn danger wide">Revoke {who}</button></form>'
        '<a class="btn ghost wide" href="/">Cancel</a></div>'
    )
    return _page(f"Revoke {person.name or person.id}?", body)


async def revoke(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    if person.status == ELSEWHERE:
        return _refused(person, "revoke")
    front.db.revoke(person.id)
    front.restart_after_call.discard(person.id)
    await front.units.astop_disable(person.id)
    logger.info("front.admin.revoked", person=person.id, peer=request.remote, was=person.status)
    raise web.HTTPSeeOther(f"/#p-{person.id}")


# -- the person page's actions (T1.66 step 6) --------------------------------
#
# Each looks the person up on the loop, then does the rest (plans, renders,
# the idle check, admin calls) in a thread with its own database connection:
# the loop carries live calls. Changes go one at a time per person.


def _oops(person: Person, message: str) -> web.Response:
    return _error(message, back=link(person.id))


def _done(person: Person, code: str) -> web.HTTPSeeOther:
    return web.HTTPSeeOther(link(person.id) + f"?done={code}")


def _not_elsewhere(person: Person, what: str) -> web.Response | None:
    if person.status != ELSEWHERE:
        return None
    logger.info("front.admin.out_of_reach", person=person.id, action=what, status=person.status)
    return _oops(
        person,
        f"{person.name or person.id}'s Huxley runs on its own server: "
        f"{what} doesn't reach it until it moves under the front (T1.66).",
    )


def _plan_in_thread(cfg: FrontConfig, person: Person, word: str) -> object:
    db = Database(cfg.db_path, any_thread=True)
    try:
        return plan(cfg, db, person, parse([word]))
    finally:
        db.close()


def _apply_in_thread(
    cfg: FrontConfig, person: Person, words: list[str], shown: str | None
) -> tuple[str, object, str]:
    """(outcome, the plan, why) for an Apply: `stale` (not what was shown),
    `same`, `draft`, `applied`, `unrendered` or `rendered`. `shown` is
    None for a form that is itself the whole change (the list's Rename
    and Day/All)."""
    db = Database(cfg.db_path, any_thread=True)
    try:
        try:
            change = plan(cfg, db, person, parse(words))
        except NothingChangesError:
            return "same", None, ""
        if shown is not None and plan_digest(change) != shown:
            return "stale", change, ""
        after = apply(db, cfg, change, by="page")
        if change.draft:
            return "draft", change, ""
        if not change.restart:
            return "applied", change, ""
        try:
            render_person(cfg, after)
        except (PersonFileError, OSError) as exc:
            return "unrendered", change, str(exc)
        return "rendered", change, ""
    finally:
        db.close()


def _busy(cfg: FrontConfig, person: Person) -> str | None:
    try:
        return check(cfg, person).busy
    except OpsError as exc:
        return f"can't tell ({exc})"


async def _restart_when_idle(
    front: FrontState, person: Person, *, now: bool = False
) -> tuple[str, str | None]:
    """("restart" | "after_call" | "busy", why). A call through the front
    waits for its end; a walkie or a stream, for Mario's say-so (`now`)."""
    if front.restarting(person.id):
        return "restart", None
    if front.open_calls.get(person.id, 0) > 0:
        front.restart_soon(person.id)
        return "after_call", None
    if not now:
        why = await asyncio.to_thread(_busy, front.cfg, person)
        if why is not None:
            return "busy", why
    front.restart_now(person.id)
    return "restart", None


def _busy_page(front: FrontState, person: Person, why: str, *, applied: bool) -> web.Response:
    lines = [
        ("Applied and rendered. " if applied else "")
        + f"{person.name or person.id} is busy: {why}.",
        "Restarting now cuts that off.",
    ]
    body = confirm_page(person, "They're busy", lines, "/restart", {"now": "1"}, "Restart anyway")
    return _page("They're busy", body)


async def setting_page(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    key = request.query.get("key", "")
    if not settable(key):
        return _oops(person, "There's no such setting.")
    try:
        _header, raw = await asyncio.to_thread(read_raw, settings_path(front.cfg, person.id))
    except (ChangeError, OSError) as exc:
        return _oops(person, str(exc))
    return _page(key, setting_form(person, key, current(person, raw, key)))


async def plan_change(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    form = await request.post()
    key = str(form.get("key", ""))
    if not settable(key):
        return _oops(person, "There's no such setting.")
    value = str(form.get("value", ""))
    word = assignment(key, value, str(form.get("env", "")))
    try:
        change = await asyncio.to_thread(_plan_in_thread, front.cfg, person, word)
    except NothingChangesError:
        raise _done(person, "same") from None
    except (ChangeError, PersonFileError, OSError) as exc:
        return _page(key, setting_form(person, key, value, error=str(exc)))
    return _page("What changes", plan_page(change, word))  # type: ignore[arg-type]


async def apply_change(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    form = await request.post()
    word = str(form.get("set", ""))
    if not settable(word.partition("=")[0]):
        return _oops(person, "There's no such setting.")
    async with front.change_lock(person.id):
        person = _found(front, request)  # as it is now, after any change before ours
        try:
            outcome, change, why = await asyncio.to_thread(
                _apply_in_thread, front.cfg, person, [word], str(form.get("plan", ""))
            )
        except (ChangeError, PersonFileError, OSError) as exc:
            return _oops(person, str(exc))
        logger.info(
            "front.admin.set",
            person=person.id,
            peer=request.remote,
            outcome=outcome,
            key=word.partition("=")[0],
        )
        if outcome == "stale":
            note = "Something changed since you looked: this is what it would do now."
            return _page("What changes", plan_page(change, word, note=note))  # type: ignore[arg-type]
        if outcome == "unrendered":
            return _oops(
                person, f"Applied, but their files didn't render ({why}): nothing restarted."
            )
        if outcome != "rendered":
            raise _done(person, outcome)
        result, busy = await _restart_when_idle(front, person)
    logger.info(
        "front.admin.restart", person=person.id, peer=request.remote, outcome=result, after="set"
    )
    if result == "busy":
        return _busy_page(front, person, str(busy), applied=True)
    raise _done(person, "restarting" if result == "restart" else result)


async def restart(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    refused = _not_elsewhere(person, "restarting")
    if refused is not None:
        return refused
    if person.status != "active":
        return _oops(
            person, f"{person.name or person.id} is {person.status}: nothing runs to restart."
        )
    form = await request.post()
    async with front.change_lock(person.id):
        try:  # what runs is what their file says
            await asyncio.to_thread(render_person, front.cfg, person)
        except (PersonFileError, OSError) as exc:
            return _oops(person, f"Not restarted: their files don't render ({exc}).")
        result, busy = await _restart_when_idle(front, person, now=form.get("now") == "1")
    logger.info("front.admin.restart", person=person.id, peer=request.remote, outcome=result)
    if result == "busy":
        return _busy_page(front, person, str(busy), applied=False)
    raise _done(person, "restart" if result == "restart" else "restart_after_call")


async def new_link(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    if person.status not in ("active", "invited"):
        return _oops(person, f"{person.name or person.id} is {person.status}: restore them first.")
    cfg = front.cfg
    token = front.db.create_invite(person.id, days=cfg.invite_days, max_uses=cfg.invite_uses)
    logger.info("front.admin.link", person=person.id, peer=request.remote)
    return _link_ready(front, person, token, escape(person.name or "them"))


async def restore(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    person = _found(front, request)
    refused = _not_elsewhere(person, "restoring")
    if refused is not None:
        return refused
    if person.status != "revoked":
        return _oops(person, f"{person.name or person.id} isn't revoked.")
    cfg = front.cfg
    async with front.change_lock(person.id):
        if person.last_seen_at is None:
            # Revoked before they joined: an invite again; nothing starts.
            person = front.db.update_person(person.id, status="invited")
        else:
            try:
                await asyncio.to_thread(render_person, cfg, replace(person, status="active"))
            except (PersonFileError, OSError) as exc:
                return _oops(person, f"Not restored: their files don't render ({exc}).")
            person = front.db.update_person(person.id, status="active")
            front.start_now(person.id)
        token = front.db.create_invite(person.id, days=cfg.invite_days, max_uses=cfg.invite_uses)
    logger.info("front.admin.restored", person=person.id, peer=request.remote, now=person.status)
    return _link_ready(front, person, token, escape(person.name or "them"))


async def firmware(request: web.Request) -> web.StreamResponse:
    """Their walkie's offer: a build the Pi has, never forced, never one it
    rolled back from, and only after a page that says what it runs now."""
    front = request.app[STATE]
    cfg = front.cfg
    person = _found(front, request)
    form = await request.post()
    try:
        if form.get("withdraw") == "1":
            answer = await asyncio.to_thread(
                call, cfg, person, "firmware-offer", [("withdraw", "1")], timeout=15
            )
            old = answer.get("withdrawn") if isinstance(answer, dict) else None
            logger.info(
                "front.admin.firmware",
                person=person.id,
                peer=request.remote,
                action="withdraw",
                version=(old or {}).get("version"),
            )
            raise _done(person, "withdrawn" if old else "no_offer")
        version = str(form.get("offer", ""))
        status = await asyncio.to_thread(firmware_status, cfg, person)
        if status is None or "error" in status:
            return _oops(
                person,
                f"Their walkie can't be reached: {(status or {}).get('error', 'no walkie')}",
            )
        builds = {
            str(f.get("name", "")).rsplit(".", 1)[0]
            for f in status.get("files") or []
            if str(f.get("name", "")).endswith(".bin")
        }
        if version not in builds:
            return _oops(person, "That isn't one of the builds on the Pi.")
        walkie = status.get("walkie") or {}
        rollback = walkie.get("rollback") or {}
        if rollback.get("from_version") == version:
            return _oops(
                person,
                f"Their walkie rolled back from {version} ({rollback.get('reason') or 'no reason'}). "
                "Offer it again only from the terminal (firmware ... offer --force).",
            )
        if form.get("confirm") != "1":
            running = walkie.get("version") or "an unknown version"
            lines = [
                f"It runs {running}"
                + (
                    ", and is connected now."
                    if walkie.get("connected")
                    else ", not connected now."
                ),
                "If connected it gets the build now and installs it once it's idle; "
                "otherwise at its next hello. It reboots to install.",
            ]
            body = confirm_page(
                person,
                f"Offer {version}?",
                lines,
                "/firmware",
                {"offer": version, "confirm": "1"},
                f"Offer {version}",
            )
            return _page(f"Offer {version}?", body)
        answer = await asyncio.to_thread(
            call, cfg, person, "firmware-offer", [("version", version)], timeout=15
        )
    except (WalkieError, OpsError) as exc:
        return _oops(person, str(exc))
    sent = isinstance(answer, dict) and bool(answer.get("sent"))
    logger.info(
        "front.admin.firmware",
        person=person.id,
        peer=request.remote,
        action="offer",
        version=version,
        sent=sent,
    )
    raise _done(person, "offered")


async def wifi(request: web.Request) -> web.StreamResponse:
    """The walkie's Wi-Fi networks. Only `wifi list`: the console line is
    fixed here, never taken from the form."""
    front = request.app[STATE]
    person = _found(front, request)
    try:
        answer = await asyncio.to_thread(console, front.cfg, person, "wifi list")
    except (WalkieError, OpsError) as exc:
        return _oops(person, str(exc))
    logger.info("front.admin.wifi_list", person=person.id, peer=request.remote)
    return _page("Wi-Fi networks", wifi_page(person, answer))


async def manifest(request: web.Request) -> web.StreamResponse:
    body = {
        "name": "Huxley People",
        "short_name": "People",
        "start_url": "/",
        "display": "standalone",
        "background_color": THEME_COLOR,
        "theme_color": THEME_COLOR,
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
    app.router.add_get("/p/{id}", person_page)
    app.router.add_get("/p/{id}/set", setting_page)
    app.router.add_post("/p/{id}/plan", plan_change)
    app.router.add_post("/p/{id}/set", apply_change)
    app.router.add_post("/p/{id}/restart", restart)
    app.router.add_post("/p/{id}/link", new_link)
    app.router.add_post("/p/{id}/restore", restore)
    app.router.add_post("/p/{id}/firmware", firmware)
    app.router.add_post("/p/{id}/wifi", wifi)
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
