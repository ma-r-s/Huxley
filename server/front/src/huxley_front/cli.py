"""`huxley-users`: who can use Huxley through the front, and how much.

    huxley-users add ["Alex"] [--email E] [--daily 1] [--total 5] [--until 2027-01-31] [--timezone TZ]
                                        an invite: they tap it and type their own name (yours is
                                        the hint); their Huxley starts when they do
    huxley-users link alex              a fresh personal link (the old ones keep working): another
                                        phone of theirs, or the same one after losing the sign-in
                                        (both print a QR code too when qrencode is installed)
    huxley-users key [--check]          the OpenAI key everyone's Huxley uses: asked for, tried with
                                        a real answer, saved; --check only tries the one saved
    huxley-users list                   who, last seen, replies and spend
    huxley-users show alex-kim [--json] everything about one person: running, settings, money, problems
    huxley-users restart alex-kim [--now] [--wait MIN]   once they aren't using it (--now: at once)
    huxley-users logs alex-kim [-n 40] [-f] [--raw]       their Huxley's log, one readable line per event
    huxley-users console alex-kim info | -                 a line on their walkie's console (-: from stdin)
    huxley-users firmware alex-kim [status|offer V [--force]|withdraw|receive [--offer]]
    huxley-users wifi alex-kim list | forget NAME | add NAME [--password-stdin] [--yes]
    huxley-users spotify alex-kim status | restart [--dry-run]
    huxley-users set alex-kim daily=2 persona_at_boot=true env.HUXLEY_X=1 [--yes] [--dry-run] [--now]
                                        prints the plan and the undo; recorded (history); null unsets
    huxley-users edit alex-kim          their person file in $EDITOR, then like set
    huxley-users history alex-kim       what changed, when, by whom
    huxley-users revoke alex-kim        signed out everywhere now, links dead, their Huxley stopped
    huxley-users restore alex-kim       active again (send a new link)
    huxley-users wipe alex-kim --yes    their directory and record deleted (spend kept)
    huxley-users spend                  today, this month, per person
    huxley-users feedback               the latest "Report a problem" notes
    huxley-users render [ID] [--ring edge|stable] [--restart [--when-idle] [--wait MIN]]
                                        rewrite people's persona files (after a deploy)
    huxley-users where ID [--soloist]   where their Huxley is, for scripts (no secrets)
    huxley-users health ID              their /health, with their connect secret
    huxley-users admin ID ROUTE [key=value ...] [key@-]
                                        their /admin/ROUTE; key@- reads one line from stdin
    huxley-users busy [ID] [--ring edge|stable] [-v] [--wait MIN]
                                        who is using their Huxley now; exit 3 if anyone
                                        is, 4 if a person file doesn't read
    huxley-users parity alex-kim --persona-dir DIR --env FILE [--also-env FILE] [--assume K=V] [--unit F]
                                        render them into a scratch directory from their person
                                        file and list what differs from what they run (names only)
    huxley-users adopt alex-kim --name N --logs DIR --port 8765 --timezone TZ
                                        list someone whose Huxley already runs on its own server:
                                        their spend and replies read from its log, nothing started

A person is named by id, name or email (two with one name: use the id).
The People page (docs/multi-user.md) does add, set and revoke from the owner's phone.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import getpass
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
import yaml

from huxley_front import openai_key
from huxley_front.changes import ChangeError, Plan, apply, parse, plan, read_raw, shown
from huxley_front.config import DEFAULT_CONFIG_PATH, FrontConfig, load_config
from huxley_front.db import ELSEWHERE, Database, Person, clean_name, local_day, now_utc
from huxley_front.idle import NOT_RUNNING, Check, check
from huxley_front.logtail import event_line, follow, last_lines, zone_of
from huxley_front.ops import OpsError, Where, admin, health, soloist_clash, unit_in, where
from huxley_front.parity import NOTE, compare
from huxley_front.people import (
    Units,
    invite,
    invite_message,
    person_dir,
    render_person,
    settings_path,
)
from huxley_front.person_file import RINGS, PersonFileError, PersonSettings, load_settings
from huxley_front.skill_secrets import MAX_BYTES as MAX_SECRET_BYTES
from huxley_front.skill_secrets import SecretError, check_name, planned, read_value
from huxley_front.skill_secrets import write as write_secret
from huxley_front.view import container_state, describe, local_time, render_text
from huxley_front.walkie import (
    WalkieError,
    bench_mark,
    call,
    check_password,
    check_ssid,
    console,
    daytime,
    firmware_text,
    receive,
    walkie_wifi_line,
    wifi_add_line,
    wifi_forget_line,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence


log = structlog.get_logger()


class CliError(Exception):
    pass


def _tz(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        msg = f"unknown timezone {value!r} (e.g. America/Los_Angeles)"
        raise CliError(msg) from exc
    return value


def _date(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        msg = f"not a date: {value!r} (YYYY-MM-DD)"
        raise CliError(msg) from exc


def _person(db: Database, key: str) -> Person:
    found = db.find_people(key)
    if not found:
        msg = f"nobody called {key!r} (huxley-users list)"
        raise CliError(msg)
    if len(found) > 1:
        ids = ", ".join(p.id for p in found)
        msg = f"{len(found)} people are called {key!r}: use the id ({ids})"
        raise CliError(msg)
    return found[0]


HERE = "their phone is next to you: just the QR code and the link, no message to send"


def _print_link(cfg: FrontConfig, person: Person, token: str, *, here: bool = False) -> None:
    if here:
        # Their phone is in the room: the code, and the link to type or copy.
        if _print_qr(f"{cfg.public_origin}/join/{token}", "Point the phone's camera at this:"):
            print("\nOr open this on the phone:")
        else:
            print("Open this on the phone:")
        print(f"\n  {cfg.public_origin}/join/{token}\n")
        print(f"It's a personal link: it signs in up to {cfg.invite_uses} devices.")
        return
    print("--- message to send ---")
    print(invite_message(cfg, person, token))
    print("-----------------------")
    _print_qr(f"{cfg.public_origin}/join/{token}", "Or point the phone's camera at this:")


def _print_qr(link: str, say: str) -> bool:
    """The link as a QR code, at a terminal with qrencode installed. The
    link goes in on stdin: a command line is readable by every process."""
    program = shutil.which("qrencode")
    if program is None or not sys.stdout.isatty():
        return False
    print(f"\n{say}\n", flush=True)
    command = [program, "-t", "ANSIUTF8", "-m", "2"]
    return subprocess.run(command, input=link, text=True, check=False).returncode == 0


def cmd_key(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Ask for the OpenAI key, try it with a real answer, save it, and
    restart everyone who was running on the old one. Never shown."""
    path = args.config.expanduser().parent / "openai.env"
    if args.check:
        saved = [
            line.partition("=")[2]
            for line in (path.read_text(encoding="utf-8").splitlines() if path.is_file() else [])
            if line.startswith(f"{openai_key.NAME}=")
        ]
        if not saved or not saved[-1]:
            print(f"no key saved yet ({path})", file=sys.stderr)
            return 1
        verdict = asyncio.run(openai_key.check(saved[-1]))
        print(verdict.say)
        return 0 if verdict.ok else 1
    key = ""
    ask = "Paste your OpenAI key (it stays hidden), then press Enter: "
    while True:
        typed = "".join(getpass.getpass(ask).split())
        if not typed:
            if key:
                print("Kept as it is. Check it later with: huxley-users key --check")
                break
            continue
        if not typed.isascii() or not typed.startswith("sk-"):
            print("That doesn't look like an OpenAI key: they start with sk-")
            continue
        key = typed
        print("Trying it...", flush=True)
        verdict = asyncio.run(openai_key.check(key))
        print(verdict.say)
        if verdict.ok:
            break
        ask = "Paste another key, or press Enter to keep this one for now: "
    openai_key.save(path, key)
    people, _failed = _people_on(cfg, db.people(), None, ("active",))
    if people:
        _restart(cfg, units, people, when_idle=True, wait_min=args.wait)
    return 0


