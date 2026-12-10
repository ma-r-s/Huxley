"""`huxley-users`: who can use Huxley through the front, and how much.

    huxley-users add ["Alex"] [--email E] [--daily 1] [--total 5] [--until 2027-01-31] [--timezone TZ]
                                        an invite: they tap it and type their own name (yours is
                                        the hint); their Huxley starts when they do
    huxley-users link alex              a fresh personal link (the old ones keep working)
    huxley-users list                   who, last seen, replies and spend
    huxley-users set alex-kim --daily 2 [--total 10] [--until DATE | --no-end] [--name N] [--timezone TZ]
    huxley-users revoke alex-kim        signed out everywhere now, links dead, their Huxley stopped
    huxley-users restore alex-kim       active again (send a new link)
    huxley-users wipe alex-kim --yes    their directory and record deleted (spend kept)
    huxley-users spend                  today, this month, per person
    huxley-users feedback               the latest "Report a problem" notes
    huxley-users render [ID] [--ring edge|stable] [--restart]
                                        rewrite people's persona files (after a deploy)
    huxley-users busy [ID] [--ring edge|stable] [-v]
                                        who is using their Huxley now; exit 3 if anyone is
    huxley-users parity grandpa --persona-dir DIR --env FILE [--also-env FILE] [--assume K=V] [--unit F]
                                        render them into a scratch directory from their person
                                        file and list what differs from what they run (names only)
    huxley-users adopt grandpa --name N --logs DIR --port 8765 --timezone TZ
                                        list someone whose Huxley already runs on its own server:
                                        their spend and replies read from its log, nothing started

A person is named by id, name or email (two with one name: use the id).
The People page (docs/multi-user.md) does add, set and revoke from the owner's phone.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from huxley_front.config import DEFAULT_CONFIG_PATH, FrontConfig, load_config
from huxley_front.db import ELSEWHERE, Database, Person, clean_name, local_day, now_utc
from huxley_front.idle import busy_reason
from huxley_front.parity import compare
from huxley_front.people import (
    Units,
    invite,
    invite_message,
    person_dir,
    render_person,
    settings_path,
)
from huxley_front.person_file import RINGS, PersonFileError, PersonSettings, load_settings

if TYPE_CHECKING:
    from collections.abc import Sequence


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


def _print_link(cfg: FrontConfig, db: Database, person: Person) -> None:
    token = db.create_invite(person.id, days=cfg.invite_days, max_uses=cfg.invite_uses)
    print("--- message to send ---")
    print(invite_message(cfg, person, token))
    print("-----------------------")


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
    print(
        f"invited {person.id}: port {person.port}, ${person.daily_usd:g}/day, "
        f"${person.total_usd:g} in all; their Huxley starts when they join"
    )
    print("--- message to send ---")
    print(invite_message(cfg, person, token))
    print("-----------------------")


def cmd_link(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    person = _person(db, args.who)
    if person.status not in ("active", "invited"):
        msg = f"{person.id} is {person.status} (huxley-users restore {person.id})"
        raise CliError(msg)
    _print_link(cfg, db, person)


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
        seen = (p.last_seen_at or "never")[:16].replace("T", " ")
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


def cmd_set(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    person = _person(db, args.who)
    if args.daily is not None or args.total is not None or args.until or args.no_end:
        _not_elsewhere(person, "an allowance or end date")
    fields: dict[str, object] = {}
    if args.daily is not None:
        fields["daily_usd"] = args.daily
    if args.total is not None:
        fields["total_usd"] = args.total
    if args.until is not None:
        fields["expires_on"] = _date(args.until)
    if args.no_end:
        fields["expires_on"] = None
    if args.name is not None:
        name = clean_name(args.name)
        if name is None:
            msg = f"not a usable name: {args.name!r} (one line, up to 40 characters)"
            raise CliError(msg)
        fields["name"] = name
    if args.email is not None:
        fields["email"] = args.email
    tz_changed = args.timezone is not None and args.timezone != person.timezone
    if args.timezone is not None:
        fields["timezone"] = _tz(args.timezone)
    if not fields:
        msg = "nothing to set"
        raise CliError(msg)
    name_changed = "name" in fields and fields["name"] != person.name
    person = db.update_person(person.id, **fields)
    if (tz_changed or name_changed) and person.status == "active":
        render_person(cfg, person)
    if tz_changed and person.status == "active":
        units.restart(person.id)
    print(f"{person.id}: " + ", ".join(f"{k}={v}" for k, v in fields.items()))
    if name_changed and not tz_changed and person.status == "active":
        # A restart would cut an open call; the People page waits for it to end.
        print(
            f"their Huxley uses the name after a restart: huxley-users render {person.id} --restart"
        )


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


def _on_ring(cfg: FrontConfig, people: list[Person], ring: str | None) -> list[Person]:
    if ring is None:
        return people
    return [p for p in people if _settings(cfg, p).ring_name == ring]


def cmd_render(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> None:
    people = [_person(db, args.who)] if args.who else db.people()
    rendered = [p for p in _on_ring(cfg, people, args.ring) if p.status == "active"]
    for person in rendered:
        render_person(cfg, person)
    if rendered and cfg.systemctl:
        units.run("daemon-reload")  # a person file's class changes their unit's drop-in
    for person in rendered:
        if args.restart:
            units.restart(person.id)
        print(f"rendered {person.id}" + (" and restarted" if args.restart else ""))


def cmd_busy(cfg: FrontConfig, db: Database, units: Units, args: argparse.Namespace) -> int:
    """Exit 3 while anyone asked about is using their Huxley (a deploy waits)."""
    people = [_person(db, args.who)] if args.who else db.people()
    watched = [p for p in _on_ring(cfg, people, args.ring) if p.status in ("active", ELSEWHERE)]
    busy = 0
    for person in watched:
        why = busy_reason(cfg, person, _settings(cfg, person))
        if why is not None:
            busy += 1
            print(f"{person.id}: busy, {why}")
        elif args.verbose:
            print(f"{person.id}: idle")
    return 3 if busy else 0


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
    if lines:
        msg = f"{len(lines)} difference(s) between {person.id}'s render and what they run"
        raise CliError(msg)
    print(f"{person.id}: the render matches what they run")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="huxley-users",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="invite someone")
    add.add_argument("name", nargs="?", help="a hint: they type their own name when they join")
    add.add_argument("--email")
    add.add_argument("--daily", type=float)
    add.add_argument("--total", type=float)
    add.add_argument("--until", help="last day, YYYY-MM-DD")
    add.add_argument("--timezone", help="IANA name; otherwise their phone's, at first visit")
    add.set_defaults(func=cmd_add)

    for name, func, text in (
        ("link", cmd_link, "a fresh personal link"),
        ("revoke", cmd_revoke, "cut someone off now"),
        ("restore", cmd_restore, "undo revoke"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("who")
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

    st = sub.add_parser("set", help="change someone's allowance, end date, name, timezone")
    st.add_argument("who")
    st.add_argument("--daily", type=float)
    st.add_argument("--total", type=float)
    st.add_argument("--until")
    st.add_argument("--no-end", action="store_true")
    st.add_argument("--name")
    st.add_argument("--email")
    st.add_argument("--timezone")
    st.set_defaults(func=cmd_set)

    sub.add_parser("list", help="everyone").set_defaults(func=cmd_list)
    sub.add_parser("spend", help="this month's spend").set_defaults(func=cmd_spend)
    fb = sub.add_parser("feedback", help="latest problem reports")
    fb.add_argument("--limit", type=int, default=20)
    fb.set_defaults(func=cmd_feedback)

    rd = sub.add_parser("render", help="rewrite persona files (after a deploy)")
    rd.add_argument("who", nargs="?")
    rd.add_argument("--ring", choices=RINGS, help="only the people on this ring")
    rd.add_argument("--restart", action="store_true")
    rd.set_defaults(func=cmd_render)

    by = sub.add_parser(
        "busy", help="who is using their Huxley right now (exit 3 if anyone: a deploy waits)"
    )
    by.add_argument("who", nargs="?")
    by.add_argument("--ring", choices=RINGS, help="only the people on this ring")
    by.add_argument("-v", "--verbose", action="store_true", help="name the idle ones too")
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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    db = Database(cfg.db_path)
    try:
        code = args.func(cfg, db, Units(cfg), args)
    except (CliError, PersonFileError) as exc:
        print(f"huxley-users: {exc}", file=sys.stderr)
        return 2
    finally:
        db.close()
    return code if isinstance(code, int) else 0


if __name__ == "__main__":
    sys.exit(main())
