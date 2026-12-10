"""T1.66: a person file instead of a code path. A household person's
persona passes through as written; a tester renders exactly as before."""

from __future__ import annotations

import shutil
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
import yaml

from huxley_front.cli import main
from huxley_front.parity import compare, read_env, yaml_diff
from huxley_front.people import render_person, settings_path, write_unit_dropin
from huxley_front.person_file import (
    HOUSEHOLD,
    PersonFileError,
    PersonSettings,
    load_settings,
    merge,
    unit_dropin,
)
from tests.conftest import REPO, add

if TYPE_CHECKING:
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

# What the repo ships for the household persona: never its data/.
SHIPPED = ("persona.yaml", "README.md", "books", "sounds")

HOUSEHOLD_FILE = """\
class: household
personas: [abuelos]
persona: abuelos
persona_at_boot: true
env:
  HUXLEY_EVENT_NAMES: phone.status
"""


def stable_personas(cfg: FrontConfig) -> Path:
    return cfg.stable_root / "server" / "personas"


@pytest.fixture
def with_abuelos(cfg: FrontConfig) -> FrontConfig:
    """The household persona in the stable checkout (a household
    person's default ring), not in the front's."""
    src = REPO / "server" / "personas" / "abuelos"
    dst = stable_personas(cfg) / "abuelos"
    dst.mkdir(parents=True)
    (stable_personas(cfg) / "_shared" / "sounds").mkdir(parents=True)
    for name in SHIPPED:
        if (src / name).is_dir():
            shutil.copytree(src / name, dst / name)
        else:
            shutil.copy(src / name, dst / name)
    return cfg


def _household(cfg: FrontConfig, db: Database, text: str = HOUSEHOLD_FILE) -> Person:
    person = add(db, name="Grandpa", timezone="America/Bogota")
    path = settings_path(cfg, person.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return person


def _loaded(path: Path) -> dict[str, object]:
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, dict)
    return data


def test_no_file_is_a_tester(tmp_path: Path) -> None:
    settings = load_settings(tmp_path / "missing.yaml")
    assert settings == PersonSettings()
    assert settings.tester and settings.wants_secret and settings.keep_days == 30
    assert settings.ring_name == "edge"
    assert unit_dropin(settings, stable_root=tmp_path) is None


def test_a_tester_file_renders_byte_for_byte_like_no_file(cfg: FrontConfig, db: Database) -> None:
    person = add(db, timezone="America/Los_Angeles")
    root = render_person(cfg, person)
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    settings_path(cfg, person.id).write_text("class: tester\n")
    render_person(cfg, person)
    after = {
        p.relative_to(root): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and p.name != "person.yaml"
    }
    assert after == before


def test_household_persona_is_theirs_as_written(with_abuelos: FrontConfig, db: Database) -> None:
    cfg = with_abuelos
    person = _household(cfg, db)
    root = render_person(cfg, person)
    raw = _loaded(stable_personas(cfg) / "abuelos" / "persona.yaml")
    rendered = _loaded(root / "personas" / "abuelos" / "persona.yaml")
    # From the stable checkout, his ring, with its shared sounds.
    assert (root / "personas" / "_shared").resolve() == (
        stable_personas(cfg) / "_shared"
    ).resolve()
    # No name line (his prompt forbids names), his own news place, his
    # recording: nothing a tester's render changes.
    assert rendered == raw
    assert "recording" in rendered
    # What the persona ships besides its YAML: the spoken "unavailable"
    # clip and the Spotify shelf.
    out = root / "personas" / "abuelos"
    assert (out / "sounds" / "unavailable.wav").is_file()
    assert (out / "books" / "shelf.json").is_file()
    # Only his persona is rendered; the testers' are not.
    assert not (root / "personas" / "chief").exists()


def test_household_env(with_abuelos: FrontConfig, db: Database) -> None:
    cfg = with_abuelos
    person = _household(cfg, db)
    env = read_env(render_person(cfg, person) / "huxley.env")
    assert env["HUXLEY_PERSONA"] == "abuelos"
    assert env["HUXLEY_PERSONA_AT_BOOT"] == "true"
    assert env["HUXLEY_EVENT_NAMES"] == "phone.status"
    assert env["TZ"] == "America/Bogota"
    # His walkie connects straight to his Huxley until the device door:
    # a connect secret would lock it out. And his logs are kept.
    assert "HUXLEY_CONNECT_SECRET" not in env
    assert "HUXLEY_LOG_KEEP_DAYS" not in env