def cmd_add(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    hint = None
    if args.name is not None:
        hint = clean_name(args.name)
        if hint is None:
            msg = f"not a usable name: {args.name!r} (one line, up to 40 characters)"
            raise CliError(msg)
    person, token = invite(
        cfg,
        db,
        name=hint,
        email=args.email,
        daily_usd=args.daily,
        total_usd=args.total,
        expires_on=_date(args.until),
        timezone=_tz(args.timezone),
    )
    if not args.here:
        print(
            f"invited {person.id}: up to ${person.daily_usd:g} a day and "
            f"${person.total_usd:g} in all, within everyone's "
            f"${cfg.monthly_all_usd:g} a month; their Huxley starts when they join"
        )
    _print_link(cfg, person, token, here=args.here)


def cmd_link(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    person = _person(db, args.who)
    if person.status not in ("active", "invited"):
        msg = f"{person.id} is {person.status} (huxley-users restore {person.id})"
        raise CliError(msg)
    token = db.create_invite(person.id, days=cfg.invite_days, max_uses=cfg.invite_uses)
    _print_link(cfg, person, token, here=args.here)


def cmd_list(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    people = db.people()
    if not people:
        print("nobody yet: huxley-users add NAME")
        return
    rows = db.spend_rows()
    print(
        f"{'id':<16} {'name':<16} {'status':<8} {'last seen':<17} {'replies':>7} {'errors':>6} "
        f"{'today $':>8} {'total $':>8} {'limits':<14} until"
    )
    for p in people:
        today = local_day(p.timezone, now_utc())
        mine = [r for r in rows if r.person_id == p.id]
        replies = sum(r.replies for r in mine)
        errors = sum(r.errors for r in mine)
        today_usd = sum(r.usd for r in mine if r.day == today)
        total = sum(r.usd for r in mine)
        # Their clock, as `show` and `logs` have it.
        seen = local_time(p.last_seen_at, p.timezone) if p.last_seen_at else "never"
        limits = f"{p.daily_usd:g}/d {p.total_usd:g}"
        print(
            f"{p.id:<16} {(p.name or '-')[:16]:<16} {p.status:<8} {seen:<17} {replies:>7} {errors:>6} "
            f"{today_usd:>8.3f} {total:>8.3f} {limits:<14} {p.expires_on or '-'}"
        )
    print(f"\neveryone this month: ${db.month_usd():.3f} of ${cfg.monthly_all_usd:g}")


def _not_elsewhere(person: Person, what: str) -> None:
    if person.status == ELSEWHERE:
        msg = (
            f"{person.id}'s Huxley runs on its own server: {what} doesn't reach it "
            "until it moves under the front (T1.66)"
        )
        raise CliError(msg)


def cmd_adopt(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    """List someone whose Huxley already runs on its own server (T1.66 S1):
    their row, and their directory with `logs` linked to that server's
    logs, so their spend, replies and last reply are read like anyone's.
    Nothing is started, rendered or signed in."""
    logs = Path(args.logs).expanduser().resolve()
    if not (logs / "huxley.log").is_file():
        msg = f"no huxley.log in {logs}"
        raise CliError(msg)
    if db.id_taken(args.id):
        msg = f"{args.id} is taken"
        raise CliError(msg)
    name = clean_name(args.name)
    if name is None:
        msg = f"not a usable name: {args.name!r}"
        raise CliError(msg)
    root = person_dir(cfg, args.id)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    (root / "logs").symlink_to(logs, target_is_directory=True)
    person = db.add_person(
        person_id=args.id,
        name=name,
        email=None,
        daily_usd=0.0,
        total_usd=0.0,
        expires_on=None,
        timezone=_tz(args.timezone),
        port=args.port,
        status=ELSEWHERE,
    )
    print(
        f"{person.id} listed: their Huxley on port {person.port}, its log read from {logs}"
        " (history first, over a few passes)"
    )


def cmd_set(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Change any of someone's settings: the plan first, then (with a yes
    for someone protected) applied, recorded, rendered and restarted."""
    person = _person(db, args.who)
    words = list(args.settings)
    for key in ("daily", "total", "until"):
        if getattr(args, key) is not None:
            words.append(f"{key}={getattr(args, key)}")
    if args.no_end:
        words.append("until=null")
    for key in ("name", "email", "timezone"):
        if getattr(args, key) is not None:
            words.append(f"{key}={getattr(args, key)}")
    try:
        change = plan(cfg, db, person, parse(words))
    except (ChangeError, PersonFileError) as exc:
        raise CliError(str(exc)) from exc
    return _carry_out(cfg, db, units, change, args)


def _carry_out(
    cfg: FrontConfig, db: Database, units: Units, change: Plan, args: argparse.Namespace
) -> int:
    person = change.person
    print(change.text())
    if args.dry_run:
        print("dry run: nothing changed")
        return 0
    if change.protected and not change.draft and not args.yes:
        print(f"held: {person.id} is protected, nothing changed (add --yes)", file=sys.stderr)
        return 1
    person = apply(db, cfg, change, by="cli")
    if not change.restart:
        return 0
    render_person(cfg, person)
    if args.no_restart:
        print(
            f"rendered; their Huxley picks it up at its next restart (huxley-users restart {person.id})"
        )
        return 0
    settings = _settings(cfg, person)
    left = _restart(cfg, units, [(person, settings)], when_idle=not args.now, wait_min=args.wait)
    return EXIT_BUSY if left else 0


def cmd_edit(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Their person file in $EDITOR, then planned and applied like `set`."""
    person = _person(db, args.who)
    path = settings_path(cfg, person.id)
    try:
        header, raw = read_raw(path)
    except (ChangeError, yaml.YAMLError) as exc:
        raise CliError(str(exc)) from exc
    before = header + (yaml.safe_dump(raw, sort_keys=False, allow_unicode=True) if raw else "")
    with tempfile.NamedTemporaryFile(
        "w", suffix=".yaml", prefix=f"{person.id}-", delete=False, encoding="utf-8"
    ) as f:
        f.write(before)
        draft = Path(f.name)
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    if subprocess.run([*shlex.split(editor), str(draft)], check=False).returncode != 0:
        msg = f"the editor failed: nothing changed (your edit: {draft})"
        raise CliError(msg)
    try:
        new_header, new_raw = read_raw(draft)
        change = plan(cfg, db, person, new_file=new_raw)
    except (ChangeError, PersonFileError, yaml.YAMLError) as exc:
        msg = f"{exc}: nothing changed (your edit: {draft})"
        raise CliError(msg) from exc
    change.header = new_header
    code = _carry_out(cfg, db, units, change, args)
    if code != 1:
        draft.unlink(missing_ok=True)
    else:
        print(f"your edit: {draft}", file=sys.stderr)
    return code


def cmd_history(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    person = _person(db, args.who)
    rows = db.changes(person.id, args.n)
    if not rows:
        print(f"{person.id}: no changes recorded yet")
        return
    zone = _zone(person)
    for row in reversed(rows):
        when = row.at[:16].replace("T", " ")
        if zone is not None:
            when = datetime.fromisoformat(row.at).astimezone(zone).strftime("%Y-%m-%d %H:%M")
        old = shown(row.key, json.loads(row.old) if row.old is not None else None)
        new = shown(row.key, json.loads(row.new) if row.new is not None else None)
        print(f"{when}  {row.by:<5} {row.key}: {old} -> {new}")


def cmd_revoke(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    person = _person(db, args.who)
    _not_elsewhere(person, "revoking")
    db.revoke(person.id)
    units.stop_disable(person.id)
    print(
        f"{person.id} revoked: signed out, links dead, Huxley stopped. Open calls end within seconds."
    )


def cmd_restore(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    person = _person(db, args.who)
    _not_elsewhere(person, "restoring")
    if person.last_seen_at is None:
        # Revoked before they joined: an invite again, so their next link
        # still asks what Huxley should call them. Nothing starts.
        person = db.update_person(person.id, status="invited")
        print(f"{person.id} invited again. Send a new link: huxley-users link {person.id}")
        return
    person = db.update_person(person.id, status="active")
    render_person(cfg, person)
    units.enable_now(person.id)
    print(f"{person.id} active again. Send a new link: huxley-users link {person.id}")


def cmd_wipe(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    person = _person(db, args.who)
    _not_elsewhere(person, "wiping")
    if not args.yes:
        msg = f"this deletes {person_dir(cfg, person.id)} and {person.id}'s record: add --yes"
        raise CliError(msg)
    db.revoke(person.id)
    units.stop_disable(person.id)
    root = person_dir(cfg, person.id)
    if root.is_dir():
        shutil.rmtree(root)
    db.delete_person(person.id)
    print(f"{person.id} wiped: directory and record deleted (spend kept for the monthly total).")


def cmd_spend(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    month = now_utc().strftime("%Y-%m")
    rows = db.spend_rows(f"{month}-01")
    by: dict[str, tuple[float, int, float]] = {}
    for r in rows:
        usd, replies, audio = by.get(r.person_id, (0.0, 0, 0.0))
        by[r.person_id] = (usd + r.usd, replies + r.replies, audio + r.audio_seconds)
    print(f"{month}: ${db.month_usd():.3f} of ${cfg.monthly_all_usd:g} for everyone")
    for person_id, (usd, replies, audio) in sorted(by.items(), key=lambda kv: -kv[1][0]):
        print(f"  {person_id:<16} ${usd:.3f}  {replies} replies  {audio / 60:.1f} min spoken")


def cmd_feedback(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    notes = db.feedback(args.limit)
    if not notes:
        print("no notes yet")
    for n in notes:
        print(f"{n['at']}  {n['person_id']}  {n['persona'] or '-'}  turn {n['turn_id'] or '-'}")
        print(f"    {n['note']}")


def _settings(cfg: FrontConfig, person: Person) -> PersonSettings:
    return load_settings(settings_path(cfg, person.id))


EXIT_BUSY = 3  # someone is using their Huxley: a deploy waits
EXIT_UNREADABLE = 4  # a person file doesn't read: a deploy stops
POLL_SECONDS = 15.0


def _people_on(
    cfg: FrontConfig, people: list[Person], ring: str | None, statuses: tuple[str, ...]
) -> tuple[list[tuple[Person, PersonSettings]], list[str]]:
    """People in `statuses` on `ring` (any, for None), with their
    settings; and why each person file that doesn't read doesn't (one bad
    file never stops the others, and is never skipped quietly). An
    `elsewhere` person's file is a draft, not what runs: one that doesn't
    read is only said (`show` names it), it never stops a deploy."""
    chosen: list[tuple[Person, PersonSettings]] = []
    unreadable: list[str] = []
    for person in people:
        if person.status not in statuses:
            continue
        try:
            settings = _settings(cfg, person)
        except PersonFileError as exc:
            if person.status == ELSEWHERE:
                print(f"{person.id}: their draft person file doesn't read ({exc})")
            else:
                unreadable.append(str(exc))
            continue
        if ring is None or settings.ring_name == ring:
            chosen.append((person, settings))
    return chosen, unreadable


def _restart(
    cfg: FrontConfig,
    units: Units,
    people: list[tuple[Person, PersonSettings]],
    *,
    when_idle: bool,
    wait_min: float,
) -> list[str]:
    """Restart each, now or once they're idle (up to `wait_min` for all);
    the ids still busy at the end, rendered but not restarted."""
    pending = list(people)
    deadline = time.monotonic() + 60 * wait_min
    told: set[str] = set()
    while pending:
        still: list[tuple[Person, PersonSettings]] = []
        for person, settings in pending:
            try:
                why = check(cfg, person).busy if when_idle else None
            except OpsError as exc:  # their env files don't read: not a restart blind
                why = f"can't tell ({exc})"
            if why is not None:
                if person.id not in told:
                    print(f"{person.id}: waiting, {why}")
                    told.add(person.id)
                still.append((person, settings))
                continue
            code = units.restart(person.id)
            done = "and restarted" if code == 0 else f"but the restart failed ({code})"
            print(f"rendered {person.id} {done}")
        pending = still
        if not pending or time.monotonic() >= deadline:
            break
        time.sleep(POLL_SECONDS)
    for person, _ in pending:
        print(
            f"{person.id}: still busy after {wait_min:g} min: rendered, not restarted "
            f"(later: huxley-users render {person.id} --restart --when-idle)"
        )
    return [person.id for person, _ in pending]


def cmd_render(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    people = [_person(db, args.who)] if args.who else db.people()
    chosen, failed = _people_on(cfg, people, args.ring, ("active",))
    rendered: list[tuple[Person, PersonSettings]] = []
    for person, settings in chosen:
        try:
            render_person(cfg, person)
        except PersonFileError as exc:
            failed.append(str(exc))
            continue
        rendered.append((person, settings))
    left: list[str] = []
    if args.restart:
        left = _restart(cfg, units, rendered, when_idle=args.when_idle, wait_min=args.wait)
    else:
        for person, _ in rendered:
            print(f"rendered {person.id}")
    for why in failed:
        print(f"not rendered: {why}", file=sys.stderr)
    if failed:
        return EXIT_UNREADABLE
    return EXIT_BUSY if left else 0


def _busy_round(cfg: FrontConfig, db: Database, args: argparse.Namespace) -> tuple[int, list[str]]:
    people = [_person(db, args.who)] if args.who else db.people()
    watched, unreadable = _people_on(cfg, people, args.ring, ("active", ELSEWHERE))
    lines = [f"person file doesn't read: {why}" for why in unreadable]
    busy = 0
    for person, _settings in watched:
        try:
            result = check(cfg, person)
        except OpsError as exc:  # their env files don't read: a deploy stops
            unreadable.append(str(exc))
            lines.append(f"env files don't read: {exc}")
            continue
        if result.busy is not None:
            busy += 1
            lines.append(f"{person.id}: busy, {result.busy}")
        elif result.note not in (None, NOT_RUNNING):
            lines.append(f"{person.id}: idle, but {result.note}")
        elif args.verbose:
            lines.append(f"{person.id}: idle" + (f" ({result.note})" if result.note else ""))
    if unreadable:
        return EXIT_UNREADABLE, lines
    return (EXIT_BUSY if busy else 0), lines


def cmd_busy(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Exit 3 while anyone asked about is using their Huxley (a deploy
    waits), 4 when a person file doesn't read (a deploy stops); with
    --wait, ask again every 15 s until nobody is or the time is up."""
    deadline = time.monotonic() + 60 * args.wait
    waited = False
    while True:
        code, lines = _busy_round(cfg, db, args)
        if code != EXIT_BUSY or time.monotonic() >= deadline:
            break
        if not waited:
            print("waiting until nobody is using their Huxley:")
            for line in lines:
                print(f"  {line}")
            waited = True
        time.sleep(POLL_SECONDS)
    for line in lines:
        print(line)
    if waited:
        print("still busy" if code == EXIT_BUSY else "nobody busy now")
    return code


def _where(cfg: FrontConfig, person: Person) -> Where:
    try:
        return where(cfg, person, _settings(cfg, person), find_unit=_find_unit(cfg))
    except (OpsError, PersonFileError) as exc:
        raise CliError(str(exc)) from exc


def _find_unit(cfg: FrontConfig) -> Callable[[Path], str | None]:
    def no_systemd(_directory: Path) -> str | None:
        return None

    return unit_in if cfg.systemctl else no_systemd


def cmd_show(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Everything about one person; exit 1 when something is wrong."""
    view = describe(cfg, db, _person(db, args.who), find_unit=_find_unit(cfg))
    print(json.dumps(view, indent=2) if args.json else render_text(view))
    return 1 if view["problems"] else 0


def cmd_restart(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    person = _person(db, args.who)
    _not_elsewhere(person, "restart")
    if person.status != "active":
        msg = f"{person.id} is {person.status}: nothing runs to restart"
        raise CliError(msg)
    render_person(cfg, person)  # what runs is what their file says
    left = _restart(
        cfg, units, [(person, _settings(cfg, person))], when_idle=not args.now, wait_min=args.wait
    )
    return EXIT_BUSY if left else 0


def cmd_secret(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """A skill's secret from stdin into their Huxley (skill_secrets.py). A
    running Huxley is stopped around the write once they're idle: a skill
    may write its own copy back (rides keeps Uber's rotating cookies)."""
    # Their id only: a name or email could match someone else, and this
    # can be a session that pays for rides.
    person = db.person(args.who)
    if person is None:
        msg = f"no one has the id {args.who!r} (huxley-users list shows ids)"
        raise CliError(msg)
    _not_elsewhere(person, "secret")
    skill, key = check_name("skill", args.skill), check_name("key", args.key)
    value = None
    if args.action == "set":
        if sys.stdin.isatty():
            msg = f"pipe the value in: ... | huxley-users secret set {person.id} {skill} {key}"
            raise CliError(msg)
        value = read_value(sys.stdin.read(MAX_SECRET_BYTES + 2))
    what = "set" if value is not None else "cleared"
    plans = planned(cfg, person, skill, key, value)  # read and checked before anything stops
    if not plans:
        print(f"{skill}.{key} for {person.id}: already {what}, nothing to do")
        return 0
    running = person.status == "active" and _secret_check(cfg, person).note != NOT_RUNNING
    if running:
        deadline = time.monotonic() + 60 * args.wait
        while (why := _secret_check(cfg, person).busy) is not None:
            if time.monotonic() >= deadline:
                print(f"{person.id}: still busy after {args.wait:g} min ({why}): nothing written")
                return EXIT_BUSY
            print(f"{person.id}: waiting, {why}")
            time.sleep(POLL_SECONDS)
    unit = units.unit(person.id)
    started = 0
    with _signals_raise():  # ssh hanging up mid-way still starts them again
        try:
            if running:
                stopped = units.run("stop", unit)
                if stopped != 0:
                    msg = f"couldn't stop {person.id}'s Huxley ({stopped}): nothing written"
                    raise CliError(msg)
            for plan in plans:
                write_secret(plan)
        finally:
            if running:
                started = units.run("start", unit)
    for plan in plans:
        log.info(
            "front.secret", person=person.id, skill=skill, key=key, persona=plan.persona, did=what
        )
    db.record_change(person.id, f"secret {skill}.{key}", None, json.dumps(what), by="cli")
    where = ", ".join(plan.persona for plan in plans)
    again = ", their Huxley restarted" if running and started == 0 else ""
    print(f"{what} {skill}.{key} for {person.id} (persona {where}){again}")
    if started != 0:
        print(
            f"their Huxley didn't start again ({started}): huxley-users restart {person.id} --now",
            file=sys.stderr,
        )
        return 1
    return 0


def _secret_check(cfg: FrontConfig, person: Person) -> Check:
    try:
        return check(cfg, person)
    except OpsError as exc:
        msg = f"can't tell whether {person.id} is busy ({exc}): nothing written"
        raise CliError(msg) from exc


@contextlib.contextmanager
def _signals_raise() -> Iterator[None]:
    """SIGTERM and SIGHUP raise instead of ending the process, so a
    `finally` still runs (an ssh that hangs up sends SIGHUP)."""

    def stop(signum: int, _frame: object) -> None:
        msg = f"interrupted ({signal.Signals(signum).name})"
        raise CliError(msg)

    old = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


def _zone(person: Person) -> ZoneInfo | None:
    return zone_of(person.timezone)


def cmd_logs(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Their Huxley's current log, readable; -f follows it across restarts."""
    person = _person(db, args.who)
    log = _where(cfg, person).logs / "huxley.log"
    zone = _zone(person)

    def show(raw: str) -> str:
        return raw.rstrip("\n") if args.raw else event_line(raw, zone)

    try:
        f = log.open("rb")
    except FileNotFoundError:
        msg = f"no log yet: {log}"
        raise CliError(msg) from None
    try:
        for raw in last_lines(f, args.n):
            print(show(raw))
        if not args.follow:
            f.close()
            return 0
        for raw in follow(log, f):
            print(show(raw), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        f.close()
    return 0


def _walkie(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except WalkieError as exc:
        raise CliError(str(exc)) from exc


def _print_answer(answer: Any) -> None:
    print(answer if isinstance(answer, str) else json.dumps(answer, indent=2, ensure_ascii=False))


def _stdin_line(what: str) -> str:
    """One line from stdin, bytes first so a lone CR doesn't end it; typed
    at a terminal (`people` over `ssh -t`), with no echo."""
    if sys.stdin.isatty():
        line = getpass.getpass(f"{what[0].upper()}{what[1:]}: ")
        if not line:
            msg = f"nothing typed for {what}"
            raise CliError(msg)
        return line
    try:
        line = sys.stdin.buffer.readline().decode("utf-8")
    except UnicodeDecodeError as exc:
        msg = f"{what}: not UTF-8 on stdin"
        raise CliError(msg) from exc
    if not line:
        msg = f"nothing on stdin for {what}"
        raise CliError(msg)
    return line.removesuffix("\n")


def cmd_console(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """A line on their walkie's console. `-` reads it from stdin, for a
    line that carries a secret (their Huxley logs only its first word)."""
    person = _person(db, args.who)
    line = _stdin_line("the console line") if args.line == ["-"] else " ".join(args.line)
    _print_answer(_walkie(lambda: console(cfg, person, line, args.timeout)))
    return 0


def cmd_firmware(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Their walkie's firmware: what it runs and what's offered; a build
    from the Mac put in their firmware folder; an offer and its withdrawal."""
    person = _person(db, args.who)
    if args.action in ("status", "withdraw") and args.version:
        msg = f"firmware {args.action} takes no version"
        raise CliError(msg)
    if args.action == "status":
        status = _walkie(lambda: call(cfg, person, "firmware", []))
        print(json.dumps(status, indent=2) if args.json else firmware_text(status))
        return 0
    if args.action == "withdraw":
        answer = _walkie(lambda: call(cfg, person, "firmware-offer", [("withdraw", "1")]))
        old = answer.get("withdrawn") if isinstance(answer, dict) else None
        print(f"withdrew {old['version']}" if old else "nothing was offered")
        return 0
    version = args.version
    if args.replace and args.action != "receive":
        msg = "--replace goes with receive"
        raise CliError(msg)
    if args.action == "receive":
        if version:
            msg = "receive reads the version from the image itself"
            raise CliError(msg)
        if args.force and not args.offer:
            msg = "--force goes with an offer: receive --offer --force"
            raise CliError(msg)
        folder = _where(cfg, person).firmware
        version = _walkie(lambda: receive(sys.stdin.buffer, folder, replace=args.replace))
        print(f"{version}.bin and {version}.elf are in {folder}")
        if not args.offer:
            print(f"offer it: huxley-users firmware {person.id} offer {version}")
            return 0
    elif not version:
        msg = "firmware offer VERSION"
        raise CliError(msg)
    params = [("version", version)] + ([("force", "1")] if args.force else [])
    answer = _walkie(lambda: call(cfg, person, "firmware-offer", params))
    sent = isinstance(answer, dict) and answer.get("sent")
    reason = answer.get("reason") if isinstance(answer, dict) else None
    print(
        f"offered {version}: "
        + ("sent to the walkie now" if sent else f"it gets it at its next hello ({reason})")
    )
    return 0


def _follow_wifi(log: Path, f: IO[bytes], seconds: float) -> None:
    """The walkie's `wifi.*` lines from `f`'s position on, for a while."""
    try:
        for raw in follow(log, f, time.monotonic() + seconds):
            line = walkie_wifi_line(raw)
            if line:
                print(f"  walkie: {line}", flush=True)
    except KeyboardInterrupt:
        print()


def cmd_wifi(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Their walkie's Wi-Fi networks, from afar (T1.52). The password is
    asked for twice, hidden, or read from stdin; never an argument."""
    person = _person(db, args.who)
    if args.action == "list":
        if args.name is not None:
            msg = "wifi list takes no name"
            raise CliError(msg)
        _print_answer(_walkie(lambda: console(cfg, person, "wifi list")))
        return 0
    if args.name is None:
        msg = f"wifi {args.action} NAME"
        raise CliError(msg)
    _walkie(lambda: check_ssid(args.name))
    if args.action == "forget":
        _print_answer(_walkie(lambda: console(cfg, person, wifi_forget_line(args.name))))
        return 0
    if args.password_stdin:
        password = _stdin_line("the password")
    elif sys.stdin.isatty():
        password = getpass.getpass(f'Password for "{args.name}": ')
        if getpass.getpass("Again: ") != password:
            msg = "the two didn't match: nothing sent"
            raise CliError(msg)
    else:
        msg = "no terminal for the password: use --password-stdin"
        raise CliError(msg)
    _walkie(lambda: check_password(password))
    now = datetime.now(UTC)
    if not args.yes and daytime(person.timezone, now):
        question = (
            "It's daytime there: if the walkie hears this network now it tries it, "
            "off the air for up to 2 minutes. Send anyway? [y/N] "
        )
        if not sys.stdin.isatty():
            msg = "daytime there and not confirmed (--yes): nothing sent"
            raise CliError(msg)
        if input(question).strip().lower() not in ("y", "yes"):
            print("nothing sent", file=sys.stderr)
            return 1
    logs = _where(cfg, person).logs
    bench_mark(logs, f"huxley-users wifi {person.id} add (a new network, from afar)", now)
    log = logs / "huxley.log"
    # Opened, at its end, before sending: the walkie's answer comes after.
    f: IO[bytes] | None
    try:
        f = log.open("rb")
        f.seek(0, os.SEEK_END)
    except OSError:
        f = None
    try:
        answer = _walkie(lambda: console(cfg, person, wifi_add_line(args.name, password), 20))
    except BaseException:
        if f is not None:
            f.close()
        raise
    _print_answer(answer)
    if f is None or args.follow <= 0:
        if f is not None:
            f.close()
        return 0
    print(
        "Saved on the walkie if it said queued. Following its log "
        f"for {args.follow:g} s (Ctrl-C to stop); nothing more means it doesn't hear "
        "that network now: it tries it when it does."
    )
    _follow_wifi(log, f, args.follow)
    return 0


def _soloist(cfg: FrontConfig, db: Database, person: Person, *, clash: bool = True) -> Where:
    """Their Huxley's place, with a Soloist nobody else's clashes with
    (`clash=False`: theirs, whatever the others' files say)."""
    here = _where(cfg, person)
    if here.soloist is None:
        msg = f"{person.id}: no persona of theirs has the Spotify skill"
        raise CliError(msg)
    if not clash:
        return here
    # Everyone else who runs, or nothing: someone we can't read might
    # hold the same container name, and run.sh replaces it by name.
    others = [
        _where(cfg, p)
        for p in db.people()
        if p.status in ("active", ELSEWHERE) and p.id != person.id
    ]
    why = soloist_clash(here, others)
    if why is not None:
        raise CliError(why)
    return here


def cmd_spotify(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Their Spotify Soloist: its state, or (re)start it once they aren't
    using their Huxley (it cuts what plays)."""
    person = _person(db, args.who)
    here = _soloist(cfg, db, person, clash=args.action == "restart")
    solo, persona_data = here.soloist, here.soloist_data
    assert solo is not None and persona_data is not None  # _soloist refused otherwise
    secrets = persona_data / "secrets" / "spotify" / "values.json"
    data = persona_data / "soloist"
    state = container_state(solo.container) if cfg.systemctl else None
    print(
        f"{person.id}: {solo.container} on 127.0.0.1:{solo.ws} (control) and :{solo.pcm} "
        f"(audio), data {data}" + (f" · {state or 'not there'}" if cfg.systemctl else "")
    )
    paired = secrets.is_file()
    if args.action == "status":
        if not paired:
            print(f"not paired: no {secrets}")
        return 0 if paired and state in (None, "running") else 1
    if not paired:
        msg = f"no Spotify secrets for {person.id} ({secrets}): pair first"
        raise CliError(msg)
    if args.dry_run:
        print("dry run: nothing started")
        return 0
    # 2: his container is part of a server the front doesn't run yet.
    _not_elsewhere(person, "restarting their Soloist")
    try:
        now = check(cfg, person)
    except OpsError as exc:
        raise CliError(f"not now, can't tell if {person.id} is using it: {exc}") from exc
    if now.busy:
        print(
            f"not now: {person.id} is using their Huxley ({now.busy}); nothing started",
            file=sys.stderr,
        )
        return EXIT_BUSY
    run = here.checkout / "server" / "skills" / "spotify" / "dev" / "run.sh"
    env = {
        **os.environ,
        "SOLOIST_CONTAINER": solo.container,
        "SOLOIST_WS_PORT": str(solo.ws),
        "SOLOIST_PCM_PORT": str(solo.pcm),
        "SOLOIST_DATA": str(data),
        "SPOTIFY_SECRETS": str(secrets),
    }
    sys.stdout.flush()
    os.execve("/bin/sh", ["sh", str(run)], env)
    return 0  # not reached


def cmd_where(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    """Where their Huxley is, as KEY=VALUE lines a script can `eval`."""
    person = _person(db, args.who)
    here = _soloist(cfg, db, person) if args.soloist else _where(cfg, person)
    try:
        print(here.shell(), end="")
    except OpsError as exc:
        raise CliError(str(exc)) from exc


def cmd_health(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    person = _person(db, args.who)
    try:
        status, body = health(cfg, person)
    except OpsError as exc:
        raise CliError(str(exc)) from exc
    print(json.dumps(body, indent=2) if isinstance(body, dict) else body)
    return 0 if status == 200 else 1


_PARAM_KEY = re.compile(r"[A-Za-z0-9_]+")
_ROUTE = re.compile(r"[a-z0-9-]+")


def cmd_admin(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Their Huxley's /admin/<route>: key=value query parameters, and at
    most one `key@-` whose value is a line on stdin (a Wi-Fi password),
    so a secret never sits on a command line. The admin token comes from
    their env files and goes only into a header."""
    person = _person(db, args.who)
    if not _ROUTE.fullmatch(args.route):
        msg = f"not a route: {args.route!r}"
        raise CliError(msg)
    params: list[tuple[str, str]] = []
    stdin_key: str | None = None
    for arg in args.params:
        if arg.endswith("@-"):
            key = arg[:-2]
            if not _PARAM_KEY.fullmatch(key) or stdin_key is not None:
                msg = f"one plain key@- at most: {arg}"
                raise CliError(msg)
            stdin_key = key
            continue
        key, sep, value = arg.partition("=")
        if not sep or not _PARAM_KEY.fullmatch(key):
            msg = f"not key=value: {arg}"
            raise CliError(msg)
        params.append((key, value))
    if stdin_key is not None:
        # Bytes, so a lone CR doesn't end the line; its newline isn't part of it.
        try:
            line = sys.stdin.buffer.readline().decode("utf-8")
        except UnicodeDecodeError as exc:
            msg = f"{stdin_key}@-: not UTF-8 on stdin"
            raise CliError(msg) from exc
        if not line:
            msg = f"nothing on stdin for {stdin_key}@-"
            raise CliError(msg)
        params.append((stdin_key, line.removesuffix("\n")))
    try:
        status, body = admin(cfg, person, args.route, params)
    except OpsError as exc:
        raise CliError(str(exc)) from exc
    print(body)
    return 0 if 200 <= status < 300 else 1


def _assumption(text: str) -> tuple[str, str]:
    key, sep, value = text.partition("=")
    if not sep or not key:
        msg = f"--assume takes KEY=VALUE, not {text!r}"
        raise CliError(msg)
    return key, value


def cmd_parity(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    person = _person(db, args.who)
    settings = load_settings(args.person_file or settings_path(cfg, person.id))
    lines = compare(
        cfg,
        person,
        settings,
        persona_dir=args.persona_dir,
        env_file=args.env,
        also_env=args.also_env or (),
        assume=dict(_assumption(a) for a in args.assume or ()),
        unit_file=args.unit,
    )
    for line in lines:
        print(line)
    differences = [line for line in lines if not line.startswith(NOTE)]
    if differences:
        msg = f"{len(differences)} difference(s) between {person.id}'s render and what they run"
        raise CliError(msg)
    print(f"{person.id}: the render matches what they run")


# What `--help` shows: what someone with Huxley at home uses. The rest
# (walkies, Spotify containers, servers elsewhere, scripts) is in
# `--help-all`, the module docstring.
SHORT_HELP = """`huxley-users`: the people who use this Huxley, and their phones.

    huxley-users add [NAME]            someone new: a link to send them, and a QR code
    huxley-users link NAME [--here]    another phone of someone already here (--here: it's next to you)
    huxley-users list                  who, when they last used it, what it cost
    huxley-users show NAME             everything about one person, and what's wrong if anything
    huxley-users logs NAME [-f]        what their Huxley has been doing
    huxley-users set NAME --daily 1    change a setting (it shows the plan and how to undo it)
    huxley-users revoke NAME           sign them out everywhere and stop their Huxley (restore undoes it)
    huxley-users wipe NAME --yes       delete them and everything of theirs
    huxley-users key [--check]         a new OpenAI key, tried before it's saved

A person is named by id, name or email. More commands, for walkies, Spotify and
Huxleys that run elsewhere: huxley-users --help-all
"""
EVERYDAY = {
    "add", "key", "link", "revoke", "restore", "wipe", "set", "edit", "history",
    "list", "spend", "feedback", "show", "restart", "logs",
}  # fmt: skip


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="huxley-users",
        description=SHORT_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--help-all", action="store_true", help="every command, not just these")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    add = sub.add_parser("add", help="invite someone")
    add.add_argument("name", nargs="?", help="a hint: they type their own name when they join")
    add.add_argument("--email")
    add.add_argument("--daily", type=float)
    add.add_argument("--total", type=float)
    add.add_argument("--until", help="last day, YYYY-MM-DD")
    add.add_argument("--timezone", help="IANA name; otherwise their phone's, at first visit")
    add.add_argument("--here", action="store_true", help=HERE)
    add.set_defaults(func=cmd_add)

    ky = sub.add_parser("key", help="the OpenAI key: asked for, tried with a real answer, saved")
    ky.add_argument("--check", action="store_true", help="only try the one saved")
    ky.add_argument("--wait", type=float, default=10, metavar="MIN", help="idle wait (10)")
    ky.set_defaults(func=cmd_key)

    for name, func, text in (
        ("link", cmd_link, "a fresh personal link"),
        ("revoke", cmd_revoke, "cut someone off now"),
        ("restore", cmd_restore, "undo revoke"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("who")
        if func is cmd_link:
            p.add_argument("--here", action="store_true", help=HERE)
        p.set_defaults(func=func)

    adopt = sub.add_parser(
        "adopt", help="list someone whose Huxley already runs on its own server (read-only)"
    )
    adopt.add_argument("id")
    adopt.add_argument("--name", required=True)
    adopt.add_argument("--logs", required=True, help="that server's logs directory")
    adopt.add_argument("--port", type=int, required=True, help="that server's port (/health)")
    adopt.add_argument("--timezone", required=True, help="IANA name: where their day starts")
    adopt.set_defaults(func=cmd_adopt)

    wipe = sub.add_parser("wipe", help="delete someone's data and record")
    wipe.add_argument("who")
    wipe.add_argument("--yes", action="store_true")
    wipe.set_defaults(func=cmd_wipe)

    def changing(p: argparse.ArgumentParser) -> None:
        p.add_argument("--yes", action="store_true", help="someone protected: yes, change it")
        p.add_argument("--dry-run", action="store_true", help="only print the plan")
        p.add_argument("--now", action="store_true", help="restart at once, not when idle")
        p.add_argument("--no-restart", action="store_true", help="render only; restart later")
        p.add_argument("--wait", type=float, default=30, metavar="MIN", help="idle wait (30)")

    st = sub.add_parser("set", help="change any setting: key=value (the plan first)")
    st.add_argument("who")
    st.add_argument("settings", nargs="*", metavar="key=value", help="env.HUXLEY_X=v; null unsets")
    st.add_argument("--daily", help="as daily=")
    st.add_argument("--total", help="as total=")
    st.add_argument("--until", help="as until=")
    st.add_argument("--no-end", action="store_true", help="as until=null")
    st.add_argument("--name", help="as name=")
    st.add_argument("--email", help="as email=")
    st.add_argument("--timezone", help="as timezone=")
    changing(st)
    st.set_defaults(func=cmd_set)

    ed = sub.add_parser("edit", help="their person file in $EDITOR, then like set")
    ed.add_argument("who")
    changing(ed)
    ed.set_defaults(func=cmd_edit)

    hi = sub.add_parser("history", help="their recorded changes, oldest first")
    hi.add_argument("who")
    hi.add_argument("-n", type=int, default=20, help="the last N (default 20)")
    hi.set_defaults(func=cmd_history)

    sub.add_parser("list", help="everyone").set_defaults(func=cmd_list)
    sub.add_parser("spend", help="this month's spend").set_defaults(func=cmd_spend)
    fb = sub.add_parser("feedback", help="latest problem reports")
    fb.add_argument("--limit", type=int, default=20)
    fb.set_defaults(func=cmd_feedback)

    rd = sub.add_parser("render", help="rewrite persona files (after a deploy)")
    rd.add_argument("who", nargs="?")
    rd.add_argument("--ring", choices=RINGS, help="only the people on this ring")
    rd.add_argument("--restart", action="store_true")
    rd.add_argument(
        "--when-idle", action="store_true", help="restart each only once they aren't using it"
    )
    rd.add_argument(
        "--wait", type=float, default=10, metavar="MIN", help="with --when-idle (default 10)"
    )
    rd.set_defaults(func=cmd_render)

    sh = sub.add_parser("show", help="everything about one person (exit 1: something's wrong)")
    sh.add_argument("who")
    sh.add_argument("--json", action="store_true", help="the same, for the page and the watch")
    sh.set_defaults(func=cmd_show)

    sc = sub.add_parser("secret", help="a skill's secret, piped in (rides' Uber session)")
    sc.add_argument("action", choices=("set", "clear"))
    sc.add_argument("who")
    sc.add_argument("skill")
    sc.add_argument("key")
    sc.add_argument("--wait", type=float, default=10, metavar="MIN", help="for them (default 10)")
    sc.set_defaults(func=cmd_secret)

    rs = sub.add_parser("restart", help="restart their Huxley once they aren't using it")
    rs.add_argument("who")
    rs.add_argument("--now", action="store_true", help="don't wait for them")
    rs.add_argument("--wait", type=float, default=30, metavar="MIN", help="at most (default 30)")
    rs.set_defaults(func=cmd_restart)

    lg = sub.add_parser("logs", help="their Huxley's log, one readable line per event")
    lg.add_argument("who")
    lg.add_argument("-n", type=int, default=40, help="the last N lines (default 40)")
    lg.add_argument("-f", "--follow", action="store_true", help="keep following, across restarts")
    lg.add_argument("--raw", action="store_true", help="the JSON lines as written")
    lg.set_defaults(func=cmd_logs)

    co = sub.add_parser("console", help="a line on their walkie's console")
    co.add_argument("who")
    co.add_argument("line", nargs="+", help="the line; - reads it from stdin (a secret)")
    co.add_argument("--timeout", type=float, metavar="S", help="how long the walkie may take")
    co.set_defaults(func=cmd_console)

    fw = sub.add_parser(
        "firmware", help="their walkie's firmware: status, offer, withdraw, receive"
    )
    fw.add_argument("who")
    fw.add_argument(
        "action", nargs="?", default="status", choices=("status", "offer", "withdraw", "receive")
    )
    fw.add_argument("version", nargs="?")
    fw.add_argument("--force", action="store_true", help="offer even the version it runs")
    fw.add_argument("--offer", action="store_true", help="with receive: offer it right away")
    fw.add_argument(
        "--replace", action="store_true", help="with receive: over a different build of that name"
    )
    fw.add_argument("--json", action="store_true", help="status as their Huxley answers it")
    fw.set_defaults(func=cmd_firmware)

    wf = sub.add_parser("wifi", help="their walkie's Wi-Fi networks, from afar")
    wf.add_argument("who")
    wf.add_argument("action", choices=("list", "add", "forget"))
    wf.add_argument("name", nargs="?", help="the network's name")
    wf.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    wf.add_argument("--yes", action="store_true", help="send even in their daytime")
    wf.add_argument(
        "--follow",
        type=float,
        default=150,
        metavar="S",
        help="follow the walkie's answer (0: don't)",
    )
    wf.set_defaults(func=cmd_wifi)

    sp = sub.add_parser("spotify", help="their Spotify Soloist: status, or restart when idle")
    sp.add_argument("who")
    sp.add_argument("action", choices=("status", "restart"))
    sp.add_argument("--dry-run", action="store_true", help="with restart: only say what it'd run")
    sp.set_defaults(func=cmd_spotify)

    wh = sub.add_parser("where", help="where their Huxley is, for scripts (KEY=VALUE, no secrets)")
    wh.add_argument("who")
    wh.add_argument(
        "--soloist", action="store_true", help="fail if their Soloist clashes with someone's"
    )
    wh.set_defaults(func=cmd_where)

    he = sub.add_parser("health", help="their /health, asked with their connect secret")
    he.add_argument("who")
    he.set_defaults(func=cmd_health)

    ad = sub.add_parser(
        "admin", help="their Huxley's /admin/ROUTE (token and secret never on a command line)"
    )
    ad.add_argument("who")
    ad.add_argument("route", help="firmware, firmware-offer, dev-cmd, ...")
    ad.add_argument("params", nargs="*", help="key=value; at most one key@- read from stdin")
    ad.set_defaults(func=cmd_admin)

    by = sub.add_parser(
        "busy", help="who is using their Huxley right now (exit 3 if anyone: a deploy waits)"
    )
    by.add_argument("who", nargs="?")
    by.add_argument("--ring", choices=RINGS, help="only the people on this ring")
    by.add_argument("-v", "--verbose", action="store_true", help="name the idle ones too")
    by.add_argument(
        "--wait", type=float, default=0, metavar="MIN", help="ask again until nobody is busy"
    )
    by.set_defaults(func=cmd_busy)

    par = sub.add_parser(
        "parity", help="compare someone's render with what they run now (names only)"
    )
    par.add_argument("who")
    par.add_argument("--persona-dir", type=Path, required=True, help="their personas directory")
    par.add_argument("--env", type=Path, required=True, help="the env file their Huxley reads")
    par.add_argument(
        "--also-env",
        type=Path,
        action="append",
        help="another env file the template unit reads for them (openai.env, secrets.env)",
    )
    par.add_argument(
        "--assume",
        action="append",
        metavar="KEY=VALUE",
        help="what they run with that their files don't say: an env default, the box's TZ, "
        "a unit setting inherited from the user manager (OOMScoreAdjust, UMask)",
    )
    par.add_argument(
        "--unit", type=Path, help="their systemd unit file (its .d drop-ins too), to compare"
    )
    par.add_argument("--person-file", type=Path, help="a draft person file (default: theirs)")
    par.set_defaults(func=cmd_parity)
    # Listed only by --help-all (they all still work).
    sub._choices_actions = [a for a in sub._choices_actions if a.dest in EVERYDAY]
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if "--help-all" in (sys.argv[1:] if argv is None else argv):
        print(__doc__)
        return 0
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    db = Database(cfg.db_path)
    try:
        code = args.func(cfg, db, Units(cfg), args)
    except (CliError, PersonFileError, SecretError) as exc:
        print(f"huxley-users: {exc}", file=sys.stderr)
        return 2
    finally:
        db.close()
    return code if isinstance(code, int) else 0


if __name__ == "__main__":
    sys.exit(main())
