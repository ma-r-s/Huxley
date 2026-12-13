"""One person on the People page, all of it, as tiles (T1.66 step 6).

What `huxley-users show` says, for the owner's desktop and phone: how
they're doing (numbers as numbers), their Huxley, their walkie, their
Spotify, every setting as a chip that opens its form, the latest errors
and the last changes. The handlers are admin.py's; this module gathers
(`gather`, blocking: run it in a thread, never on the loop that carries
live calls) and renders (pure functions of what was gathered).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from huxley_front.changes import shown
from huxley_front.db import ELSEWHERE, Database, now_utc
from huxley_front.logtail import event_line, tail, zone_of
from huxley_front.ops import OpsError, their_env, unit_in
from huxley_front.person_file import PersonSettings
from huxley_front.view import RUNNING, describe, duration
from huxley_front.walkie import WalkieError, call

if TYPE_CHECKING:
    from collections.abc import Callable

    from huxley_front.changes import Plan
    from huxley_front.config import FrontConfig
    from huxley_front.db import Person

ERROR_LEVELS = frozenset({"error", "critical", "exception"})
GUEST = PersonSettings()
COLUMNS = 3

CSS = """
.crumb { font-size: 12px; letter-spacing: .12em; text-transform: uppercase; }
.crumb a { color: var(--hux-fg-dim); text-decoration: none; }
.crumb a:hover { color: var(--hux-fg); }
.phead { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between;
  gap: 14px 20px; }
.phead h1 { margin: 0; overflow-wrap: anywhere; }
.phead .state { display: flex; align-items: center; gap: 8px; margin: 6px 0 0; }
.acts { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.acts form { margin: 0; }
.nums, .ptiles { display: grid; grid-template-columns: 1fr; gap: 14px; }
.nums { grid-template-columns: 1fr 1fr; }
.nums .card { gap: 6px; }
.nums .num { font-size: clamp(28px, 9vw, 40px); white-space: nowrap; }
.ptiles .card { min-width: 0; }
.kv { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 6px 16px; margin: 0;
  font-size: 14px; }
.kv dt { color: var(--hux-fg-dim); }
.kv dd { margin: 0; overflow-wrap: anywhere; }
.mono { font-family: var(--hux-mono); font-size: 13px; }
.chips { display: flex; flex-wrap: wrap; gap: 8px; }
a.chip.set { color: var(--hux-fg); text-decoration: none; text-transform: none; letter-spacing: 0;
  font-size: 13px; }
a.chip.set span { color: var(--hux-fg-dim); }
a.chip.set.on { background: var(--hux-fg); color: var(--hux-deep); }
a.chip.set.on span { color: color-mix(in oklab, var(--hux-deep) 70%, transparent); }
.lines { display: flex; flex-direction: column; }
.lines > div { display: grid; grid-template-columns: 112px 52px minmax(0, 1fr); gap: 12px;
  padding: 8px 0; border-top: 1px solid var(--hux-fg-line); font-size: 14px; }
.lines > div:first-child { border-top: 0; }
.errs { display: flex; flex-direction: column; gap: 6px; }
.errs .mono { overflow-wrap: anywhere; }
.plan { border: 1px solid var(--hux-fg); border-radius: 14px; padding: 14px;
  display: flex; flex-direction: column; gap: 6px;
  background: color-mix(in oklab, var(--hux-deep) 40%, transparent); }
.plan pre { margin: 0; white-space: pre-wrap; font-family: var(--hux-mono); font-size: 13px; }
.msg { border-left: 2px solid var(--hux-fg); padding: 4px 0 4px 12px; }
.choices { display: flex; gap: 18px; }
.choices label { display: flex; gap: 8px; align-items: center; }
.small { font-size: 13px; }
select { -webkit-appearance: none; appearance: none; background: var(--hux-fg-faint);
  color: var(--hux-fg); border: 1px solid var(--hux-fg-line); border-radius: 999px;
  padding: 9px 16px; font-family: var(--hux-mono); font-size: 13px; }
select:focus { outline: none; border-color: var(--hux-fg); }
form.pick { display: flex; gap: 8px; align-items: center; margin: 0; }
@media (min-width: 760px) {
  .nums { grid-template-columns: repeat(4, 1fr); gap: 18px; }
  .nums .num { font-size: 46px; }
  .ptiles { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 18px; }
  .ptiles .w2 { grid-column: span 2; }
  .ptiles .w3 { grid-column: span 3; }
}
"""


# -- gathering (blocking) ----------------------------------------------------


def find_unit(cfg: FrontConfig) -> Callable[[Path], str | None]:
    """The systemd unit that runs in a directory; none asked off the box."""

    def no_systemd(_directory: Path) -> str | None:
        return None

    return unit_in if cfg.systemctl else no_systemd


def gather(
    cfg: FrontConfig, person: Person, *, find_unit: Callable[[Path], str | None]
) -> dict[str, Any]:
    """`show --json` and what the page adds: their walkie's firmware (when
    their Huxley has an admin token) and the latest errors. Blocking (a
    database connection of its own, systemctl, docker, /health, the log):
    run it in a thread."""
    db = Database(cfg.db_path, any_thread=True)
    try:
        view = describe(cfg, db, person, find_unit=find_unit, last_changes=10)
    finally:
        db.close()
    view["firmware"] = firmware_status(cfg, person)
    logs = (view.get("where") or {}).get("logs")
    zone = zone_of(person.timezone)
    view["errors"] = latest_errors(Path(logs) / "huxley.log", zone) if logs else (0, [])
    return view


def firmware_status(cfg: FrontConfig, person: Person) -> dict[str, Any] | None:
    """Their walkie as their Huxley sees it; None when they have none (no
    admin token, so no admin routes); `{"error": ...}` when it won't say."""
    if person.status not in RUNNING:
        return None
    try:
        if not their_env(cfg, person).get("HUXLEY_ADMIN_TOKEN"):
            return None
        answer = call(cfg, person, "firmware", [], timeout=5)
    except (OpsError, WalkieError) as exc:
        return {"error": str(exc)}
    return answer if isinstance(answer, dict) else {"error": "an answer that isn't JSON"}


