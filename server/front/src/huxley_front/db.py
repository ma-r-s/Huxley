"""The front's database: people, invite links, sign-ins, spend, feedback.

SQLite in WAL mode, shared by the front and `huxley-users` (both write;
every write is one short transaction). Tokens are stored as SHA-256
digests only: the database alone can't sign anyone in.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    daily_usd REAL NOT NULL,
    total_usd REAL NOT NULL,
    expires_on TEXT,
    timezone TEXT,
    port INTEGER NOT NULL UNIQUE,
    connect_secret TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT
);
CREATE TABLE IF NOT EXISTS invites (
    token_hash TEXT PRIMARY KEY,
    person_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    uses INTEGER NOT NULL DEFAULT 0,
    max_uses INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    person_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS spend (
    person_id TEXT NOT NULL,
    day TEXT NOT NULL,
    usd REAL NOT NULL DEFAULT 0,
    replies INTEGER NOT NULL DEFAULT 0,
    audio_seconds REAL NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (person_id, day)
);
CREATE TABLE IF NOT EXISTS log_positions (
    person_id TEXT PRIMARY KEY,
    inode INTEGER NOT NULL,
    pos INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id TEXT NOT NULL,
    at TEXT NOT NULL,
    by TEXT NOT NULL,
    key TEXT NOT NULL,
    old TEXT,
    new TEXT
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id TEXT NOT NULL,
    at TEXT NOT NULL,
    persona TEXT,
    turn_id TEXT,
    note TEXT NOT NULL
);
"""


# A person whose Huxley runs on its own server (grandpa's, from before the
# front): listed, their spend and replies read from that server's log
# (linked into their directory), but the front doesn't start, render,
# sign in, cap or revoke it. T1.66 S1; moving their Huxley under the
# front (S4) turns them `active`.
ELSEWHERE = "elsewhere"


