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

import aiohttp
import structlog
from aiohttp import web

from huxley_front.db import ELSEWHERE, clean_name, local_day, now_utc, parse_iso
from huxley_front.design import FONT_CSP, THEME_COLOR, page
from huxley_front.ops import SECRET_HEADER, connect_secret
from huxley_front.people import invite, invite_message, render_person, settings_path
from huxley_front.person_file import PersonFileError, load_settings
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
    html = page(title, body, head=_HEAD, css=_CSS, main_class="wide" if wide else "")
    return web.Response(text=html, content_type="text/html")


def _top(front: FrontState, *, back: bool = False) -> str:
    """The wordmark, and Back on the pages under the list."""
    right = '<a class=chip href="/">Back</a>' if back else ""
    return f"<div class=top><span class=wordmark>huxley</span>{right}</div>"


def _money(usd: float) -> str:
    return f"${usd:.2f}" if usd >= 0.01 or usd == 0 else f"${usd:.3f}"


def _cap(usd: float) -> str:
    """An allowance: `$5`, `$0.50`."""
    return f"${usd:g}" if usd == int(usd) else f"${usd:.2f}"


def _when(text: str | None) -> str:
    if not text:
        return "never"
    local = parse_iso(text).astimezone()  # the box's timezone
    if local.date() == now_utc().astimezone().date():
        return f"today {local:%H:%M}"
    return f"{local:%b %d, %H:%M}"


def _meter(used: float, cap: float, *, thick: bool = False) -> str:
    share = 1.0 if cap <= 0 else min(used / cap, 1.0)
    klass = "meter" + (" full" if share >= 1.0 else "")
    label = f"{share:.0%} used"
    return (
        f'<div class="{klass}" role=meter aria-valuemin=0 aria-valuemax=100 '
        f'aria-valuenow="{share * 100:.0f}" aria-label="{label}">'
        f'<i style="width:{share * 100:.1f}%"></i></div>'
    )


def _tile(label: str, used: float, cap: float) -> str:
    return (
        f"<div class=tile><span class=eyebrow>{label}</span>"
        f"<span><b class=num>{_money(used)}</b></span>"
        f"<span class=of>of {_cap(cap)}</span>{_meter(used, cap)}</div>"
    )


def _spent(label: str, used: float) -> str:
    """A tile with no allowance to measure against."""
    return (
        f"<div class=tile><span class=eyebrow>{label}</span>"
        f"<span><b class=num>{_money(used)}</b></span></div>"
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


def _person_link(front: FrontState, person_id: str) -> str | None:
    """The link on their name: `page:` in their person file, else
    front.toml's `person_pages` (from before step 5). A file that doesn't
    read costs the link, never the page (`show` names the problem)."""
    try:
        link = load_settings(settings_path(front.cfg, person_id)).page
    except PersonFileError:
        link = None
    return link or front.cfg.person_pages.get(person_id)


def _person_card(front: FrontState, person: Person, *, up: bool | None = None) -> str:
    db = front.db
    rows = [r for r in db.spend_rows() if r.person_id == person.id]
    today = local_day(person.timezone, now_utc())
    today_usd = sum(r.usd for r in rows if r.day == today)
    total_usd = sum(r.usd for r in rows)
    replies = sum(r.replies for r in rows)
    pid = escape(person.id)
    name = escape(person.name) if person.name else "<span class=dim>No name yet</span>"
    page_url = _person_link(front, person.id)
    if page_url:
        name = f'<a class=page href="{escape(page_url)}">{name}</a>'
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
            f"<div class=tile><span class=eyebrow>A day</span><span><b class=num>{_cap(person.daily_usd)}</b></span></div>"
            f"<div class=tile><span class=eyebrow>In all</span><span><b class=num>{_cap(person.total_usd)}</b></span></div>"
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
    cap = front.cfg.monthly_all_usd
    active = sum(1 for p in people if p.status in ("active", ELSEWHERE))
    invited = sum(1 for p in people if p.status == "invited")
    return (
        "<section class='card month'><span class=eyebrow>This month, everyone</span>"
        f"<div class=figure><b class=num>{_money(used)}</b><span class=of>of {_cap(cap)}</span></div>"
        f"{_meter(used, cap)}"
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


def _j(value: object) -> str | None:
    """A value as the change history keeps it (JSON; None: unset)."""
    return None if value is None else json.dumps(value)


def _error(message: str) -> web.Response:
    response = _page(
        "People",
        f"<h1 class=title>That didn&#x27;t work</h1><p class=error role=alert>{escape(message)}</p>"
        '<a class="btn ghost" href="/">Back</a>',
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
        old_name = person.name
        person = front.db.update_person(person.id, name=name)
        front.db.record_change(person.id, "name", _j(old_name), _j(name), by="page")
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
    if person.status == ELSEWHERE:
        return _refused(person, "limits")
    form = await request.post()
    daily = _allowance(form.get("daily"), cfg)
    total = _allowance(form.get("total"), cfg)
    if daily is None or total is None:
        return _error(f"Allowances are dollar amounts from 0 to {cfg.monthly_all_usd:g}.")
    front.db.update_person(person.id, daily_usd=daily, total_usd=total)
    for key, old, new in (("daily", person.daily_usd, daily), ("total", person.total_usd, total)):
        if old != new:
            front.db.record_change(person.id, key, _j(old), _j(new), by="page")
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