DAY_SECONDS = 24 * 3600  # how far back the errors card reads


def latest_errors(
    log: Path, zone: Any, *, now: datetime | None = None, keep: int = 5
) -> tuple[int, list[str]]:
    """How many error events in the last day of the log's tail, and the
    newest `keep` of them as lines on their clock, newest first."""
    since = (now or now_utc()) - timedelta(seconds=DAY_SECONDS)
    found: list[str] = []
    for raw in tail(log):
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("level") not in ERROR_LEVELS:
            continue
        try:
            when = datetime.fromisoformat(str(entry.get("timestamp")))
        except ValueError:
            continue
        if when.tzinfo is not None and when >= since:
            found.append(raw)
    return len(found), [event_line(raw, zone) for raw in reversed(found[-keep:])]


# -- rendering ---------------------------------------------------------------


def money(usd: float) -> str:
    return f"${usd:.2f}" if usd >= 0.01 or usd == 0 else f"${usd:.3f}"


def cap(usd: float) -> str:
    """An allowance: `$5`, `$0.50`."""
    return f"${usd:g}" if usd == int(usd) else f"${usd:.2f}"


def meter(used: float, limit: float) -> str:
    share = 1.0 if limit <= 0 else min(used / limit, 1.0)
    klass = "meter" + (" full" if share >= 1.0 else "")
    return (
        f'<div class="{klass}" role=meter aria-valuemin=0 aria-valuemax=100 '
        f'aria-valuenow="{share * 100:.0f}" aria-label="{share:.0%} used">'
        f'<i style="width:{share * 100:.1f}%"></i></div>'
    )


