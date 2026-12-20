"""`huxley-users show ID`: everything about one person in one place
(T1.66 plan v3, step 4).

Mario sees a person through this, never through where each fact is
stored: who they are and their money (the database), their settings
(person.yaml), where their Huxley lives, whether its unit runs, what its
`/health` says, whether they're using it now, the code it runs against
the code its ring has, their Spotify container, and anything wrong. The
same dict is `show --json`, for the People page and huxley-watch.
"""

from __future__ import annotations

import json
import subprocess
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from huxley_front.changes import shown
from huxley_front.db import ELSEWHERE, local_day, now_utc
from huxley_front.idle import check
from huxley_front.ops import OpsError, health, where
from huxley_front.people import settings_path
from huxley_front.person_file import PersonFileError, load_settings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

RUNNING = ("active", ELSEWHERE)


def _out(argv: list[str]) -> tuple[int, str] | None:
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.returncode, result.stdout.strip()


def ring_commit(checkout: Path) -> str | None:
    """The commit their ring's checkout holds (what a restart would run)."""
    got = _out(["git", "-C", str(checkout), "rev-parse", "--short", "HEAD"])
    return got[1] or None if got and got[0] == 0 else None


def unit_state(unit: str) -> str | None:
    """systemd's word for it: active, inactive, failed, activating..."""
    got = _out(["systemctl", "--user", "is-active", unit])  # non-zero unless active
    return got[1] or None if got else None


def container_state(name: str) -> str | None:
    """Docker's word for it (running, exited, restarting), None if absent."""
    got = _out(["docker", "inspect", "-f", "{{.State.Status}}", name])
    return got[1] or None if got and got[0] == 0 else None


PROBLEMS = {
    "key": "OpenAI refuses the key: huxley-users key",
    "credit": "the OpenAI account has no credit: add some at platform.openai.com",
    "limit": "the OpenAI account reached its spending limit: raise it at platform.openai.com",
    "config": "OpenAI refuses the setup (a setting, a tool or the model): "
    "see session.config_rejected in their log",
}


def _rendered_at(root: Path) -> float | None:
    """When their files were last rendered (the newest of them)."""
    newest: float | None = None
    # Not the persona files: their Huxley writes those itself when a skill
    # is changed in the app, and applies that at once. huxley.env is
    # rewritten by every render.
    for path in (root / "huxley.env", root / "secrets.env"):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        newest = mtime if newest is None else max(newest, mtime)
    return newest


def _same_commit(a: str, b: str) -> bool:
    return a.startswith(b) or b.startswith(a)