def now_utc() -> datetime:
    return datetime.now(UTC)


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def parse_iso(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_id(token: str) -> str:
    """A short, safe name for a token in logs (never the token)."""
    return token_hash(token)[:8]


def new_token() -> str:
    return secrets.token_urlsafe(32)


NAME_MAX = 40


# Zero-width non-joiner and joiner: format characters that Persian and
# Indic names (and emoji sequences) need. Bidi controls stay refused.
_JOINERS = frozenset("\u200c\u200d")


def clean_name(text: object) -> str | None:
    """A name someone typed, safe to keep: one line, no control or format
    characters, spaces collapsed, 1-40 characters. None: not usable."""
    if not isinstance(text, str):
        return None
    if any(
        unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") and ch not in _JOINERS for ch in text
    ):
        return None
    name = " ".join(text.split())
    if not name or len(name) > NAME_MAX:
        return None
    return name


def valid_timezone(text: object) -> str | None:
    if not isinstance(text, str) or not 0 < len(text) <= 64:
        return None
    try:
        ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return text


def zone(name: str | None) -> ZoneInfo:
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return ZoneInfo("UTC")


def local_day(person_tz: str | None, moment: datetime) -> str:
    """The person's calendar day for `moment`: allowances reset at their midnight."""
    return moment.astimezone(zone(person_tz)).date().isoformat()


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    email: str | None
    status: str
    daily_usd: float
    total_usd: float
    expires_on: str | None
    timezone: str | None
    port: int
    connect_secret: str
    created_at: str
    last_seen_at: str | None

    def ended(self, today: date) -> bool:
        return self.expires_on is not None and today > date.fromisoformat(self.expires_on)


@dataclass(frozen=True)
class Allowance:
    today_usd: float
    daily_usd: float
    total_usd: float
    total_limit_usd: float

    def as_json(self) -> dict[str, float]:
        return {
            "today_usd": round(self.today_usd, 4),
            "daily_usd": self.daily_usd,
            "total_usd": round(self.total_usd, 4),
            "total_limit_usd": self.total_limit_usd,
        }


@dataclass(frozen=True)
class Changed:
    """One recorded change of a setting (old and new as JSON, None: unset)."""

    at: str
    by: str
    key: str
    old: str | None
    new: str | None


@dataclass(frozen=True)
class SpendRow:
    person_id: str
    day: str
    usd: float
    replies: int
    audio_seconds: float
    errors: int


class Database:
    def __init__(self, path: Path, *, any_thread: bool = False) -> None:
        """`any_thread`: one connection used by one worker at a time from
        a thread pool (the spend reader); the rest stay on the loop."""
        self.path = path
        # Its folder only for us: the WAL beside it holds connect secrets too.
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            path, timeout=10, isolation_level=None, check_same_thread=not any_thread
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=10000")
        self._conn.executescript(SCHEMA)
        path.chmod(0o600)

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    # -- people ---------------------------------------------------------

    @staticmethod
    def _person(row: sqlite3.Row | None) -> Person | None:
        return Person(**dict(row)) if row is not None else None

    def person(self, person_id: str) -> Person | None:
        row = self._conn.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
        return self._person(row)

    def id_taken(self, person_id: str) -> bool:
        """Someone has or had this id. A wiped person's spend rows stay (the
        month's total), so their id must not name a new person."""
        return bool(
            self._conn.execute(
                "SELECT 1 FROM people WHERE id = ? UNION SELECT 1 FROM spend WHERE person_id = ?",
                (person_id, person_id),
            ).fetchone()
        )

    def find_people(self, key: str) -> list[Person]:
        """By id, then everyone with that name or email, case-insensitively.
        More than one: the caller must ask for the id (names are typed by
        the people themselves now, so two Owens can happen)."""
        found = self.person(key)
        if found is not None:
            return [found]
        rows = self._conn.execute(
            "SELECT * FROM people WHERE lower(name) = lower(?) OR lower(email) = lower(?)"
            " ORDER BY created_at",
            (key, key),
        ).fetchall()
        return [Person(**dict(r)) for r in rows]

    def people(self) -> list[Person]:
        rows = self._conn.execute("SELECT * FROM people ORDER BY created_at").fetchall()
        return [Person(**dict(r)) for r in rows]

    def free_port(self, base: int) -> int:
        return self._free_port(self._conn, base)

    @staticmethod
    def _free_port(conn: sqlite3.Connection, base: int) -> int:
        used = {r[0] for r in conn.execute("SELECT port FROM people")}
        port = base
        while port in used:
            port += 1
        return port

    def add_person(
        self,
        *,
        person_id: str,
        name: str,
        email: str | None,
        daily_usd: float,
        total_usd: float,
        expires_on: str | None,
        timezone: str | None,
        port: int | None = None,
        port_base: int = 8801,
        status: str = "active",
    ) -> Person:
        """`port=None`: the first free one from `port_base`, chosen inside
        the transaction (two adds at once can't pick the same port).
        `status="invited"`: not joined yet; their Huxley starts when they do."""
        with self.tx() as c:
            c.execute(
                "INSERT INTO people (id, name, email, status, daily_usd, total_usd, expires_on,"
                " timezone, port, connect_secret, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    person_id,
                    name,
                    email,
                    status,
                    daily_usd,
                    total_usd,
                    expires_on,
                    timezone,
                    port if port is not None else self._free_port(c, port_base),
                    secrets.token_urlsafe(32),
                    iso(now_utc()),
                ),
            )
        person = self.person(person_id)
        assert person is not None
        return person

    def update_person(self, person_id: str, **fields: Any) -> Person:
        allowed = {"name", "email", "status", "daily_usd", "total_usd", "expires_on", "timezone"}
        bad = set(fields) - allowed
        if bad:
            msg = f"can't set {sorted(bad)}"
            raise ValueError(msg)
        if fields:
            cols = ", ".join(f"{k} = ?" for k in fields)
            with self.tx() as c:
                c.execute(f"UPDATE people SET {cols} WHERE id = ?", (*fields.values(), person_id))
        person = self.person(person_id)
        assert person is not None
        return person

    def record_change(
        self, person_id: str, key: str, old: str | None, new: str | None, *, by: str
    ) -> None:
        """One setting changed (T1.66 plan v3): old and new as JSON, null
        for unset. `by`: cli, page, them (the person, in the app)."""
        with self.tx() as c:
            c.execute(
                "INSERT INTO changes (person_id, at, by, key, old, new) VALUES (?, ?, ?, ?, ?, ?)",
                (person_id, iso(now_utc()), by, key, old, new),
            )

    def changes(self, person_id: str, limit: int = 20) -> list[Changed]:
        """Their latest changes, newest first."""
        rows = self._conn.execute(
            "SELECT * FROM changes WHERE person_id = ? ORDER BY id DESC LIMIT ?",
            (person_id, limit),
        ).fetchall()
        return [Changed(r["at"], r["by"], r["key"], r["old"], r["new"]) for r in rows]

    def touch_person(self, person_id: str) -> None:
        self._conn.execute(
            "UPDATE people SET last_seen_at = ? WHERE id = ?", (iso(now_utc()), person_id)
        )

    @staticmethod
    def saw(conn: sqlite3.Connection, person_id: str, moment: datetime) -> None:
        """Seen at `moment` (a reply in their log), unless seen later already."""
        stamp = iso(moment)
        conn.execute(
            "UPDATE people SET last_seen_at = ? WHERE id = ?"
            " AND (last_seen_at IS NULL OR last_seen_at < ?)",
            (stamp, person_id, stamp),
        )

    def revoke(self, person_id: str) -> None:
        """Signed out everywhere, links dead. Their data and spend stay."""
        with self.tx() as c:
            c.execute("UPDATE people SET status = 'revoked' WHERE id = ?", (person_id,))
            c.execute("DELETE FROM sessions WHERE person_id = ?", (person_id,))
            c.execute("DELETE FROM invites WHERE person_id = ?", (person_id,))

    def delete_person(self, person_id: str) -> None:
        """Gone, with links, sign-ins, log position and feedback. Spend
        rows stay, so the month's total for everyone stays true."""
        with self.tx() as c:
            c.execute("DELETE FROM log_positions WHERE person_id = ?", (person_id,))
            c.execute("DELETE FROM feedback WHERE person_id = ?", (person_id,))
            c.execute("DELETE FROM people WHERE id = ?", (person_id,))

    # -- invites --------------------------------------------------------

    def create_invite(self, person_id: str, *, days: int, max_uses: int) -> str:
        token = new_token()
        now = now_utc()
        with self.tx() as c:
            c.execute(
                "INSERT INTO invites (token_hash, person_id, created_at, expires_at, uses, max_uses)"
                " VALUES (?, ?, ?, ?, 0, ?)",
                (
                    token_hash(token),
                    person_id,
                    iso(now),
                    iso(now + timedelta(days=days)),
                    max_uses,
                ),
            )
        return token

    def check_invite(self, token: str) -> tuple[Person | None, str]:
        """(person, "ok") or (person or None, why not)."""
        row = self._conn.execute(
            "SELECT * FROM invites WHERE token_hash = ?", (token_hash(token),)
        ).fetchone()
        if row is None:
            return None, "unknown"
        person = self.person(row["person_id"])
        if person is None:
            return None, "unknown"
        if person.status not in ("active", "invited"):
            return person, "revoked"
        if person.ended(now_utc().date()):
            return person, "ended"
        if parse_iso(row["expires_at"]) < now_utc():
            return person, "expired"
        if row["uses"] >= row["max_uses"]:
            return person, "used_up"
        return person, "ok"

    def redeem_invite(
        self,
        token: str,
        *,
        session_days: int,
        name: str | None = None,
        timezone: str | None = None,
    ) -> tuple[Person | None, str, str]:
        """Spend one use of the link and open a sign-in: (person, reason, session token).

        A person who hasn't joined yet (`invited`) joins here: `name` is
        required ("name_needed" without it) and `timezone` optional, both
        written in the same transaction that spends the use, so two taps
        on Start can't make two of anything. A timezone the owner set
        (`add --timezone`) wins over the phone's.
        """
        person, reason = self.check_invite(token)
        if person is None or reason != "ok":
            return person, reason, ""
        if person.status == "invited" and not name:
            return person, "name_needed", ""
        session = new_token()
        now = now_utc()
        with self.tx() as c:
            spent = c.execute(
                "UPDATE invites SET uses = uses + 1 WHERE token_hash = ? AND uses < max_uses",
                (token_hash(token),),
            ).rowcount
            if spent == 0:
                return person, "used_up", ""
            if person.status == "invited":
                c.execute(
                    "UPDATE people SET name = ?, timezone = COALESCE(timezone, ?),"
                    " status = 'active' WHERE id = ? AND status = 'invited'",
                    (name, timezone, person.id),
                )
            c.execute(
                "INSERT INTO sessions (token_hash, person_id, created_at, last_seen_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    token_hash(session),
                    person.id,
                    iso(now),
                    iso(now),
                    iso(now + timedelta(days=session_days)),
                ),
            )
        joined = self.person(person.id)
        assert joined is not None
        return joined, "ok", session

    def invite_uses(self, token: str) -> int:
        row = self._conn.execute(
            "SELECT uses FROM invites WHERE token_hash = ?", (token_hash(token),)
        ).fetchone()
        return int(row["uses"]) if row else 0

    # -- sessions -------------------------------------------------------

    def session_person(self, session: str) -> tuple[Person | None, str]:
        """Who this sign-in is: (person, "ok") or (None or person, why not)."""
        if not session:
            return None, "no_cookie"
        row = self._conn.execute(
            "SELECT * FROM sessions WHERE token_hash = ?", (token_hash(session),)
        ).fetchone()
        if row is None:
            return None, "unknown"
        if parse_iso(row["expires_at"]) < now_utc():
            return None, "expired"
        person = self.person(row["person_id"])
        if person is None:
            return None, "unknown"
        if person.status != "active":
            return person, "revoked"
        if person.ended(now_utc().date()):
            return person, "ended"
        return person, "ok"

    def session_expires(self, session: str) -> datetime | None:
        row = self._conn.execute(
            "SELECT expires_at FROM sessions WHERE token_hash = ?", (token_hash(session),)
        ).fetchone()
        return parse_iso(row["expires_at"]) if row else None

    def extend_session(self, session: str, *, days: int) -> None:
        now = now_utc()
        self._conn.execute(
            "UPDATE sessions SET last_seen_at = ?, expires_at = ? WHERE token_hash = ?",
            (iso(now), iso(now + timedelta(days=days)), token_hash(session)),
        )

    # -- spend ----------------------------------------------------------

    def add_spend(
        self,
        conn: sqlite3.Connection,
        person_id: str,
        day: str,
        *,
        usd: float = 0.0,
        replies: int = 0,
        audio_seconds: float = 0.0,
        errors: int = 0,
    ) -> None:
        conn.execute(
            "INSERT INTO spend (person_id, day, usd, replies, audio_seconds, errors)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (person_id, day) DO UPDATE SET usd = usd + excluded.usd,"
            " replies = replies + excluded.replies,"
            " audio_seconds = audio_seconds + excluded.audio_seconds,"
            " errors = errors + excluded.errors",
            (person_id, day, usd, replies, audio_seconds, errors),
        )

    def add_audio(self, person: Person, seconds: float, usd_per_min: float) -> None:
        if seconds <= 0:
            return
        day = local_day(person.timezone, now_utc())
        with self.tx() as c:
            self.add_spend(
                c, person.id, day, usd=seconds / 60 * usd_per_min, audio_seconds=seconds
            )

    def allowance(self, person: Person) -> Allowance:
        today = local_day(person.timezone, now_utc())
        row = self._conn.execute(
            "SELECT COALESCE(SUM(usd), 0) AS total,"
            " COALESCE(SUM(CASE WHEN day = ? THEN usd ELSE 0 END), 0) AS today"
            " FROM spend WHERE person_id = ?",
            (today, person.id),
        ).fetchone()
        return Allowance(
            today_usd=float(row["today"]),
            daily_usd=person.daily_usd,
            total_usd=float(row["total"]),
            total_limit_usd=person.total_usd,
        )

    def month_usd(self, month: str | None = None) -> float:
        """Everyone together, this calendar month (UTC, by each person's day)."""
        prefix = month or now_utc().strftime("%Y-%m")
        row = self._conn.execute(
            "SELECT COALESCE(SUM(usd), 0) FROM spend WHERE day LIKE ?", (f"{prefix}-%",)
        ).fetchone()
        return float(row[0])

    def spend_rows(self, since_day: str | None = None) -> list[SpendRow]:
        rows = self._conn.execute(
            "SELECT * FROM spend WHERE day >= ? ORDER BY day, person_id", (since_day or "",)
        ).fetchall()
        return [SpendRow(**dict(r)) for r in rows]

    def log_position(self, person_id: str) -> tuple[int, int] | None:
        row = self._conn.execute(
            "SELECT inode, pos FROM log_positions WHERE person_id = ?", (person_id,)
        ).fetchone()
        return (int(row["inode"]), int(row["pos"])) if row else None

    @staticmethod
    def set_log_position(conn: sqlite3.Connection, person_id: str, inode: int, pos: int) -> None:
        conn.execute(
            "INSERT INTO log_positions (person_id, inode, pos) VALUES (?, ?, ?)"
            " ON CONFLICT (person_id) DO UPDATE SET inode = excluded.inode, pos = excluded.pos",
            (person_id, inode, pos),
        )

    # -- feedback -------------------------------------------------------

    def add_feedback(
        self, person_id: str, *, note: str, persona: str | None, turn_id: str | None
    ) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO feedback (person_id, at, persona, turn_id, note) VALUES (?, ?, ?, ?, ?)",
                (person_id, iso(now_utc()), persona, turn_id, note),
            )

    def feedback(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM feedback ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