def when(stamp: str, timezone: object, *, now: datetime | None = None) -> str:
    """`today 23:44` or `Dec 08, 21:36`, on their clock."""
    zone = zone_of(timezone if isinstance(timezone, str) else None)
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return stamp[:16].replace("T", " ")
    if zone is not None:
        moment = moment.astimezone(zone)
    today = (now or now_utc()).astimezone(moment.tzinfo)
    if moment.date() == today.date():
        return f"today {moment:%H:%M}"
    return f"{moment:%b %d, %H:%M}"


def link(person_id: str, path: str = "") -> str:
    return f"/p/{quote(person_id, safe='')}{path}"


def _kv(rows: list[tuple[str, str]]) -> str:
    return "<dl class=kv>" + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"


def _card(label: str, inner: str) -> tuple[str, str]:
    return label, inner


def _post(person_id: str, path: str, label: str, fields: dict[str, str] | None = None) -> str:
    hidden = "".join(
        f'<input type=hidden name="{escape(k)}" value="{escape(v)}">'
        for k, v in (fields or {}).items()
    )
    return (
        f'<form method=post action="{escape(link(person_id, path))}">{hidden}'
        f"<button class='btn ghost'>{label}</button></form>"
    )


def state_line(view: dict[str, Any]) -> tuple[str, str]:
    """The dot's class and the words beside it."""
    status = view["status"]
    seen = when(view["last_seen_at"], view.get("timezone")) if view["last_seen_at"] else None
    seen_text = f"seen {seen}" if seen else "never seen"
    if status == "invited":
        return "dot hollow", "invited, not joined yet"
    if status == "revoked":
        return "dot off", "revoked"
    health = view.get("health") or {}
    if health.get("status") != 200:
        return "dot off", f"not answering &middot; {seen_text}"
    busy = view.get("busy")
    now = f"busy: {escape(str(busy))}" if busy else "idle"
    where = " &middot; its own server" if status == ELSEWHERE else ""
    return "dot", f"active &middot; {now} &middot; {seen_text}{where}"


def head(view: dict[str, Any]) -> str:
    pid = view["id"]
    name = escape(view["name"]) if view["name"] else escape(pid)
    dot, words = state_line(view)
    settings = view.get("settings") or {}
    if settings.get("protected"):
        words += " &middot; protected"
    acts: list[str] = []
    if settings.get("page"):
        acts.append(f'<a class="btn ghost" href="{escape(settings["page"])}">Their page</a>')
    status = view["status"]
    if status == "active":
        acts.append(_post(pid, "/restart", "Restart"))
    if status in ("active", "invited"):
        acts.append(_post(pid, "/link", "New link"))
    if status == "active":
        acts.append(f'<a class="btn ghost" href="{escape(link(pid, "/revoke"))}">Revoke</a>')
    elif status == "revoked":
        acts.append(_post(pid, "/restore", "Restore"))
    return (
        '<div class=crumb><a href="/">People</a> /</div>'
        f"<div class=phead><div><h1 class=title>{name}</h1>"
        f"<p class='eyebrow state'><span class='{dot}'></span>{words}</p></div>"
        f"<div class=acts>{''.join(acts)}</div></div>"
    )


def numbers(view: dict[str, Any]) -> str:
    spend = view["spend"]
    health = view.get("health") or {}

    def tile(label: str, value: str, under: str = "") -> str:
        return (
            f"<div class=card><span class=eyebrow>{label}</span>"
            f"<b class=num>{value}</b>{under}</div>"
        )

    def allowance(used: float, limit: float | None, what: str) -> str:
        if limit is None:
            return f"<span class=of>{what}</span>"
        return f"<span class=of>of {cap(limit)}</span>{meter(used, limit)}"

    errors = spend["errors"]
    commit = health.get("commit")
    up = duration(health.get("uptime_s")) if health.get("status") == 200 else "down"
    return (
        "<div class=nums>"
        + tile(
            "Today",
            money(spend["today_usd"]),
            allowance(spend["today_usd"], spend["daily_limit_usd"], "no allowance"),
        )
        + tile(
            "In all",
            money(spend["total_usd"]),
            allowance(spend["total_usd"], spend["total_limit_usd"], "no allowance"),
        )
        + tile(
            "Replies",
            str(spend["replies"]),
            f"<span class=of>{errors} error{'s' if errors != 1 else ''}</span>",
        )
        + tile(
            "Up",
            escape(up),
            f"<span class='of mono'>{escape(commit[:7])}</span>" if commit else "",
        )
        + "</div>"
    )