def describe(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    *,
    find_unit: Callable[[Path], str | None],
    last_changes: int = 3,
) -> dict[str, Any]:
    """One person, all of it. Probes (systemd, docker, git, /health) only
    on the box itself (`systemctl = true`); never raises for a part that
    can't be read: it says so under `problems`."""
    on_box = cfg.systemctl
    problems: list[str] = []
    rows = [r for r in db.spend_rows() if r.person_id == person.id]
    today = local_day(person.timezone, now_utc())
    out: dict[str, Any] = {
        "id": person.id,
        "name": person.name,
        "status": person.status,
        "port": person.port,
        "timezone": person.timezone,
        "created_at": person.created_at,
        "last_seen_at": person.last_seen_at,
        "spend": {
            "today_usd": round(sum(r.usd for r in rows if r.day == today), 4),
            "total_usd": round(sum(r.usd for r in rows), 4),
            "replies": sum(r.replies for r in rows),
            "errors": sum(r.errors for r in rows),
            "daily_limit_usd": None if person.status == ELSEWHERE else person.daily_usd,
            "total_limit_usd": None if person.status == ELSEWHERE else person.total_usd,
            "until": person.expires_on,
            "everyone_month_usd": cfg.monthly_all_usd,
        },
        "problems": problems,
        "changes": [
            {
                "at": c.at,
                "by": c.by,
                "key": c.key,
                "old": json.loads(c.old) if c.old is not None else None,
                "new": json.loads(c.new) if c.new is not None else None,
            }
            for c in db.changes(person.id, last_changes)
        ],
        "pending": None,
    }
    try:
        settings = load_settings(settings_path(cfg, person.id))
    except PersonFileError as exc:
        problems.append(f"person file doesn't read: {exc}")
        return out
    out["settings"] = {
        # Their Huxley runs on its own server: this file is the draft it
        # moves with, not what runs (that's its own .env).
        "draft": person.status == ELSEWHERE,
        "ring": settings.ring,
        "protected": settings.protected,
        "introduce": settings.introduce,
        "record": settings.record,
        "keep_logs": settings.keep_logs,
        "connect_secret": settings.connect_secret,
        "persona_at_boot": settings.persona_at_boot,
        "personas": list(settings.personas) if settings.personas is not None else None,
        "persona": settings.persona,
        "lan": settings.lan,
        "page": settings.page,
        "env": dict(settings.env),
        "overlay": sorted(settings.overlay),
    }
    try:
        here = where(cfg, person, settings, find_unit=find_unit)
    except OpsError as exc:
        problems.append(str(exc))
        return out
    out["where"] = {
        "dir": str(here.dir),
        "checkout": str(here.checkout),
        "persona": here.persona,
        "data": str(here.data),
        "logs": str(here.logs),
        "firmware": str(here.firmware),
    }
    state = unit_state(here.unit) if on_box and here.unit else None
    out["unit"] = {"name": here.unit, "state": state}
    running_commit: str | None = None
    if person.status in RUNNING:
        if on_box and state not in (None, "active"):
            problems.append(f"{here.unit} is {state}")
        try:
            code, body = health(cfg, person)
        except OpsError as exc:
            out["health"] = {"error": str(exc)}
            problems.append(f"/health: {exc}")
        else:
            info = body if isinstance(body, dict) else {}
            commit = info.get("commit")
            running_commit = commit if isinstance(commit, str) else None
            out["health"] = {
                "status": code,
                "commit": running_commit,
                "persona": info.get("persona"),
                "uptime_s": info.get("uptime_s"),
                "ok": info.get("ok"),
            }
            uptime = info.get("uptime_s")
            if person.status == "active" and isinstance(uptime, int | float):
                rendered = _rendered_at(here.dir)
                started = time.time() - float(uptime)
                if rendered is not None and rendered > started + 2:
                    out["pending"] = "settings rendered since it started: a restart picks them up"
            refused = PROBLEMS.get(str(info.get("problem")))
            if refused is not None:
                problems.append(refused)
            if code == 401:
                problems.append("/health refused the connect secret: it changed since it started")
            elif code != 200:
                problems.append(f"/health answered {code}")
        try:
            now = check(cfg, person)
        except OpsError as exc:
            problems.append(str(exc))
        else:
            out["busy"] = now.busy
    ring = ring_commit(here.checkout) if on_box else None
    out["ring_commit"] = ring
    if running_commit and ring and not _same_commit(running_commit, ring):
        problems.append(f"runs {running_commit}, its ring has {ring}: a restart picks it up")
    if here.soloist is not None:
        solo = here.soloist
        out["soloist"] = {
            "container": solo.container,
            "ws": solo.ws,
            "pcm": solo.pcm,
            "state": container_state(solo.container) if on_box else None,
        }
        if on_box and person.status in RUNNING and out["soloist"]["state"] != "running":
            problems.append(f"{solo.container} is {out['soloist']['state'] or 'not there'}")
    else:
        out["soloist"] = None
    return out


def duration(seconds: object) -> str:
    if not isinstance(seconds, int | float):
        return "?"
    minutes = int(seconds) // 60
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours < 48 else f"{hours // 24} days"


def local_time(stamp: str, timezone: object) -> str:
    """YYYY-MM-DD HH:MM on their clock (UTC when it isn't known)."""
    try:
        moment = datetime.fromisoformat(stamp)
        if isinstance(timezone, str):
            moment = moment.astimezone(ZoneInfo(timezone))
    except (ValueError, ZoneInfoNotFoundError):
        return stamp[:16].replace("T", " ")
    return moment.strftime("%Y-%m-%d %H:%M")


