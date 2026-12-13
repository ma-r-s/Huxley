"""WhatsAppSkill against a fake service: what he asks for, what he is told,
and what happens when the service is not there."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import shutil
import subprocess
import sys
from datetime import timedelta
from types import ModuleType
from typing import TYPE_CHECKING, Any

import pytest
from fake_service import MARTA, PABLO, STRANGER, until

from huxley_sdk import AudioStream
from huxley_sdk.registry import SkillRegistry
from huxley_sdk.testing import FakeSkill
from huxley_sdk.types import ToolDefinition
from huxley_skill_whatsapp.skill import WhatsAppSkill

if TYPE_CHECKING:
    from conftest import House

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="no ffmpeg")


def said(out: dict[str, Any]) -> str:
    """The exact line the model is told to say."""
    then: str = out["then"]
    return then[then.index("«") + 1 : then.index("»")]


# --- tools ---


async def test_the_tools_are_telegrams_plus_voice_and_no_calls(house: House) -> None:
    house.config["calls"] = True
    skill = await house.boot()
    assert [t.name for t in skill.tools] == [
        "send_message",
        "confirm_send",
        "read_messages",
        "play_voice_message",
        "add_contact",
        "remove_contact",
        "list_contacts",
    ]
    assert house.last("whatsapp.calls_not_available") == {"key": "calls"}
    by_name = {t.name: t for t in skill.tools}
    assert "marta ruiz, pablo" in by_name["send_message"].description
    assert "+57" in by_name["add_contact"].description


@pytest.mark.parametrize("language", ["es", "en", "fr", "de"])
async def test_every_language_has_every_text(house: House, language: str) -> None:
    house.language = language
    skill = await house.boot()
    assert all(t.description for t in skill.tools)
    for kind in ("text", "voice", "image"):
        await house.service.arrive(MARTA, "hola" if kind == "text" else "", kind=kind)
    await until(lambda: house.turns.said, "the announcement")
    assert "{" not in house.turns.said[0]
    assert (await house.call("read_messages"))["then"]
    assert (await house.call("read_messages", name="pablo"))["then"]
    assert (await house.call("add_contact", name="ana", phone="300"))["then"]


async def test_with_telegram_in_the_persona_the_names_dont_clash(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "huxley_skill_telegram", ModuleType("huxley_skill_telegram"))
    registry = SkillRegistry()
    names = ("send_message", "read_messages", "add_contact", "remove_contact", "list_contacts")
    registry.register(
        FakeSkill("telegram", tools=[ToolDefinition(n, "telegram's") for n in names])
    )
    registry.register(WhatsAppSkill())  # raises on a clash
    assert "whatsapp_send_message" in registry.tool_names
    await house.boot()
    out = await send(house, "pablo", "SECRET", prefix="whatsapp_")
    assert out["ok"] and house.service.sent == [{"to": PABLO, "text": "SECRET"}]
    # What he is told names the tools as the model has them.
    out = await house.call("whatsapp_add_contact", name="ana", phone="3001234567")
    assert "whatsapp_add_contact" in out["then"]


async def send(house: House, name: str, text: str, prefix: str = "") -> dict[str, Any]:
    """Ask, and his yes."""
    asked = await house.call(f"{prefix}send_message", name=name, text=text)
    if not asked.get("on_yes"):
        return asked
    return await confirm(house, name, "sí", prefix)


async def test_send_message(house: House) -> None:
    await house.boot()
    # A first name finds the contact, as with Telegram.
    out = await house.call("send_message", name="Marta", text="SECRET ya almorcé")
    assert not out["ok"] and house.service.sent == []
    assert said(out) == "Le escribo a Marta Ruiz: SECRET ya almorcé. ¿Lo mando?"
    out = await confirm(house, "marta", "sí")
    assert out == {
        "ok": True,
        "contact": "marta ruiz",
        "chars": 17,
        "sent_at": "2026-12-13T15:00:00Z",
    }
    assert house.service.sent == [{"to": MARTA, "text": "SECRET ya almorcé"}]


async def confirm(house: House, name: str, answer: str, prefix: str = "") -> dict[str, Any]:
    """His answer, after the question has been said."""
    if house.skill._draft is not None:
        house.skill._draft = dataclasses.replace(house.skill._draft, wait=0.0)
    return await house.call(f"{prefix}confirm_send", name=name, answer=answer)


NOTHING = "No tengo ningún mensaje listo. ¿A quién le escribo, y qué le digo?"
ASKED = "Le escribo a Pablo: SECRET. ¿Lo mando?"
ASKED_AGAIN = "Le escribo a Pablo: SECRET. Dime sí o no: ¿lo mando?"


async def test_the_model_cant_answer_for_him(house: House) -> None:
    await house.boot()
    assert said(await house.call("confirm_send", name="pablo", answer="sí")) == NOTHING
    await house.call("send_message", name="pablo", text="SECRET")
    out = await house.call("confirm_send", name="pablo", answer="sí")  # in the same breath
    assert said(out) == ASKED
    assert house.last("whatsapp.send_held")["why"] == "not_answered"
    # A long message takes longer to read out than three seconds.
    await confirm(house, "pablo", "no")
    await house.call("send_message", name="pablo", text="a" * 300)
    assert house.skill._draft.wait > 15
    assert house.service.sent == []


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        ("No, mejor no", "said_no"),
        ("¡no!", "said_no"),
        ("que no", "said_no"),
        ("todavía no", "said_no"),
        ("ahorita no", "said_no"),
        ("", "unclear"),
        ("¿quién?", "unclear"),
        ("espera", "unclear"),
        ("¿qué hora es?", "unclear"),
        ("sí, léemelo", "unclear"),
        ("sí, pero mañana", "unclear"),
        ("bueno, yo le decía a la señora que sí vamos a ir", "unclear"),
        ("sí, cancélelo", "said_no"),
        ("bueno, déjelo así", "unclear"),
        ("sí, cámbielo", "unclear"),
        ("sí, corríjalo", "unclear"),
        ("sí, espéreme", "unclear"),
        ("sí, léamelo", "unclear"),
        ("sí, repítamelo", "unclear"),
        ("sí, más tarde", "unclear"),
        ("sí, ahorita", "unclear"),
        ("bueno, déjeme pensarlo", "unclear"),
        ("sí, me tomé la pastilla", "unclear"),
        ("eso", "unclear"),
        ("¿sí?", "unclear"),
    ],
)
async def test_anything_but_a_yes_sends_nothing(house: House, answer: str, why: str) -> None:
    await house.boot()
    await house.call("send_message", name="pablo", text="SECRET")
    out = await confirm(house, "pablo", answer)
    assert house.last("whatsapp.send_held")["why"] == why
    assert said(out) == ("Listo, no lo mandé." if why == "said_no" else ASKED_AGAIN)
    assert (house.skill._draft is None) == (why == "said_no")
    assert house.service.sent == []


@pytest.mark.parametrize(
    "answer",
    """sí | Sí, mándalo. | claro que sí | dale | Listo, mándaselo | bueno | mándele | mándale
    | envíeselo | envíelo | está bien | eso es | así es | de una | de acuerdo | ajá | sí señor
    | cómo no | claro, cómo no | mándelo no más | hágale pues | sí, a Pablo
    | sí, mándele el mensaje a mi hijo por favor""".replace("\n    ", " ").split(" | "),
)
async def test_a_plain_yes_sends_it_once(house: House, answer: str) -> None:
    await house.boot()
    await house.call("send_message", name="pablo", text="SECRET")
    assert (await confirm(house, "pablo", answer))["ok"]
    # His next press cut off "ya se lo mandé", so he says it again.
    done = "Ese mensaje ya se lo mandé a Pablo."
    assert said(await confirm(house, "pablo", "sí")) == done
    assert said(await house.call("send_message", name="pablo", text="SECRET")) == done
    assert len(house.service.sent) == 1


async def test_already_sent_is_never_said_of_one_that_wasnt(house: House) -> None:
    await house.boot()
    await house.call("send_message", name="marta", text="ya almorcé")
    assert (await confirm(house, "marta", "sí"))["ok"]
    await house.call("send_message", name="marta", text="me caí, ven")
    house.service.fail["POST /messages"] = 503
    house.service.fail_body["POST /messages"] = {"error": "not_connected"}
    assert "no tiene conexión" in said(await confirm(house, "marta", "sí"))
    assert said(await confirm(house, "marta", "sí, mándalo")) == NOTHING
    house.service.fail.clear()
    await house.call("send_message", name="marta", text="me caí, ven")
    assert (await confirm(house, "marta", "sí"))["ok"]
    assert [m["text"] for m in house.service.sent] == ["ya almorcé", "me caí, ven"]


async def test_the_same_word_again_once_they_answered(house: House) -> None:
    await house.boot()
    await house.call("send_message", name="marta", text="sí")
    assert (await confirm(house, "marta", "sí"))["ok"]
    assert "ya se lo mandé" in said(await house.call("send_message", name="marta", text="sí"))
    await house.service.arrive(MARTA, "¿y la pastilla?")
    await until(lambda: house.turns.said, "her question")
    assert (await house.call("send_message", name="marta", text="sí"))["on_yes"]


async def test_news_waits_also_after_a_send_that_failed(house: House) -> None:
    house.turns.listening.clear()
    await house.boot()
    await house.service.arrive(PABLO, "llámame")
    await until(lambda: house.turns.asked, "the announcement waits")
    await house.call("send_message", name="marta", text="SECRET")
    house.service.fail["POST /messages"] = 504
    out = await confirm(house, "marta", "sí")
    assert said(out) == "No sé si el mensaje a Marta Ruiz alcanzó a salir. ¿Lo mando otra vez?"
    house.turns.listening.set()
    await house.quiet()
    assert house.turns.said == []
    await confirm(house, "marta", "no")
    await until(lambda: house.turns.said, "the news, once that is settled")


async def test_two_messages_in_one_breath(house: House) -> None:
    await house.boot()
    await house.call("send_message", name="marta", text="ya almorcé")
    second = await house.call("send_message", name="pablo", text="ven mañana")
    assert "Un mensaje a la vez" in second["error"]
    out = await confirm(house, "pablo", "sí")  # the wrong one
    assert said(out) == "Le escribo a Marta Ruiz: ya almorcé. ¿Lo mando?"
    assert house.service.sent == []
    assert (await confirm(house, "marta", "sí"))["ok"]
    assert house.service.sent == [{"to": MARTA, "text": "ya almorcé"}]


async def test_a_change_replaces_it_and_an_old_yes_is_nothing(house: House) -> None:
    await house.boot()
    await house.call("send_message", name="pablo", text="voy mañana")
    await house.call("send_message", name="pablo", text="voy el martes")
    assert (await confirm(house, "pablo", "sí, mándalo"))["ok"]
    assert [m["text"] for m in house.service.sent] == ["voy el martes"]
    await house.call("send_message", name="marta", text="otra cosa")
    house.skill._DRAFT_S = -1
    assert said(await confirm(house, "marta", "sí")) == NOTHING
    assert len(house.service.sent) == 1


@pytest.mark.parametrize("asked", ["la esposa de pablo", "pablo gómez", "la hija de marta"])
async def test_somebody_elses_relative_is_not_the_contact(house: House, asked: str) -> None:
    await house.boot()
    assert asked in (await house.call("send_message", name=asked, text="hola"))["error"]


@pytest.mark.parametrize(
    "asked",
    ["pablo", "a pablo", "mi nieto pablo", "tío Pablo", "don pablo", "pablo por favor"],
)
async def test_how_he_names_a_contact(house: House, asked: str) -> None:
    await house.boot()
    assert (await house.call("send_message", name=asked, text="hola"))["name"] == "pablo"


async def test_a_first_name_two_share_is_the_one_he_was_asked_about(house: House) -> None:
    house.contacts({"adela ruiz": MARTA, "adela gómez": PABLO})
    await house.boot()
    assert "adela" in (await house.call("send_message", name="adela", text="hola"))["error"]
    await house.call("send_message", name="adela ruiz", text="hola")
    assert (await confirm(house, "adela", "sí"))["ok"]
    assert house.service.sent == [{"to": MARTA, "text": "hola"}]


async def test_news_waits_for_his_answer(house: House) -> None:
    """ "¿Lo mando?" and then "¿te leo el mensaje?": one "sí" for two."""
    house.turns.listening.clear()  # his phone isn't connected
    await house.boot()
    await house.service.arrive(PABLO, "llámame")
    await until(lambda: house.turns.asked, "the announcement waits")
    await house.call("send_message", name="marta", text="SECRET")
    house.turns.listening.set()  # the turn is over
    await house.quiet()
    assert house.turns.said == []
    assert (await confirm(house, "marta", "sí"))["ok"]
    await until(lambda: house.turns.said, "the news, once that is settled")
    await house.quiet()
    assert len(house.turns.said) == 1


async def test_what_he_was_just_read_is_not_news(house: House) -> None:
    house.turns.listening.clear()
    await house.boot()
    await house.service.arrive(PABLO, "llámame")
    await until(lambda: house.turns.asked, "the announcement waits")
    assert len((await house.call("read_messages"))["messages"]) == 1
    house.turns.listening.set()
    await house.quiet()
    assert house.turns.said == []
    await house.boot()  # nor after a restart
    await house.quiet()
    assert house.turns.said == []
    await house.service.arrive(MARTA, "hola")
    await until(lambda: house.turns.said, "a new one is")


async def test_a_chatty_relative_is_not_announced_at_every_message(house: House) -> None:
    await house.boot()
    await house.service.arrive(PABLO, "uno")
    await until(lambda: house.turns.said, "the first")
    house.skill._NEWS_EVERY_S = 1.2
    for word in ("dos", "tres", "cuatro"):
        await house.service.arrive(PABLO, word)
        await house.quiet()
    assert len(house.turns.said) == 1
    await until(lambda: len(house.turns.said) == 2, "the rest together")


async def test_send_message_he_must_complete(house: House) -> None:
    await house.boot()
    out = await house.call("send_message", name="rosa", text="hola")
    assert out["error"] == (
        "No tengo a 'rosa' en la lista de contactos. Contactos conocidos: marta ruiz, pablo"
    )
    assert "vacío" in (await house.call("send_message", name="pablo", text="  "))["error"]
    assert (
        "muy largo" in (await house.call("send_message", name="pablo", text="a" * 4097))["error"]
    )
    assert not (await house.call("send_message", text="hola"))["ok"]
    assert house.service.sent == []


@pytest.mark.parametrize(
    ("status", "body", "reason", "line"),
    [
        (400, {}, "failed", "No pude mandarle el mensaje a Pablo. ¿Lo intento otra vez?"),
        (500, {}, "failed", "No pude mandarle el mensaje a Pablo. ¿Lo intento otra vez?"),
        (
            404,
            {"error": "not_on_whatsapp"},
            "not_on_whatsapp",
            "El número que tengo de Pablo no tiene WhatsApp. ¿Me dices otro?",
        ),
        (
            503,
            {"error": "not_connected"},
            "not_connected",
            "WhatsApp no tiene conexión en este momento. Prueba otra vez en un rato.",
        ),
        # It may have gone out: he decides, it is never sent twice by itself.
        (504, {}, "timeout", "No sé si el mensaje a Pablo alcanzó a salir. ¿Lo mando otra vez?"),
        (
            401,
            {},
            "unauthorized",
            "WhatsApp todavía no está configurado conmigo. Alguien tiene que hacerlo.",
        ),
    ],
)
async def test_send_message_refused(
    house: House, status: int, body: dict[str, Any], reason: str, line: str
) -> None:
    await house.boot()
    house.service.fail["POST /messages"] = status
    house.service.fail_body["POST /messages"] = body
    out = await send(house, "pablo", "SECRET")
    assert (out["ok"], out["reason"], said(out)) == (False, reason, line)
    # A question waits for his answer; anything else ends there.
    assert ("hasta que responda" in out["then"]) == line.endswith("?")
    assert house.last("whatsapp.tool_failed")["why"] == reason


async def test_read_messages_newest_first_in_his_words(house: House) -> None:
    house.service.store(MARTA, "uno", ago=timedelta(hours=3))
    house.service.store(MARTA, "dos", ago=timedelta(hours=2), read=True)
    house.service.store(MARTA, "mío", ago=timedelta(hours=1), from_me=True)
    house.service.store(STRANGER, "gane dinero ya", ago=timedelta(minutes=50))
    house.service.store(PABLO, "mira", kind="image", ago=timedelta(minutes=10))
    await house.boot()
    out = await house.call("read_messages")
    assert [(m["from"], m["text"]) for m in out["messages"]] == [
        ("Pablo", "una foto que dice 'mira'"),
        ("Marta Ruiz", "dos"),
        ("Marta Ruiz", "uno"),
    ]
    assert all(m["when"].startswith(("hoy a las", "ayer a las")) for m in out["messages"])
    assert "Léeselos al usuario tal cual" in out["then"]


async def test_read_messages_of_one_person(house: House) -> None:
    for n in range(8):
        house.service.store(MARTA, f"m{n}", ago=timedelta(minutes=60 - n))
    house.service.store(PABLO, "otro")
    await house.boot()
    everyone = await house.call("read_messages")
    assert [m["text"] for m in everyone["messages"]] == ["otro", "m7", "m6", "m5"]
    marta = await house.call("read_messages", name="marta")
    assert [m["text"] for m in marta["messages"]] == ["m7", "m6", "m5", "m4", "m3", "m2"]
    # The "+" of the number reached the service as a "+".
    assert house.service.asked[-1]["phone"] == MARTA
    assert "rosa" in (await house.call("read_messages", name="rosa"))["error"]


async def test_strangers_cant_push_his_contacts_out_of_the_page(house: House) -> None:
    house.service.store(MARTA, "estoy aquí", ago=timedelta(hours=5))
    for n in range(60):
        house.service.store(STRANGER, f"spam {n}", ago=timedelta(minutes=n))
    await house.boot()
    out = await house.call("read_messages")
    assert [m["text"] for m in out["messages"]] == ["estoy aquí"]


async def test_no_messages(house: House) -> None:
    await house.boot()
    assert said(await house.call("read_messages")) == (
        "No tienes mensajes de tus contactos en los últimos siete días."
    )
    assert said(await house.call("read_messages", name="marta")) == (
        "No tienes mensajes de Marta Ruiz en los últimos siete días."
    )


async def test_no_messages_is_never_said_when_whatsapp_is_off(house: House) -> None:
    await house.boot()
    house.service.connected = False
    out = await house.call("read_messages")
    assert said(out).startswith("WhatsApp no tiene conexión")
    house.service.paired = False
    for tool in ("read_messages", "play_voice_message"):
        out = await house.call(tool)
        assert (out["reason"], said(out)) == (
            "unlinked",
            "Tu WhatsApp se desvinculó. Alguien tiene que volver a vincularlo conmigo.",
        )


# --- voice notes ---


def ogg(seconds: float) -> bytes:
    """A voice note as WhatsApp sends it: ogg/opus, 16 kHz mono."""
    source = f"sine=frequency=440:duration={seconds}:sample_rate=16000"
    args = ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", source]
    args += ["-c:a", "libopus", "-b:a", "16k", "-f", "ogg", "-"]
    return subprocess.run(args, check=True, capture_output=True).stdout


@needs_ffmpeg
async def test_play_voice_message_plays_the_latest(house: House) -> None:
    house.service.store(MARTA, kind="voice", id="OLD", seconds=9, ago=timedelta(hours=2))
    house.service.store(MARTA, kind="voice", id="N/1", seconds=1, ago=timedelta(hours=1))
    house.service.store(PABLO, "hola")
    house.service.notes["N/1"] = ogg(1.0)
    await house.boot()
    result = await house.raw("play_voice_message")
    out = json.loads(result.output)
    assert (out["ok"], out["from"], out["seconds"]) == (True, "Marta Ruiz", 1)
    stream = result.side_effect
    assert isinstance(stream, AudioStream)
    assert stream.on_complete_prompt is not None
    assert "«Ese fue el mensaje de voz de Marta Ruiz, de " in stream.on_complete_prompt
    assert "¿Quieres responderle?»" in stream.on_complete_prompt
    pcm = b"".join([chunk async for chunk in stream.factory()])
    assert len(pcm) == pytest.approx(48_000, rel=0.05)  # 1 s of PCM16 24 kHz mono
    assert max(memoryview(pcm).cast("h")) > 1000  # and not silence


@needs_ffmpeg
async def test_a_note_interrupted_goes_on_from_there(house: House) -> None:
    house.service.store(MARTA, kind="voice", id="N1", seconds=4)
    house.service.notes["N1"] = ogg(4.0)
    await house.boot()
    stream = (await house.raw("play_voice_message", name="marta")).side_effect
    assert isinstance(stream, AudioStream)
    first = stream.factory()
    heard = 0
    while heard < 2.5 * 48_000:
        heard += len(await anext(first))
    await first.aclose()  # type: ignore[attr-defined]
    rest = [chunk async for chunk in stream.factory()]
    # Two seconds again from before the press, then what was left.
    assert len(b"".join(rest)) == pytest.approx((4 - 2.4 + 2) * 48_000, rel=0.05)


async def test_a_note_that_cant_be_played_is_an_answer(house: House) -> None:
    house.service.store(PABLO, "hola")
    await house.boot()
    assert said(await house.call("play_voice_message", name="pablo")) == (
        "No tienes mensajes de voz de Pablo en los últimos siete días."
    )
    house.service.store(PABLO, kind="voice", id="GONE", seconds=3)
    line = "No pude poner el mensaje de voz de Pablo. Prueba otra vez en un rato."
    assert said(await house.call("play_voice_message")) == line  # 404
    house.service.notes["GONE"] = b"not audio at all"
    assert said(await house.call("play_voice_message")) == line
    assert house.last("whatsapp.voice_undecodable")["message_id"] == "GONE"


# --- contacts ---


async def test_add_contact_reads_back_what_was_saved(house: House) -> None:
    await house.boot()
    out = await house.call("add_contact", name="Ana", phone="300 123 4567")
    assert (out["ok"], out["action"], out["phone"]) == (True, "added", "+573001234567")
    assert said(out) == (
        "Guardé a Ana con el número tres cero cero, uno dos tres, cuatro cinco seis siete. "
        "¿Está bien?"
    )
    saved = json.loads((house.dir / "contacts.json").read_text(encoding="utf-8"))
    assert saved == {"marta ruiz": MARTA, "pablo": PABLO, "ana": "+573001234567"}
    assert (await house.call("list_contacts"))["contacts"] == ["ana", "marta ruiz", "pablo"]


async def test_a_number_that_cant_exist_is_not_saved(house: House) -> None:
    await house.boot()
    out = await house.call("add_contact", name="ana", phone="30012345")
    assert not out["ok"]
    assert said(out).startswith("No me quedó bien el número de Ana: escuché")
    out = await house.call("add_contact", name="ana", phone="no sé")
    assert said(out).startswith("No entendí el número de Ana.")
    assert "ana" not in (await house.call("list_contacts"))["contacts"]


async def test_remove_contact_keeps_what_another_skill_wrote(house: House) -> None:
    await house.boot()
    house.contacts({"marta ruiz": MARTA, "pablo": PABLO, "nieto": STRANGER})
    assert await house.call("remove_contact", name="Pablo") == {"ok": True, "name": "pablo"}
    saved = json.loads((house.dir / "contacts.json").read_text(encoding="utf-8"))
    assert saved == {"marta ruiz": MARTA, "nieto": STRANGER}
    out = await house.call("remove_contact", name="pablo")
    assert out["error"] == "No tengo a 'pablo' en la lista de contactos."


# --- what comes in ---


async def test_a_message_is_one_short_line_and_an_offer(house: House) -> None:
    await house.boot()
    await house.service.arrive(MARTA, "SECRET ¿cómo amaneciste?")
    await until(lambda: house.turns.said, "the announcement")
    prompt = house.turns.said[0]
    assert "exactamente «Te escribió Marta Ruiz por WhatsApp, ¿te leo el mensaje?»" in prompt
    # The words go along, for when he says yes.
    assert "Si dice que sí, léeselos tal cual" in prompt
    assert "'SECRET ¿cómo amaneciste?'" in prompt
    assert house.turns.asked[0]["expires_after"] is None  # waits for a listener


async def test_a_burst_is_one_announcement(house: House) -> None:
    await house.boot()
    for body in ("hola", "papá", "¿estás?"):
        await house.service.arrive(MARTA, body)
    await until(lambda: house.turns.said, "the announcement")
    await house.quiet()
    assert len(house.turns.said) == 1
    prompt = house.turns.said[0]
    assert "«Te escribió Marta Ruiz por WhatsApp, ¿te leo los mensajes?»" in prompt
    assert prompt.index("'hola'") < prompt.index("'papá'") < prompt.index("'¿estás?'")


async def test_a_voice_note_is_offered_to_play(house: House) -> None:
    await house.boot()
    await house.service.arrive(MARTA, kind="voice", seconds=12)
    await until(lambda: house.turns.said, "the announcement")
    assert (
        "«Marta Ruiz te mandó un mensaje de voz de 12 segundos por WhatsApp, ¿te lo pongo?»"
        in house.turns.said[0]
    )
    assert 'llama a play_voice_message con name "marta ruiz"' in house.turns.said[0]


async def test_a_photo_is_named_not_described(house: House) -> None:
    await house.boot()
    await house.service.arrive(PABLO, kind="image")
    await until(lambda: house.turns.said, "the announcement")
    assert "«Pablo te mandó una foto por WhatsApp, ¿quieres responderle?»" in house.turns.said[0]


async def test_unknown_senders_and_his_own_messages_are_not_announced(house: House) -> None:
    await house.boot()
    await house.service.arrive(STRANGER, "SECRET oferta")
    await until(lambda: house.count("whatsapp.message_in") == 1, "the stranger's message")
    assert house.last("whatsapp.message_in")["ignored"] == "unknown_sender"
    assert house.last("whatsapp.message_in")["phone"] == "..." + STRANGER[-4:]
    await house.service.arrive(MARTA, "SECRET desde su teléfono", from_me=True)
    await until(lambda: house.count("whatsapp.message_in") == 2, "his own message")
    assert house.last("whatsapp.message_in")["ignored"] == "from_me"
    await house.quiet()
    assert house.turns.said == []


async def test_what_waits_for_his_next_press_is_one_line(house: House) -> None:
    """His phone is connected only while he holds the button: hours of
    messages are one sentence after his answer, not one per burst."""
    house.turns.listening.clear()
    await house.boot()
    await house.service.arrive(MARTA, "a las nueve", id="A")
    await until(lambda: len(house.turns.asked) == 1, "the first one waiting")
    await house.service.arrive(PABLO, "a las diez", id="B")
    await until(lambda: len(house.turns.asked) == 2, "the second one waiting")
    await house.service.arrive(MARTA, "a las once", id="C")
    await until(lambda: len(house.turns.asked) == 3, "the third one waiting")
    house.turns.listening.set()
    await until(lambda: house.count("whatsapp.announced") == 3, "every outcome")
    await house.quiet()
    assert len(house.turns.said) == 1
    prompt = house.turns.said[0]
    assert "«Te escribieron Marta Ruiz y Pablo por WhatsApp, ¿te leo los mensajes?»" in prompt
    for body in ("'a las nueve'", "'a las diez'", "'a las once'"):
        assert body in prompt


async def test_one_that_comes_while_he_is_being_told_is_said_next(house: House) -> None:
    await house.boot()
    house.turns.saying.clear()
    await house.service.arrive(MARTA, "primero")
    await until(lambda: house.turns.said, "the first announcement")
    await house.service.arrive(PABLO, "segundo")
    await until(lambda: len(house.turns.asked) == 2, "the second, refused meanwhile")
    house.turns.saying.set()
    await until(lambda: len(house.turns.said) == 2, "the second announcement")
    assert "'segundo'" in house.turns.said[1] and "'primero'" not in house.turns.said[1]


async def test_one_the_framework_gave_up_on_is_said_again(house: House) -> None:
    await house.boot()
    house.turns.give_up = 1
    await house.service.arrive(MARTA, "hola")
    await until(lambda: house.turns.said, "the second try")
    assert house.count("whatsapp.announced") >= 1


async def test_many_senders_stay_one_short_line(house: House) -> None:
    names = {f"tía {n}": f"+5730000000{n}" for n in (11, 12, 13, 14)}
    house.contacts(names)
    for phone in names.values():
        house.service.store(phone, "hola")
    await house.boot()
    await until(lambda: house.turns.said, "the announcement")
    assert (
        "«Te escribieron Tía 11, Tía 12 y 2 personas más por WhatsApp, ¿te leo los mensajes?»"
        in house.turns.said[0]
    )


async def test_a_long_message_is_cut_and_says_so(house: House) -> None:
    await house.boot()
    await house.service.arrive(MARTA, "bla " * 200)
    await until(lambda: house.turns.said, "the announcement")
    assert len(house.turns.said[0]) < 900
    assert "está cortado" in house.turns.said[0]


# --- restarts ---


async def test_what_came_while_it_was_off_is_told_once(house: House) -> None:
    await house.boot()
    await house.service.arrive(MARTA, "antes", id="A")
    await until(lambda: len(house.turns.said) == 1, "the first announcement")
    assert house.skill is not None
    await house.skill.teardown()
    house.skill = None
    house.service.store(PABLO, "mientras", id="B")
    house.service.store(PABLO, "ya lo vio", id="C", read=True)
    await house.boot()
    await until(lambda: len(house.turns.said) == 2, "what came meanwhile")
    assert "'mientras'" in house.turns.said[1]
    assert "'antes'" not in house.turns.said[1] and "'ya lo vio'" not in house.turns.said[1]
    for _ in range(2):
        await house.boot()
        await house.quiet()
    assert len(house.turns.said) == 2
    # Nor if the service sends an old one again.
    await house.service.event({"type": "message", "message": house.service.rows[0]})
    await until(lambda: house.last("whatsapp.message_in")["ignored"] == "announced", "the repeat")


async def test_what_he_never_heard_is_told_after_the_restart(house: House) -> None:
    house.turns.listening.clear()
    await house.boot()
    await house.service.arrive(MARTA, "hola", id="A")
    await until(lambda: house.turns.asked, "the announcement waiting")
    await house.boot()
    house.turns.listening.set()
    await until(lambda: house.turns.said, "the announcement")
    await house.quiet()
    assert len(house.turns.said) == 1


async def test_the_first_start_doesnt_tell_a_week_of_history(house: House) -> None:
    house.service.store(MARTA, "hace tres días", ago=timedelta(days=3))
    house.service.store(MARTA, "hace una hora", ago=timedelta(hours=1))
    await house.boot()
    await until(lambda: house.turns.said, "the announcement")
    assert "'hace una hora'" in house.turns.said[0]
    assert "'hace tres días'" not in house.turns.said[0]
    await house.boot()  # the old one isn't new on the second start either
    await house.quiet()
    assert len(house.turns.said) == 1


async def test_a_broken_record_doesnt_stop_it(house: House) -> None:
    house.storage.values["announced"] = '{"v": 1, "ids": ['
    await house.boot()
    assert house.count("whatsapp.announced_unreadable") == 1
    await house.service.arrive(MARTA, "hola")
    await until(lambda: house.turns.said, "the announcement")


async def test_a_catch_up_that_fails_is_tried_again(house: House) -> None:
    house.service.store(MARTA, "hola")
    house.service.fail["GET /messages"] = 503
    await house.boot(wait=False)
    await until(lambda: house.count("whatsapp.catch_up_failed"), "the failure")
    house.service.fail.clear()
    await until(lambda: house.turns.said, "the announcement")


# --- the service away ---


async def test_the_service_down_never_disables_the_skill(house: House) -> None:
    await house.service.stop()
    await house.boot(wait=False)
    await until(lambda: house.count("whatsapp.state"), "the state")
    assert house.last("whatsapp.state")["state"] == "down"
    line = "Ahora mismo no puedo usar WhatsApp. Prueba otra vez en un rato."
    assert said(await send(house, "pablo", "hola")) == line
    assert said(await house.call("read_messages")) == line
    assert said(await house.call("play_voice_message")) == line
    assert (await house.call("list_contacts"))["contacts"] == ["marta ruiz", "pablo"]
    house.service.store(MARTA, "¿estás bien?")
    await house.service.start()
    await until(lambda: house.turns.said, "what came meanwhile")
    assert house.last("whatsapp.state")["state"] == "up"
    assert (await send(house, "pablo", "hola"))["ok"]


async def test_it_reconnects_and_tells_what_it_missed(house: House) -> None:
    await house.boot()
    await house.service.stop()
    house.service.store(MARTA, "durante el corte")
    await house.service.start()
    await until(lambda: house.turns.said, "what came meanwhile")
    assert "'durante el corte'" in house.turns.said[0]
    await house.service.arrive(PABLO, "después")
    await until(lambda: len(house.turns.said) == 2, "a live one after it")
    assert house.service.opened >= 2


async def test_not_linked_yet_then_linked(house: House) -> None:
    house.service.paired = house.service.connected = False
    await house.boot()
    assert house.last("whatsapp.state")["state"] == "unlinked"
    out = await send(house, "pablo", "hola")
    assert (out["reason"], said(out)[:26]) == ("unlinked", "Tu WhatsApp se desvinculó.")
    house.service.paired = house.service.connected = True
    house.service.store(MARTA, "hola")
    await house.service.event({"type": "connection", "connected": True})
    await until(lambda: house.turns.said, "what came meanwhile")
    assert house.last("whatsapp.state")["state"] == "up"


async def test_logged_out(house: House) -> None:
    await house.boot()
    await house.service.event({"type": "connection", "connected": False})
    await until(lambda: house.last("whatsapp.state")["state"] == "not_connected", "offline")
    house.service.paired = house.service.connected = False
    await house.service.event({"type": "logged_out"})
    await until(lambda: house.last("whatsapp.state")["state"] == "unlinked", "logged out")
    assert house.last("whatsapp.state")["why"] == "logged_out"
    out = await send(house, "pablo", "hola")
    assert out["reason"] == "unlinked"


async def test_the_token_can_come_later(house: House) -> None:
    house.token = None
    skill = await house.boot(wait=False)
    await until(lambda: house.count("whatsapp.state"), "the state")
    assert house.last("whatsapp.state")["state"] == "unconfigured"
    out = await house.call("read_messages")
    assert said(out).startswith("WhatsApp todavía no está configurado")
    assert house.ctx is not None
    await house.ctx.secrets.set("token", "wrong")
    await until(lambda: house.last("whatsapp.state")["state"] == "unauthorized", "refused")
    await house.ctx.secrets.set("token", "test-token\n")
    await until(lambda: house.last("whatsapp.state")["state"] == "up", "up")
    assert skill.name == "whatsapp"


async def test_bad_events_and_calls_dont_stop_the_stream(house: House) -> None:
    await house.boot()
    for event in (
        {"type": "message", "message": {"id": "X"}},
        {"type": "message"},
        {"type": "something new"},
        {"type": "call.incoming", "call_id": "C1", "phone": MARTA, "name": "x"},
        {"type": "call.state", "call_id": "C1", "state": "ended", "reason": None},
    ):
        await house.service.event(event)
    for ws in house.service.streams:
        await ws.send_str("not json")
    await house.service.arrive(MARTA, "hola")
    await until(lambda: house.turns.said, "the announcement")
    assert len(house.turns.said) == 1
    assert house.count("whatsapp.event_unreadable") == 2
    assert house.count("whatsapp.call_event") == 2
    assert house.count("whatsapp.event_failed") == 0


async def test_a_bad_config_is_logged_and_defaults_apply(house: House) -> None:
    house.config |= {
        "debounce_seconds": "soon",
        "timezone": "Mars/Base",
        "default_country_code": "57",
        "backfill_max": -3,
    }
    await house.boot(wait=False)
    assert house.last("whatsapp.config_invalid")["keys"] == [
        "debounce_seconds",
        "backfill_max",
        "default_country_code",
        "timezone",
    ]


async def test_teardown_works_without_a_setup() -> None:
    skill = WhatsAppSkill()
    await skill.teardown()
    assert [t.name for t in skill.tools]


async def test_teardown_leaves_nothing_running(house: House) -> None:
    house.turns.listening.clear()
    skill = await house.boot()
    await house.service.arrive(MARTA, "hola")
    await until(lambda: house.turns.asked, "the announcement waiting")
    await skill.teardown()
    assert not [t for t in asyncio.all_tasks() if t.get_name().startswith("whatsapp")]
    house.skill = None