def huxley_card(view: dict[str, Any]) -> tuple[str, str]:
    unit = view.get("unit") or {}
    health = view.get("health") or {}
    rows: list[tuple[str, str]] = []
    if unit.get("name"):
        state = f" &middot; {escape(unit['state'])}" if unit.get("state") else ""
        rows.append(("Unit", f"{escape(unit['name'])}{state}"))
    commit, ring = health.get("commit"), view.get("ring_commit")
    if commit:
        same = ring and (commit.startswith(ring) or ring.startswith(commit))
        note = " (its ring's)" if same else f" (its ring has {escape(ring)})" if ring else ""
        rows.append(("Code", f"<span class=mono>{escape(commit[:7])}</span>{note}"))
    settings = view.get("settings") or {}
    if settings.get("ring"):
        rows.append(("Ring", escape(settings["ring"])))
    if health.get("persona"):
        rows.append(("Persona", escape(str(health["persona"]))))
    if view.get("pending"):
        rows.append(("Pending", escape(view["pending"])))
    problems = view["problems"]
    rows.append(
        (
            "Problems",
            "<br>".join(escape(p) for p in problems) if problems else "none",
        )
    )
    return _card("Their Huxley", _kv(rows))


def walkie_card(view: dict[str, Any]) -> tuple[str, str] | None:
    status = view.get("firmware")
    if status is None:
        return None
    pid = view["id"]
    if "error" in status:
        return _card("Walkie", f"<p class='dim small'>{escape(str(status['error']))}</p>")
    rows: list[tuple[str, str]] = []
    walkie = status.get("walkie")
    if walkie:
        rows.append(("Now", "connected" if walkie.get("connected") else "not connected"))
        rows.append(
            ("Runs", f"<span class=mono>{escape(str(walkie.get('version') or '?'))}</span>")
        )
        if walkie.get("hello_at"):
            rows.append(
                ("Last hello", escape(when(str(walkie["hello_at"]), view.get("timezone"))))
            )
    else:
        rows.append(("Now", "no hello since their Huxley started"))
    offer = status.get("offer")
    rows.append(
        (
            "Offered",
            f"<span class=mono>{escape(str(offer['version']))}</span>"
            + (" (forced)" if offer.get("force") else "")
            if offer
            else "nothing",
        )
    )
    builds = sorted(
        {
            str(f["name"]).rsplit(".", 1)[0]
            for f in status.get("files") or []
            if str(f.get("name", "")).endswith(".bin")
        },
        reverse=True,
    )
    actions: list[str] = []
    if builds:
        options = "".join(f"<option>{escape(b)}</option>" for b in builds)
        actions.append(
            f'<form method=post action="{escape(link(pid, "/firmware"))}" class=pick>'
            f"<select name=offer aria-label='Build to offer'>{options}</select>"
            "<button class='btn ghost'>Offer</button></form>"
        )
    if offer:
        actions.append(_post(pid, "/firmware", "Withdraw", {"withdraw": "1"}))
    actions.append(_post(pid, "/wifi", "Wi-Fi networks"))
    if not status.get("token_configured"):
        rows.append(("Note", "no device token: it can't download a build"))
    return _card("Walkie", _kv(rows) + f"<div class=acts>{''.join(actions)}</div>")