def test_secret_and_keep_days_can_be_set(with_abuelos: FrontConfig, db: Database) -> None:
    cfg = with_abuelos
    person = _household(cfg, db, HOUSEHOLD_FILE + "connect_secret: true\nlog_keep_days: 90\n")
    env = read_env(render_person(cfg, person) / "huxley.env")
    assert env["HUXLEY_CONNECT_SECRET"] == person.connect_secret
    assert env["HUXLEY_LOG_KEEP_DAYS"] == "90"
    assert env["HUXLEY_SERVER_HOST"] == "127.0.0.1"


def test_lan_listens_everywhere(with_abuelos: FrontConfig, db: Database) -> None:
    cfg = with_abuelos
    person = _household(cfg, db, HOUSEHOLD_FILE + "lan: true\n")
    env = read_env(render_person(cfg, person) / "huxley.env")
    assert env["HUXLEY_SERVER_HOST"] == "0.0.0.0"


def test_overlay_merges_replaces_and_deletes(with_abuelos: FrontConfig, db: Database) -> None:
    cfg = with_abuelos
    text = HOUSEHOLD_FILE + (
        "overlay:\n"
        "  abuelos:\n"
        "    skills:\n"
        "      news: {location: Elsewhere}\n"
        "      spotify: null\n"
        "    constraints: [never_say_no]\n"
    )
    person = _household(cfg, db, text)
    rendered = _loaded(render_person(cfg, person) / "personas" / "abuelos" / "persona.yaml")
    raw = _loaded(stable_personas(cfg) / "abuelos" / "persona.yaml")
    skills = rendered["skills"]
    raw_skills = raw["skills"]
    assert isinstance(skills, dict) and isinstance(raw_skills, dict)
    assert skills["news"]["location"] == "Elsewhere"
    assert skills["news"]["latitude"] == raw_skills["news"]["latitude"]  # merged, not replaced
    assert "spotify" not in skills
    assert rendered["constraints"] == ["never_say_no"]
    assert yaml_diff(raw, rendered) == [
        "differs: constraints",
        "differs: skills.news.location",
        "only theirs: skills.spotify",
    ]


def test_merge_leaves_its_input_alone() -> None:
    base = {"a": {"b": [1, 2]}, "c": 1}
    out = merge(base, {"a": {"b": [3]}, "c": None, "d": {"e": 1}})
    assert out == {"a": {"b": [3]}, "d": {"e": 1}}
    assert base == {"a": {"b": [1, 2]}, "c": 1}


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("colour: blue\n", "unknown setting"),
        ("class: vip\n", "class must be"),
        ("personas: []\n", "non-empty list"),
        ("personas: [abuelos]\npersona: chief\n", "not in personas"),
        ("persona_at_boot: yes please\n", "true or false"),
        ("log_keep_days: -1\n", "whole number"),
        ("env: {HUXLEY_SERVER_PORT: 1}\n", "set by the front"),
        ("env: {PATH: /tmp}\n", "not a HUXLEY_ setting"),
        ("env: {HUXLEY_X: [1]}\n", "single value"),
        ("overlay: {abuelos: [1]}\n", "must be a mapping"),
        ("ring: beta\n", "ring must be"),
        ("- a list\n", "must be a mapping"),
    ],
)
def test_bad_files_are_refused(tmp_path: Path, text: str, fragment: str) -> None:
    path = tmp_path / "person.yaml"
    path.write_text(text)
    with pytest.raises(PersonFileError, match=fragment):
        load_settings(path)


def test_a_persona_the_repo_lacks_is_refused(cfg: FrontConfig, db: Database) -> None:
    person = _household(cfg, db)  # no abuelos in this checkout
    with pytest.raises(PersonFileError, match="no persona 'abuelos'"):
        render_person(cfg, person)


def test_unit_dropin_by_class_and_ring(cfg: FrontConfig, tmp_path: Path) -> None:
    on = replace(cfg, systemctl=True, units_dir=tmp_path / "units")
    household = PersonSettings(klass=HOUSEHOLD)
    path = on.units_dir / "huxley-person@grandpa.service.d" / "person.conf"
    assert write_unit_dropin(on, "grandpa", household) is True
    text = path.read_text()
    # Never gives up (walkie traffic never passes the front to start it
    # again), is never behind the testers, and runs the stable checkout.
    assert "StartLimitIntervalSec=0" in text
    assert "MemoryMax=infinity" in text and "OOMScoreAdjust=200" in text
    assert f"uv run --project {on.stable_root} --package huxley huxley" in text
    assert write_unit_dropin(on, "grandpa", household) is False
    # A household person on the edge ring: the priorities, the front's code.
    edge = unit_dropin(PersonSettings(klass=HOUSEHOLD, ring="edge"), stable_root=on.stable_root)
    assert edge is not None and "StartLimitIntervalSec=0" in edge and "ExecStart" not in edge
    # A tester on the stable ring: only the code changes.
    stable = unit_dropin(PersonSettings(ring="stable"), stable_root=on.stable_root)
    assert stable is not None and "ExecStart=" in stable and "MemoryMax" not in stable
    assert write_unit_dropin(on, "grandpa", PersonSettings()) is True
    assert not path.exists()


