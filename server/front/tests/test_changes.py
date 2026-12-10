"""T1.66 plan v3, step 4: `set`, `edit` and `history`. Every change of a
setting, wherever it's stored, prints its plan and its undo, waits for a
yes when the person is protected, and is recorded."""

from __future__ import annotations

import json
import shlex
import sys
from typing import TYPE_CHECKING

import pytest

from huxley_front.cli import main
from huxley_front.people import person_dir, settings_path
from tests.conftest import add

if TYPE_CHECKING:
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person


def _config(cfg: FrontConfig, tmp_path: Path) -> str:
    path = tmp_path / "front.toml"
    path.write_text(
        "\n".join(
            [
                f'db_path = "{cfg.db_path}"',
                f'people_root = "{cfg.people_root}"',
                f'repo_root = "{cfg.repo_root}"',
                f'stable_root = "{cfg.stable_root}"',
                "systemctl = false",
            ]
        )
    )
    return str(path)


@pytest.fixture
def person(db: Database) -> Person:
    return add(db)


def _undo(out: str) -> list[str]:
    line = next(x for x in out.splitlines() if x.strip().startswith("undo:"))
    return shlex.split(line.split("undo:", 1)[1])[1:]  # without `huxley-users`


def test_an_allowance_changes_the_database_and_nothing_restarts(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    person: Person,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _config(cfg, tmp_path)
    assert main(["--config", config, "set", person.id, "daily=2", "until=2027-01-31"]) == 0
    out = capsys.readouterr().out
    assert f"daily: {person.daily_usd} -> 2.0" in out
    assert "until: null -> 2027-01-31" in out
    assert "renders the same: no restart" in out
    assert not settings_path(cfg, person.id).exists()  # the file only for file settings
    again = db.person(person.id)
    assert again is not None and again.daily_usd == 2.0 and again.expires_on == "2027-01-31"
    assert main(["--config", config, *_undo(out)]) == 0
    back = db.person(person.id)
    assert back is not None and (back.daily_usd, back.expires_on) == (person.daily_usd, None)
    assert [c.key for c in db.changes(person.id)] == ["until", "daily", "until", "daily"]


def test_a_file_setting_renders_restarts_and_undoes(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    person: Person,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _config(cfg, tmp_path)
    args = ["set", person.id, "persona_at_boot=true", "env.HUXLEY_EVENT_NAMES=phone.status"]
    assert main(["--config", config, *args]) == 0
    out = capsys.readouterr().out
    assert "persona_at_boot: null -> true" in out
    assert "env.HUXLEY_EVENT_NAMES: null -> phone.status" in out
    assert "renders: HUXLEY_PERSONA_AT_BOOT unset -> true" in out
    assert "renders: HUXLEY_EVENT_NAMES unset -> phone.status" in out
    assert f"rendered {person.id} and restarted" in out  # not running: idle, at once
    env = (person_dir(cfg, person.id) / "huxley.env").read_text()
    assert "HUXLEY_PERSONA_AT_BOOT=true" in env and "HUXLEY_EVENT_NAMES=phone.status" in env
    assert person.connect_secret not in out  # never a secret, even as a rendered difference
    assert main(["--config", config, *_undo(out), "--no-restart"]) == 0
    assert settings_path(cfg, person.id).read_text() == ""  # back to no settings
    env = (person_dir(cfg, person.id) / "huxley.env").read_text()
    assert "HUXLEY_PERSONA_AT_BOOT" not in env and "HUXLEY_EVENT_NAMES" not in env


def test_a_bad_value_changes_nothing_and_names_the_real_file(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    person: Person,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _config(cfg, tmp_path)
    assert main(["--config", config, "set", person.id, "ring=sideways"]) == 2
    err = capsys.readouterr().err
    assert str(settings_path(cfg, person.id)) in err and "ring must be one of" in err
    assert main(["--config", config, "set", person.id, "colour=blue"]) == 2
    assert "no setting 'colour'" in capsys.readouterr().err
    assert main(["--config", config, "set", person.id, "overlay={}"]) == 2
    assert "huxley-users edit" in capsys.readouterr().err
    assert main(["--config", config, "set", person.id, "timezone=Mars/Base"]) == 2
    assert main(["--config", config, "set", person.id, "daily=lots"]) == 2
    assert main(["--config", config, "set", person.id]) == 2  # nothing changes
    assert not settings_path(cfg, person.id).exists()
    assert db.changes(person.id) == []


def test_someone_protected_needs_a_yes(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    person: Person,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = settings_path(cfg, person.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Ana: careful, she uses it all day.\nprotected: true\n")
    config = _config(cfg, tmp_path)
    assert main(["--config", config, "set", person.id, "persona_at_boot=true"]) == 1
    assert "held" in capsys.readouterr().err
    assert path.read_text() == "# Ana: careful, she uses it all day.\nprotected: true\n"
    assert main(["--config", config, "set", person.id, "persona_at_boot=true", "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert db.changes(person.id) == []
    assert main(["--config", config, "set", person.id, "persona_at_boot=true", "--yes"]) == 0
    assert path.read_text() == (
        "# Ana: careful, she uses it all day.\nprotected: true\npersona_at_boot: true\n"
    )  # her comment kept


def test_edit_plans_the_whole_file_like_set(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    person: Person,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    editor = tmp_path / "editor.py"
    editor.write_text(
        "import sys\n"
        "open(sys.argv[1], 'a').write('lan: true\\nenv:\\n  HUXLEY_OPENAI_MODEL: gpt-x\\n')\n"
    )
    monkeypatch.setenv("EDITOR", f"{shlex.quote(sys.executable)} {shlex.quote(str(editor))}")
    config = _config(cfg, tmp_path)
    assert main(["--config", config, "edit", person.id, "--no-restart"]) == 0
    out = capsys.readouterr().out
    assert "lan: null -> true" in out and "env.HUXLEY_OPENAI_MODEL: null -> gpt-x" in out
    assert "renders: HUXLEY_SERVER_HOST 127.0.0.1 -> 0.0.0.0" in out
    assert "lan: true" in settings_path(cfg, person.id).read_text()

    editor.write_text("import sys\nopen(sys.argv[1], 'a').write('ring: sideways\\n')\n")
    assert main(["--config", config, "edit", person.id]) == 2
    err = capsys.readouterr().err
    assert "ring must be one of" in err and "your edit:" in err
    assert "sideways" not in settings_path(cfg, person.id).read_text()


def test_history_says_what_changed_when_and_by_whom(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    person: Person,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db.update_person(person.id, timezone="America/Bogota")
    config = _config(cfg, tmp_path)
    assert main(["--config", config, "history", person.id]) == 0
    assert "no changes recorded yet" in capsys.readouterr().out
    assert main(["--config", config, "set", person.id, "total=10", "--no-restart"]) == 0
    assert (
        main(["--config", config, "set", person.id, "keep_log_days=0", "--no-restart"]) == 2
    )  # a typo
    assert main(["--config", config, "set", person.id, "keep_logs=0", "--no-restart"]) == 0
    capsys.readouterr()
    assert main(["--config", config, "history", person.id]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split("  ", 1)[1] for line in lines] == [
        f"cli   total: {person.total_usd} -> 10.0",
        "cli   keep_logs: null -> 0",
    ]
    assert main(["--config", config, "show", person.id, "--json"]) in (0, 1)
    view = json.loads(capsys.readouterr().out)
    assert [c["key"] for c in view["changes"]] == ["keep_logs", "total"]


def test_the_old_class_comes_out_with_nothing_rendered_changing(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    person: Person,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """How grandpa's draft is rewritten: the settings the class stood for,
    said, and the class gone; the plan proves nothing renders differently,
    and its undo puts the class back."""
    config = _config(cfg, tmp_path)
    path = settings_path(cfg, person.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# theirs\nclass: tester\nlan: true\n")
    show = ["--config", config, "show", person.id]
    main(show)
    assert "class from before step 5" in capsys.readouterr().out
    args = ["set", person.id, "class=null", "introduce=true", "--no-restart"]
    assert main(["--config", config, *args]) == 0
    out = capsys.readouterr().out
    assert "class: tester -> null" in out
    assert "renders the same: no restart" in out
    assert path.read_text() == "# theirs\nlan: true\nintroduce: true\n"
    main(show)
    assert "before step 5" not in capsys.readouterr().out
    assert _undo(out)[:3] == ["set", person.id, "class=tester"]