def spotify_card(view: dict[str, Any]) -> tuple[str, str] | None:
    solo = view.get("soloist")
    if not solo:
        return None
    rows = [
        ("Soloist", escape(solo.get("state") or "not there")),
        ("Ports", f"<span class=mono>{solo['ws']} / {solo['pcm']}</span>"),
        ("Container", f"<span class=mono>{escape(solo['container'])}</span>"),
    ]
    return _card("Spotify", _kv(rows))


def _chip(pid: str, key: str, label: str, *, on: bool) -> str:
    href = link(pid, "/set?key=" + quote(key, safe=""))
    return f'<a class="chip set{" on" if on else ""}" href="{escape(href)}">{label}</a>'


def settings_card(view: dict[str, Any]) -> tuple[str, str]:
    """Every setting as a chip; filled when it isn't a guest's default
    (what makes this person different, at a glance)."""
    pid = view["id"]
    chips: list[str] = []

    def add(key: str, label: str, *, on: bool = False) -> None:
        chips.append(_chip(pid, key, label, on=on))

    add("name", f"<span>name</span> {escape(view['name'] or 'none')}")
    add("timezone", f"<span>timezone</span> {escape(view['timezone'] or 'UTC')}")
    if view["status"] != ELSEWHERE:
        spend = view["spend"]
        add("daily", f"<span>a day</span> {cap(spend['daily_limit_usd'])}")
        add("total", f"<span>in all</span> {cap(spend['total_limit_usd'])}")
        add(
            "until",
            f"<span>until</span> {escape(spend['until'] or 'no end')}",
            on=bool(spend["until"]),
        )
    s = view.get("settings")
    if s is None:
        chips.append(
            "<span class='dim small'>Their person file doesn't read: see Problems.</span>"
        )
        return _card("Settings", f"<div class=chips>{''.join(chips)}</div>")
    add("ring", f"<span>ring</span> {escape(s['ring'])}", on=s["ring"] != GUEST.ring)
    add("protected", "protected" if s["protected"] else "not protected", on=s["protected"])
    add(
        "introduce",
        "introduced" if s["introduce"] else "persona as written",
        on=s["introduce"] != GUEST.introduce,
    )
    add("record", "recorded" if s["record"] else "not recorded", on=s["record"])
    keep = s["keep_logs"]
    add(
        "keep_logs",
        f"<span>logs</span> {f'{keep} days' if keep else 'forever'}",
        on=keep != GUEST.keep_logs,
    )
    add(
        "connect_secret",
        "connect secret" if s["connect_secret"] else "no connect secret",
        on=not s["connect_secret"],
    )
    add(
        "persona_at_boot",
        "starts at boot" if s["persona_at_boot"] else "starts on connect",
        on=s["persona_at_boot"],
    )
    add(
        "persona",
        f"<span>persona</span> {escape(s['persona'] or 'the default')}",
        on=s["persona"] is not None,
    )
    personas = ", ".join(s["personas"]) if s["personas"] else "the front's"
    add("personas", f"<span>personas</span> {escape(personas)}", on=s["personas"] is not None)
    add("lan", "on the LAN" if s["lan"] else "local only", on=s["lan"])
    add("page", "<span>page</span> " + ("set" if s["page"] else "none"), on=bool(s["page"]))
    for key, value in sorted(s["env"].items()):
        add(f"env.{key}", f"<span>{escape(key)}</span> {escape(value)}", on=True)
    add("env", "+ env")
    overlay = (
        f"<p class='dim small'>Overlay on {escape(', '.join(s['overlay']))}: "
        f"<span class=mono>huxley-users edit {escape(pid)}</span></p>"
        if s["overlay"]
        else ""
    )
    draft = (
        "<p class='dim small'>A draft: their Huxley runs on its own server and "
        "nothing of theirs changes.</p>"
        if s["draft"]
        else ""
    )
    return _card("Settings", f"<div class=chips>{''.join(chips)}</div>{overlay}{draft}")


