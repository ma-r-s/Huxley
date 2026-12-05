"""Invite links, sign-ins, allowances: the rules that keep strangers out."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta

from huxley_front.db import Database, iso, local_day, token_hash
from tests.conftest import add, sign_in


def test_a_link_signs_in_up_to_its_uses(db: Database) -> None:
    person = add(db)
    token = db.create_invite(person.id, days=14, max_uses=3)
    assert db.check_invite(token) == (person, "ok")
    for _ in range(3):
        _, reason, session = db.redeem_invite(token, session_days=180)
        assert reason == "ok"
        assert db.session_person(session) == (person, "ok")
    _, reason, session = db.redeem_invite(token, session_days=180)
    assert (reason, session) == ("used_up", "")


def test_only_digests_are_stored(db: Database) -> None:
    person = add(db)
    token = db.create_invite(person.id, days=14, max_uses=3)
    session = sign_in(db, person)
    raw = sqlite3.connect(db.path)
    stored = [
        r[0]
        for r in raw.execute(
            "SELECT token_hash FROM invites UNION SELECT token_hash FROM sessions"
        )
    ]
    raw.close()
    assert token not in stored and session not in stored
    assert token_hash(token) in stored


def test_unknown_and_expired_links(db: Database) -> None:
    person = add(db)
    assert db.check_invite("nope") == (None, "unknown")
    token = db.create_invite(person.id, days=14, max_uses=3)
    past = iso(datetime.now(UTC) - timedelta(minutes=1))
    db._conn.execute("UPDATE invites SET expires_at = ?", (past,))
    assert db.check_invite(token) == (person, "expired")


def test_revoke_signs_out_and_kills_links(db: Database) -> None:
    person = add(db)
    token = db.create_invite(person.id, days=14, max_uses=3)
    session = sign_in(db, person)
    db.revoke(person.id)
    assert db.session_person(session) == (None, "unknown")
    assert db.check_invite(token) == (None, "unknown")


def test_a_revoked_person_with_a_stale_row_is_refused(db: Database) -> None:
    person = add(db)
    session = sign_in(db, person)
    db.update_person(person.id, status="revoked")
    got, reason = db.session_person(session)
    assert reason == "revoked"


def test_an_ended_invite_period(db: Database) -> None:
    yesterday = (date.today() - timedelta(days=2)).isoformat()
    person = add(db, expires_on=yesterday)
    session = sign_in(db, add(db, "Other"))
    assert db.session_person(session)[1] == "ok"
    token = db.create_invite(person.id, days=14, max_uses=3)
    assert db.check_invite(token)[1] == "ended"


def test_expired_session(db: Database) -> None:
    person = add(db)
    session = sign_in(db, person)
    past = iso(datetime.now(UTC) - timedelta(seconds=1))
    db._conn.execute("UPDATE sessions SET expires_at = ?", (past,))
    assert db.session_person(session) == (None, "expired")
    assert db.session_person("") == (None, "no_cookie")


def test_allowance_is_today_in_their_timezone_and_all_time(db: Database) -> None:
    person = add(db, timezone="America/Los_Angeles")
    today = local_day(person.timezone, datetime.now(UTC))
    with db.tx() as c:
        db.add_spend(c, person.id, today, usd=0.25, replies=10)
        db.add_spend(c, person.id, "2020-01-01", usd=2.0, replies=80)
    allowance = db.allowance(person)
    assert round(allowance.today_usd, 4) == 0.25
    assert round(allowance.total_usd, 4) == 2.25
    assert allowance.daily_usd == 1.0 and allowance.total_limit_usd == 5.0


def test_local_day_is_their_calendar_day() -> None:
    moment = datetime(2026, 12, 5, 3, 0, tzinfo=UTC)  # 19:00 the day before in SF
    assert local_day("America/Los_Angeles", moment) == "2026-12-04"
    assert local_day(None, moment) == "2026-12-05"
    assert local_day("Not/AZone", moment) == "2026-12-05"


def test_month_total_keeps_wiped_people(db: Database) -> None:
    person = add(db)
    month = datetime.now(UTC).strftime("%Y-%m")
    with db.tx() as c:
        db.add_spend(c, person.id, f"{month}-01", usd=3.0)
    db.delete_person(person.id)
    assert db.month_usd() == 3.0


def test_audio_seconds_add_a_transcription_estimate(db: Database) -> None:
    person = add(db)
    db.add_audio(person, 60.0, 0.006)
    allowance = db.allowance(person)
    assert round(allowance.today_usd, 6) == 0.006