def render_text(view: dict[str, Any]) -> str:
    """`show` for a terminal: one line per part, problems last."""
    lines = [
        " · ".join(
            str(x)
            for x in (
                view["id"],
                view["name"] or "(no name yet)",
                view["status"],
                f"port {view['port']}",
                view["timezone"] or "the server's zone",
            )
        )
    ]

    def row(label: str, text: str) -> None:
        lines.append(f"  {label:<9} {text}")

    unit = view.get("unit")
    health_ = view.get("health")
    if unit or health_:
        parts = [
            f"{(unit or {}).get('name') or 'no unit'} {(unit or {}).get('state') or ''}".strip()
        ]
        if health_ and "error" not in health_:
            commit = health_.get("commit") or "?"
            ring = view.get("ring_commit")
            parts.append(f"{commit}" + (f" (its ring: {ring})" if ring else ""))
            parts.append(f"up {duration(health_.get('uptime_s'))}")
            if health_.get("persona"):
                parts.append(f"persona {health_['persona']}")
        elif health_:
            parts.append("not answering")
        row("running", " · ".join(parts))
    if "busy" in view:
        row("now", f"busy: {view['busy']}" if view["busy"] else "idle")
    settings = view.get("settings")
    if settings:
        bits = [f"ring {settings['ring']}"]
        if settings["protected"]:
            bits.append("protected")
        bits.append("introduced" if settings["introduce"] else "persona as written")
        bits.append("recorded" if settings["record"] else "not recorded")
        if settings["personas"]:
            bits.append("personas " + ", ".join(settings["personas"]))
        if settings["persona"] or settings["persona_at_boot"]:
            bits.append(
                f"starts {settings['persona'] or 'the default persona'}"
                + (" at boot" if settings["persona_at_boot"] else "")
            )
        bits.append(
            f"logs kept {settings['keep_logs']} days"
            if settings["keep_logs"]
            else "logs kept for ever"
        )
        bits.append("connect secret" if settings["connect_secret"] else "no connect secret")
        if settings["lan"]:
            bits.append("on the LAN")
        if settings["env"]:
            bits.append("env " + ", ".join(f"{k}={v}" for k, v in sorted(settings["env"].items())))
        if settings["overlay"]:
            bits.append("overlay on " + ", ".join(settings["overlay"]))
        if settings["page"]:
            bits.append(f"page {settings['page']}")
        row("settings", ("draft, not what runs: " if settings["draft"] else "") + " · ".join(bits))
    solo = view.get("soloist")
    if solo:
        state = f" · {solo['state']}" if solo["state"] else ""
        row("spotify", f"{solo['container']} on {solo['ws']}/{solo['pcm']}{state}")
    money = view["spend"]
    limits = (
        "no limits (app calls only)"
        if money["daily_limit_usd"] is None
        else f"limits ${money['daily_limit_usd']:g} a day, ${money['total_limit_usd']:g} in all"
        + (f", until {money['until']}" if money["until"] else "")
        + (
            f", within everyone's ${money['everyone_month_usd']:g} a month"
            if money.get("everyone_month_usd")
            else ""
        )
    )
    row(
        "money",
        f"today ${money['today_usd']:.3f} · total ${money['total_usd']:.3f} · "
        f"{money['replies']} replies, {money['errors']} errors · {limits}",
    )
    here = view.get("where")
    if here:
        row("folders", f"{here['dir']} · data {here['data']} · logs {here['logs']}")
    if view.get("pending"):
        row("pending", view["pending"])
    for change in view.get("changes") or []:
        when = local_time(str(change["at"]), view.get("timezone"))
        row(
            "changed",
            f"{when} by {change['by']}: {change['key']} {shown(change['key'], change['old'])} -> {shown(change['key'], change['new'])}",
        )
    row("problems", "; ".join(view["problems"]) if view["problems"] else "none")
    return "\n".join(lines)