def error_window(view: dict[str, Any]) -> str:
    """What the errors card read: one log per run, so a run younger than
    a day is all of it."""
    up = (view.get("health") or {}).get("uptime_s")
    if isinstance(up, int | float) and up < DAY_SECONDS:
        return f"since it started, {duration(up)} ago"
    return "in the last day"


def errors_card(view: dict[str, Any]) -> tuple[str, str]:
    count, lines = view.get("errors") or (0, [])
    window = error_window(view)
    if not count:
        return _card("Latest errors", f"<p class=small>None {escape(window)}.</p>")
    items = "".join(f"<div class=mono>{escape(line)}</div>" for line in lines)
    more = f"<p class='dim small'>{count} {escape(window)}</p>" if count > len(lines) else ""
    return _card("Latest errors", f"<div class=errs>{items}</div>{more}")


def changes_card(view: dict[str, Any]) -> tuple[str, str]:
    rows = view.get("changes") or []
    if not rows:
        return _card("Changes", "<p class='dim small'>No changes recorded yet.</p>")
    lines = "".join(
        f"<div><span class=dim>{escape(when(str(c['at']), view.get('timezone')))}</span>"
        f"<span class=dim>{escape(str(c['by']))}</span>"
        f"<span>{escape(c['key'])} {escape(shown(c['key'], c['old']))} &rarr; "
        f"{escape(shown(c['key'], c['new']))}</span></div>"
        for c in rows
    )
    return _card("Changes", f"<div class=lines>{lines}</div>")


def pack(cards: list[tuple[tuple[str, str], int]], columns: int = COLUMNS) -> str:
    """Cards in rows of `columns`, each at least its width; the last card
    of a row stretches to its end, so no row has a hole."""
    placed: list[tuple[str, str, int]] = []
    used = 0
    for (label, inner), width in cards:
        if used and used + width > columns:
            title, body, w = placed[-1]
            placed[-1] = (title, body, w + columns - used)
            used = 0
        placed.append((label, inner, width))
        used = (used + width) % columns
    if used and placed:
        title, body, w = placed[-1]
        placed[-1] = (title, body, w + columns - used)
    return (
        "<div class=ptiles>"
        + "".join(
            f"<section class='card{f' w{w}' if w > 1 else ''}'>"
            f"<span class=eyebrow>{label}</span>{inner}</section>"
            for label, inner, w in placed
        )
        + "</div>"
    )


def body(view: dict[str, Any], *, message: str = "") -> str:
    """The person page's main, from `gather`'s answer."""
    cards: list[tuple[tuple[str, str], int]] = [(huxley_card(view), 1)]
    for card in (walkie_card(view), spotify_card(view)):
        if card is not None:
            cards.append((card, 1))
    cards += [(settings_card(view), 2), (errors_card(view), 1), (changes_card(view), 2)]
    note = f"<p class=msg>{message}</p>" if message else ""
    return head(view) + note + numbers(view) + pack(cards)


# -- changing a setting ------------------------------------------------------

BOOLS = ("protected", "introduce", "record", "connect_secret", "persona_at_boot", "lan")
TEXTS = ("name", "timezone", "persona", "personas", "page")
MONEY = ("daily", "total")
# What each setting does, beside its form (person_file.py says it all).
MEANS = {
    "name": "What Huxley calls them, and what this page shows.",
    "timezone": "Their clock: reminders, the time, today's spend.",
    "daily": "Dollars a day of app calls through the front.",
    "total": "Dollars in all of app calls through the front.",
    "until": "The last day they can use it (a date), or empty for no end.",
    "ring": "Which code runs them: edge (deployed with the front) or stable (~/huxley).",
    "protected": "A change waits for a yes; never gives up restarting; first for memory and CPU.",
    "introduce": "Their name in the prompt, a news place and the skills' timezones, the shared library.",
    "record": "Keep the persona's recording (no: removed).",
    "keep_logs": "Days of logs kept; 0 keeps every log (the console goes to the journal).",
    "connect_secret": "Only the front (or the device door) reaches their Huxley.",
    "persona_at_boot": "Their persona starts when their Huxley does, not at their first connect.",
    "manage_skills": "The app lets them turn skills on and off, with their settings and keys.",
    "persona": "The persona their Huxley starts with; empty for the front's default.",
    "personas": "The personas rendered for them, comma separated; empty for the front's offer.",
    "lan": "Listen on every address, not only 127.0.0.1 (a walkie at home).",
    "page": "A page about them, linked from this one; empty for none.",
    "env": "A HUXLEY_ runtime setting; secrets go in secrets.env, never here.",
}


