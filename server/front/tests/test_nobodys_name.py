"""What ships belongs to whoever installs it (T1.69): no default, page or
app text names the project's author or points at his server."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from huxley_front import pages
from huxley_front.config import FrontConfig, config_from_dict
from huxley_front.proxy import ACCESS_MESSAGES, QUOTA_MESSAGES

ROOT = Path(__file__).resolve().parents[3]
AUTHOR = re.compile(r"\bMario\b|try\.ma-r-s\.com|walkie\.ma-r-s\.com")


def test_the_defaults_name_nobody() -> None:
    cfg = FrontConfig()
    assert cfg.public_origin == "http://127.0.0.1:8790"
    assert not [k for k, v in cfg.__dict__.items() if AUTHOR.search(str(v))]


def test_the_example_file_is_the_defaults_for_who_and_where() -> None:
    text = (ROOT / "server/front/front.example.toml").read_text()
    assert not AUTHOR.search(text)
    cfg = config_from_dict(tomllib.loads(text))
    assert (cfg.public_origin, cfg.owner_name) == (
        FrontConfig().public_origin,
        FrontConfig().owner_name,
    )


@pytest.mark.parametrize("owner", [FrontConfig().owner_name, "Dana"])
def test_every_page_and_refusal_says_the_owner_set_in_the_config(owner: str) -> None:
    shown = [
        pages.join_refused_page("expired", owner),
        pages.privacy_page(owner),
        *(m.format(owner=owner) for m in QUOTA_MESSAGES.values()),
    ]
    assert not [t for t in (*shown, *ACCESS_MESSAGES.values()) if AUTHOR.search(t)]
    assert all(owner in t for t in (shown[0], shown[1], QUOTA_MESSAGES["all"].format(owner=owner)))


def test_the_apps_words_name_nobody() -> None:
    """Comments may (history); a string a person reads may not."""
    for path in (ROOT / "clients/pwa/src/i18n/locales").glob("*.ts"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            words = "" if line.lstrip().startswith(("//", "*", "/*")) else line
            assert not AUTHOR.search(words), f"{path.name}:{n}: {line.strip()}"
