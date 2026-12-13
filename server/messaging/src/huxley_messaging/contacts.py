"""Contacts by spoken name, phone numbers, and when a message came.

The persona's contacts are one file, `contacts.json` in its data dir: a flat
JSON object of lowercase names to E.164 phones, shared by every messaging
skill a persona may run.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from typing import TYPE_CHECKING

import phonenumbers

if TYPE_CHECKING:
    from pathlib import Path
    from zoneinfo import ZoneInfo

CONTACTS_FILE = "contacts.json"
_VALID_PHONE_RE = re.compile(r"^\+\d{7,15}$")


def normalize_phone(raw: str) -> str:
    """Strip whitespace + hyphens + parens from a phone number string.

    Persona YAML may have phones in various formats ("+57 300 000 0073",
    "+573000000073", "+57-300-000-0073"); normalize to the canonical
    "+NN...". pyrogram is forgiving but normalization helps matching.
    """
    return re.sub(r"[\s\-()]", "", raw.strip())


def load_contacts(data_dir: Path) -> dict[str, str]:
    """Load contacts.json from the persona data dir. Returns {} on missing/corrupt."""
    path = data_dir / CONTACTS_FILE
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        return {
            str(k).lower().strip(): normalize_phone(str(v))
            for k, v in raw.items()
            if isinstance(v, str) and v
        }
    except Exception:
        return {}


def save_contacts(data_dir: Path, contacts: dict[str, str]) -> None:
    """Atomically write contacts dict to contacts.json in the persona data dir."""
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / CONTACTS_FILE
    tmp = path.with_suffix(".json.tmp")
    tmp.touch(mode=0o600)
    tmp.chmod(0o600)  # names and numbers: for this user only
    tmp.write_text(json.dumps(contacts, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.rename(path)


def lang_bucket(language: str) -> str:
    """The language the skills have texts for: es, en or fr; anything else is en."""
    code = (language or "en").lower()
    for key in ("es", "en", "fr"):
        if code.startswith(key):
            return key
    return "en"


# Digits read one by one, in groups (a 10-digit Colombian mobile reads
# 3-3-4), so he can repeat or note his number.
_DIGIT_WORDS: dict[str, tuple[str, ...]] = {
    "es": ("cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve"),
    "en": ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"),
    "fr": ("zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf"),
}


def real_number(phone: str) -> bool:
    """A number that can exist: the shape check, then the country's own
    numbering plan (lengths and prefixes), so a dropped digit is caught."""
    if not _VALID_PHONE_RE.match(phone):
        return False
    try:
        return phonenumbers.is_valid_number(phonenumbers.parse(phone, None))
    except phonenumbers.NumberParseException:
        return False


def complete_number(phone_raw: str, default_country_code: str | None) -> str:
    """A number as the user said it -> "+" and every digit, with the
    persona's default country code when he left the code out.

    Only digits and a leading "+" count ("300.123.4567" too). The model is
    asked for the digits as said, with "+" only for another country, so with
    a persona default:
      1) No "+": the persona's country, unless the digits already carry
         its code ("573000000076"). An extra digit then stays local and
         is refused by `real_number` instead of passing as some foreign
         number.
      2) "+" with local-only digits and no code ("+3000000076", the old
         LLM failure mode): <= 10 digits get the code too.
      3) "+" and 11 or more digits: as given ("+34612345678" Spain).
    """
    had_plus = phone_raw.strip().startswith("+")
    digits = re.sub(r"\D", "", phone_raw)
    as_given = "+" + digits
    if not default_country_code:
        return as_given
    cc_digits = default_country_code.lstrip("+")
    if had_plus:
        local = not digits.startswith(cc_digits) and len(digits) <= 10
    else:
        local = not (digits.startswith(cc_digits) and real_number(as_given))
    return default_country_code + digits if local else as_given


def spoken_number(phone: str, country_code: str | None, lang: str) -> str:
    """'+573000000073' with country code '+57' -> 'tres cero cero, cero
    cero cero, cero cero siete tres'. Another country keeps its code."""
    digits = "".join(c for c in phone if c.isdigit())
    cc = "".join(c for c in (country_code or "") if c.isdigit())
    if cc and digits.startswith(cc) and len(digits) > len(cc) + 6:
        digits = digits[len(cc) :]
    if len(digits) == 10:
        groups = [digits[:3], digits[3:6], digits[6:]]
    else:
        groups = [digits[i : i + 3] for i in range(0, len(digits), 3)]
        if len(groups) > 1 and len(groups[-1]) == 1:
            groups[-2:] = [groups[-2] + groups[-1]]
    words = _DIGIT_WORDS.get(lang, _DIGIT_WORDS["en"])
    return ", ".join(" ".join(words[int(d)] for d in g) for g in groups)


_DAYS = {
    "es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "fr": ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"),
}
_WHEN = {
    "es": ("hoy a las {t}", "ayer a las {t}", "el {d} a las {t}"),
    "en": ("today at {t}", "yesterday at {t}", "on {d} at {t}"),
    "fr": ("aujourd'hui à {t}", "hier à {t}", "{d} à {t}"),
}


def message_when(ts: float, now: float, tz: ZoneInfo, lang: str) -> str:
    """When a message came, in his time: "hoy a las 10:15", "ayer a las
    08:05", "el lunes a las 19:40"."""
    when = datetime.fromtimestamp(ts, tz)
    days = (datetime.fromtimestamp(now, tz).date() - when.date()).days
    today, yesterday, other = _WHEN.get(lang, _WHEN["en"])
    clock = f"{when:%H:%M}"
    if days <= 0:
        return today.format(t=clock)
    if days == 1:
        return yesterday.format(t=clock)
    return other.format(d=_DAYS.get(lang, _DAYS["en"])[when.weekday()], t=clock)


def message_day(ts: float, tz: ZoneInfo, lang: str) -> str:
    """The same, by weekday even for today ("el lunes a las 19:40"): for a
    line that may be heard days after it was written."""
    when = datetime.fromtimestamp(ts, tz)
    _, _, by_day = _WHEN.get(lang, _WHEN["en"])
    return by_day.format(d=_DAYS.get(lang, _DAYS["en"])[when.weekday()], t=f"{when:%H:%M}")


def spoken_name(name: str) -> str:
    """A contact key as a name is written: "juan miguel" -> "Juan Miguel"."""
    return " ".join(w[:1].upper() + w[1:] for w in name.split())


def fold_name(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.lower())
    return "".join(
        c for c in plain if not unicodedata.combining(c) and (c.isalnum() or c.isspace())
    )


def match_contact(words: list[str], contacts: dict[str, str]) -> str | None:
    """The contact these words name: the whole name, or the only contact
    whose name holds all the words ("juan miguel" -> "juan miguel ruiz")
    or whose words all were said. Two candidates ("adela" with Adela Ruiz
    and Adela Sabogal) is no answer: the caller asks which."""
    if not words:
        return None
    asked = " ".join(words)
    for name in contacts:
        if fold_name(name) == asked:
            return name
    fits = [
        name
        for name in contacts
        if set(words) <= set(fold_name(name).split()) or set(fold_name(name).split()) <= set(words)
    ]
    return fits[0] if len(fits) == 1 else None


def contact_key(name: str, contacts: dict[str, str]) -> str | None:
    """The saved contact a spoken name means: exact, else the one match."""
    if name in contacts:
        return name
    return match_contact(fold_name(name).split(), contacts)