def settable(key: str) -> bool:
    return key in MEANS or key == "keep_logs" or (key.startswith("env.") and len(key) > 4)


def current(person: Person, raw: dict[str, Any], key: str) -> Any:
    """What the form starts from: the database's, the file's, or the
    guest's default."""
    db_values = {
        "name": person.name,
        "timezone": person.timezone,
        "daily": person.daily_usd,
        "total": person.total_usd,
        "until": person.expires_on,
    }
    if key in db_values:
        return db_values[key]
    if key.startswith("env."):
        return (raw.get("env") or {}).get(key[4:])
    if key in raw:
        return raw[key]
    return getattr(GUEST, key, None)


def setting_form(person: Person, key: str, value: Any, *, error: str = "") -> str:
    pid = person.id
    who = escape(person.name or pid)
    label = escape(key)
    if key in BOOLS:
        field = (
            "<div class=choices>"
            + "".join(
                f"<label><input type=radio name=value value={v}"
                f"{' checked' if bool(value) == (v == 'true') else ''}> {word}</label>"
                for v, word in (("true", "yes"), ("false", "no"))
            )
            + "</div>"
        )
    elif key == "ring":
        field = (
            "<div class=choices>"
            + "".join(
                f"<label><input type=radio name=value value={r}"
                f"{' checked' if value == r else ''}> {r}</label>"
                for r in ("edge", "stable")
            )
            + "</div>"
        )
    elif key == "env":
        field = (
            "<div class=row><div class=field><label class=eyebrow for=k>Setting</label>"
            "<input id=k name=env placeholder=HUXLEY_... required pattern='HUXLEY_[A-Z0-9_]+'></div>"
            "<div class=field><label class=eyebrow for=v>Value</label>"
            "<input id=v name=value required></div></div>"
        )
    else:
        shown_value = (
            ", ".join(value)
            if isinstance(value, list)
            else ""
            if value is None
            else f"{value:g}"
            if isinstance(value, float)
            else str(value)
        )
        kind = (
            " inputmode=numeric"
            if key == "keep_logs"
            else " inputmode=decimal"
            if key in MONEY
            else " type=date"
            if key == "until"
            else ""
        )
        field = (
            f"<div class=field><label class=eyebrow for=v>{label}</label>"
            f'<input id=v name=value value="{escape(shown_value)}"{kind}></div>'
        )
    note = f"<p class=error role=alert>{escape(error)}</p>" if error else ""
    means = MEANS.get(key.split(".", 1)[0], MEANS.get(key, ""))
    return (
        f'<div class=crumb><a href="/">People</a> / <a href="{escape(link(pid))}">{who}</a> /</div>'
        f"<h1 class=title>{label}</h1><p class='dim small'>{escape(means)}</p>{note}"
        f'<form method=post action="{escape(link(pid, "/plan"))}" class=stack>'
        f'<input type=hidden name=key value="{escape(key)}">{field}'
        "<div class=acts><button class=btn>See what changes</button>"
        f'<a class="btn ghost" href="{escape(link(pid))}">Cancel</a></div></form>'
    )