def test_a_household_person_on_the_edge_ring_renders_from_the_front(
    with_abuelos: FrontConfig, db: Database
) -> None:
    person = _household(with_abuelos, db, HOUSEHOLD_FILE + "ring: edge\n")
    with pytest.raises(PersonFileError, match="huxley-front|repo"):
        render_person(with_abuelos, person)  # abuelos is only in the stable checkout


def test_the_template_waits_for_nobody() -> None:
    unit = (REPO / "scripts" / "pi" / "huxley-person@.service").read_text()
    assert "8765" not in unit
    assert "EnvironmentFile=-%h/huxley-people/%i/secrets.env" in unit


def test_parity_with_what_he_runs(
    with_abuelos: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = with_abuelos
    person = _household(cfg, db)
    theirs = tmp_path / "theirs"
    shutil.copytree(stable_personas(cfg), theirs)
    secret = "s3cret-value-never-printed"
    env = tmp_path / ".env"
    env.write_text(
        f"HUXLEY_PERSONA=abuelos\nHUXLEY_PERSONA_AT_BOOT=true\nHUXLEY_DEVICE_TOKEN={secret}\n"
        "HUXLEY_EVENT_NAMES=phone.status\nHUXLEY_SERVER_PORT=1\n"
    )
    secrets = tmp_path / "secrets.env"
    secrets.write_text(f"HUXLEY_DEVICE_TOKEN={secret}\n")
    lines = compare(
        cfg,
        person,
        load_settings(settings_path(cfg, person.id)),
        persona_dir=theirs,
        env_file=env,
        also_env=[secrets],
    )
    assert lines == [
        "env: only rendered: HUXLEY_LOG_FILE",
        "env: only rendered: HUXLEY_SERVER_HOST",
        "env: only rendered: TZ",
        "env: differs: HUXLEY_SERVER_PORT",
    ]
    # What he runs with but his file doesn't say: stated, not hidden.
    assumed = {
        "HUXLEY_LOG_FILE": "logs/huxley.log",
        "HUXLEY_SERVER_HOST": "127.0.0.1",
        "TZ": "America/Bogota",
        "HUXLEY_SERVER_PORT": "9",  # his file says 1: his file wins
    }
    still = compare(
        cfg,
        person,
        load_settings(settings_path(cfg, person.id)),
        persona_dir=theirs,
        env_file=env,
        also_env=[secrets],
        assume=assumed,
    )
    assert still == ["env: differs: HUXLEY_SERVER_PORT"]
    # The CLI: names only, and a failing exit while anything differs.
    db.close()
    config = tmp_path / "front.toml"
    config.write_text(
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
    argv = ["--config", str(config), "parity", person.id, "--persona-dir", str(theirs)]
    code = main([*argv, "--env", str(env), "--also-env", str(secrets)])
    out = capsys.readouterr()
    assert code == 2
    assert "differs: HUXLEY_SERVER_PORT" in out.out
    assert secret not in out.out + out.err
    # A shipped file he has and the render lacks is named.
    (theirs / "abuelos" / "sounds" / "extra.wav").write_bytes(b"x")
    assert main([*argv, "--env", str(env)]) == 2
    assert "persona abuelos: sounds differs" in capsys.readouterr().out
    assert main([*argv, "--env", str(env), "--assume", "nonsense"]) == 2
    assert "KEY=VALUE" in capsys.readouterr().err


def test_parity_of_the_unit(with_abuelos: FrontConfig, db: Database, tmp_path: Path) -> None:
    """His unit (the repo's copy) against the template plus his drop-in:
    only what moving him changes on purpose."""
    cfg = replace(with_abuelos, units_dir=tmp_path / "units")
    cfg.units_dir.mkdir()
    shutil.copy(REPO / "scripts" / "pi" / "huxley-person@.service", cfg.units_dir)
    person = _household(cfg, db, HOUSEHOLD_FILE + "lan: true\n")
    theirs = tmp_path / "theirs"
    shutil.copytree(stable_personas(cfg), theirs)
    env = tmp_path / ".env"
    env.write_text("")
    lines = compare(
        cfg,
        person,
        load_settings(settings_path(cfg, person.id)),
        persona_dir=theirs,
        env_file=env,
        # Inherited from the user manager on the Pi (systemd 255), measured.
        assume={"OOMScoreAdjust": "200", "UMask": "0002"},
        unit_file=REPO / "scripts" / "pi" / "huxley-user.service",
    )
    unit = [line for line in lines if line.startswith("unit:")]
    assert [line.split(" (")[0] for line in unit] == [
        "unit: differs: ExecStart",  # the same command, pointed at the stable checkout
        "unit: differs: WorkingDirectory",  # his own directory, not the checkout's
        "unit: differs: StartLimit",  # never gives up (his: 5 in 10 s, never reached at 3 s)
    ]
    assert "theirs 5 in 10s; rendered none" in unit[2]


def test_unit_reader_reads_as_systemd_does() -> None:
    from huxley_front.parity import read_unit, unit_diff

    base = (
        "[Service]\n"
        "ExecStart=%h/bin/run \\\n  --flag 100%%\n"
        "Environment=PATH=/a SECRETISH=one\n"
        "IOWeight=20\n"
    )
    theirs = read_unit([base], home="/home/m", instance="x")
    assert theirs["ExecStart"] == "/home/m/bin/run --flag 100%"
    # A second ExecStart without a reset: both show (systemd refuses it).
    two = read_unit([base, "[Service]\nExecStart=/other\n"], home="/h", instance="x")
    assert " ; " in two["ExecStart"]
    reset = read_unit([base, "[Service]\nExecStart=\nExecStart=/other\n"], home="/h", instance="x")
    assert reset["ExecStart"] == "/other"
    ours = read_unit(
        [base.replace("SECRETISH=one", "SECRETISH=two")], home="/home/m", instance="x"
    )
    lines = unit_diff(theirs, ours, {})
    # By name, never the value.
    assert "unit: differs: Environment (SECRETISH)" in lines
    assert not any("one" in line or "two" in line for line in lines)
    # Not compared, and said so as a note (which doesn't count).
    assert "note: unit: not compared: IOWeight" in lines


def test_parity_reads_template_dropins_and_keeps_unit_assumptions_out_of_env(
    with_abuelos: FrontConfig, db: Database, tmp_path: Path
) -> None:
    cfg = replace(with_abuelos, units_dir=tmp_path / "units")
    cfg.units_dir.mkdir()
    shutil.copy(REPO / "scripts" / "pi" / "huxley-person@.service", cfg.units_dir)
    extra = cfg.units_dir / "huxley-person@.service.d"
    extra.mkdir()
    (extra / "zz-limits.conf").write_text("[Service]\nRestartSec=7\n")
    person = _household(cfg, db, HOUSEHOLD_FILE + "lan: true\n")
    theirs = tmp_path / "theirs"
    shutil.copytree(stable_personas(cfg), theirs)
    env = tmp_path / ".env"
    env.write_text("")
    lines = compare(
        cfg,
        person,
        load_settings(settings_path(cfg, person.id)),
        persona_dir=theirs,
        env_file=env,
        assume={"OOMScoreAdjust": "200", "UMask": "0002", "StartLimitBurst": "5"},
        unit_file=REPO / "scripts" / "pi" / "huxley-user.service",
    )
    # The template's own drop-in sorts after person.conf: its 7 s wins.
    assert any(
        line.startswith("unit: differs: RestartSec (theirs 3s; rendered 7s)") for line in lines
    )
    assert not any("StartLimitBurst" in line for line in lines if line.startswith("env:"))


def test_a_secret_never_goes_in_the_person_file(tmp_path: Path) -> None:
    """The file is shown (`show`, the page) and its changes recorded."""
    path = tmp_path / "person.yaml"
    for name in ("HUXLEY_ADMIN_TOKEN", "HUXLEY_OPENAI_API_KEY", "HUXLEY_SOME_PASSWORD"):
        path.write_text(f"env:\n  {name}: x\n")
        with pytest.raises(PersonFileError, match="looks like a secret"):
            load_settings(path)
    path.write_text("env:\n  HUXLEY_EVENT_NAMES: phone.status\n  HUXLEY_KEYWORDS: a\n")
    assert load_settings(path).env["HUXLEY_EVENT_NAMES"] == "phone.status"