def assignment(key: str, value: str, env_name: str = "") -> str:
    """The `set` word a form posts: an empty text clears the setting."""
    if key == "env":
        key = f"env.{env_name.strip()}"
    value = value.strip()
    if key in MONEY:
        value = value.lstrip("$")
    if not value and key not in ("name", "timezone"):
        value = "null"
    return f"{key}={value}"


def plan_digest(change: Plan) -> str:
    """What was shown: an apply goes ahead only if it would still be this
    (the plan's words, whether they're protected, their state)."""
    shown_text = f"{change.text()}\n{change.protected}\n{change.person.status}"
    return hashlib.sha256(shown_text.encode()).hexdigest()[:32]


def plan_page(change: Plan, word: str, *, note: str = "") -> str:
    person = change.person
    pid = person.id
    who = escape(person.name or pid)
    button = (
        "Save the draft"
        if change.draft
        else f"{who} is protected: apply"
        if change.protected
        else "Apply"
    )
    note_html = f"<p class=msg>{escape(note)}</p>" if note else ""
    return (
        f'<div class=crumb><a href="/">People</a> / <a href="{escape(link(pid))}">{who}</a> /</div>'
        f"<h1 class=title>What changes</h1>{note_html}"
        f"<div class=plan><pre>{escape(change.text())}</pre></div>"
        f'<form method=post action="{escape(link(pid, "/set"))}" class=acts>'
        f'<input type=hidden name=set value="{escape(word)}">'
        f'<input type=hidden name=plan value="{plan_digest(change)}">'
        f"<button class=btn>{button}</button>"
        f'<a class="btn ghost" href="{escape(link(pid))}">Cancel</a></form>'
    )


def confirm_page(
    person: Person, title: str, lines: list[str], action: str, fields: dict[str, str], button: str
) -> str:
    """Are you sure? Every line escaped here."""
    pid = person.id
    who = escape(person.name or pid)
    body = "".join(f"<p>{escape(line)}</p>" for line in lines)
    hidden = "".join(
        f'<input type=hidden name="{escape(k)}" value="{escape(v)}">' for k, v in fields.items()
    )
    return (
        f'<div class=crumb><a href="/">People</a> / <a href="{escape(link(pid))}">{who}</a> /</div>'
        f"<h1 class=title>{escape(title)}</h1>{body}"
        f'<form method=post action="{escape(link(pid, action))}" class=acts>{hidden}'
        f"<button class=btn>{escape(button)}</button>"
        f'<a class="btn ghost" href="{escape(link(pid))}">Cancel</a></form>'
    )


def wifi_page(person: Person, answer: Any) -> str:
    pid = person.id
    who = escape(person.name or pid)
    text = answer if isinstance(answer, str) else json.dumps(answer, indent=2, ensure_ascii=False)
    return (
        f'<div class=crumb><a href="/">People</a> / <a href="{escape(link(pid))}">{who}</a> /</div>'
        "<h1 class=title>Wi-Fi networks</h1>"
        f"<div class=plan><pre>{escape(text)}</pre></div>"
        "<p class='dim small'>Adding or forgetting one needs its password: "
        f"<span class=mono>scripts/pi/people wifi {escape(pid)} add NAME</span></p>"
        f'<div class=acts><a class="btn ghost" href="{escape(link(pid))}">Back</a></div>'
    )


# After an action, the person page says what happened: a fixed message
# per code (never text from the request).
DONE = {
    "applied": "Applied.",
    "same": "Nothing to change: it already is that.",
    "draft": "Saved in their draft; nothing of their running Huxley changed.",
    "restarting": "Applied; their Huxley is restarting.",
    "after_call": "Applied; their Huxley restarts when their call ends.",
    "pending": "Applied and rendered. They're busy: press Restart once they're idle.",
    "restart": "Restarting.",
    "restart_after_call": "Their Huxley restarts when their call ends.",
    "offered": "Offered: if the walkie is connected it gets it now and installs it once idle; "
    "otherwise at its next hello.",
    "withdrawn": "Withdrawn.",
    "no_offer": "Nothing was offered.",
}
