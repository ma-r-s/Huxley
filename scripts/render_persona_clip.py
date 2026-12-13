#!/usr/bin/env python3
"""Render a persona's spoken clips: sentences the server plays on its own
when the voice model can't answer (`unavailable_sound` in persona.yaml),
so they must exist before they're needed, recorded once in the persona's
voice. Same recipe as the walkie's own prompts
(clients/firmware/tools/render_prompts.py): OpenAI's speech model with the
persona's `voice`, silence trimmed, then transcribed back: the clip must
say the text, word for word, or nothing is written. Leveled like the
voice it stands in for (T1.47): -20 LUFS integrated, true peak at most
-1.5 dBFS, sample peak under the wire limiter's ceiling (it is spoken, so
it is program audio, not a cue). Nothing is played on this Mac.

Output: server/personas/<persona>/sounds/<name>.wav, PCM16 mono 24 kHz
(the wire format, played as is).

Usage (needs HUXLEY_OPENAI_API_KEY, read from server/runtime/.env):
    uv run --package huxley python scripts/render_persona_clip.py abuelos unavailable
To change what a persona says, edit CLIPS and render again; commit the WAV.
To re-level the committed clip without rendering it again (no API key):
    uv run --package huxley python scripts/render_persona_clip.py abuelos unavailable --level
"""

from __future__ import annotations

import io
import os
import pathlib
import re
import sys
import unicodedata
import wave

import yaml
from openai import OpenAI

from huxley.loudness import (
    PROGRAM_TARGET_LUFS,
    TRUE_PEAK_CEILING_DBFS,
    WIRE_CEILING_DBFS,
    integrated_lufs,
    sample_peak_dbfs,
    scale_pcm,
    true_peak_dbfs,
)

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENV = ROOT / "server/runtime/.env"
SAMPLE_RATE = 24_000
MODEL = "gpt-4o-mini-tts"
EDGE_MS = 80  # silence kept before and after the words
SILENT = 300  # |sample| under this counts as silence when trimming

# persona -> clip name -> (text, speaking instructions)
CLIPS: dict[str, dict[str, tuple[str, str]]] = {
    "abuelos": {
        "unavailable": (
            "Ahora no puedo contestar. Ya avisé para que lo arreglen.",
            "Habla en español, despacio, claro y con calidez.",
        ),
        # phone_*: what his phone says on its own, with no server and no
        # signal (T1.67). clients/hotspot-keeper/build.sh packs them into the
        # app. Each says who is talking: it speaks with nobody asking.
        "phone_battery_evening": (
            "Soy tu teléfono. Ponme a cargar esta noche, para que mañana tenga batería.",
            "Habla en español, despacio, claro y con calidez.",
        ),
        "phone_battery_low": (
            "Soy tu teléfono. Me queda poca batería. Ponme a cargar, por favor.",
            "Habla en español, despacio, claro y con calidez.",
        ),
        "phone_battery_very_low": (
            "Soy tu teléfono. Ya casi no tengo batería y me voy a apagar. Ponme a cargar ahora.",
            "Habla en español, despacio, claro y con calma, sin alarma.",
        ),
        "phone_battery_charging": (
            "Listo. Ya me estoy cargando. Gracias.",
            "Habla en español, despacio, claro y con calidez.",
        ),
        "phone_ready": (
            "Soy tu teléfono. Ya estoy listo.",
            "Habla en español, despacio, claro y con calidez.",
        ),
        # When a press fails: words, not a sound he has to interpret.
        "phone_handover": (
            "Ahora no puedo contestar. Te paso con Google. Cuando suene, dímelo otra vez.",
            "Habla en español, despacio, claro y con calidez.",
        ),
        "phone_no_signal": (
            "No tengo señal. Espera un rato y prueba otra vez.",
            "Habla en español, despacio, claro y con calidez.",
        ),
        "phone_try_later": (
            "Ahora no puedo contestar. Prueba más tarde.",
            "Habla en español, despacio, claro y con calidez.",
        ),
        "phone_lost": (
            "Perdón, se me cortó. Aprieta el botón y dímelo otra vez.",
            "Habla en español, despacio, claro y con calidez.",
        ),
        "phone_call_failed": (
            "No pude hacer la llamada. Prueba otra vez.",
            "Habla en español, despacio, claro y con calidez.",
        ),
    },
}


def api_key() -> str:
    key = os.environ.get("HUXLEY_OPENAI_API_KEY")
    if key:
        return key
    for line in ENV.read_text().splitlines():
        if line.startswith("HUXLEY_OPENAI_API_KEY="):
            return line.split("=", 1)[1].strip().strip("'\"")
    sys.exit(f"no HUXLEY_OPENAI_API_KEY in the environment or {ENV}")


def trim(pcm: bytes) -> bytes:
    samples = memoryview(pcm).cast("h")
    loud = [i for i, s in enumerate(samples) if abs(s) >= SILENT]
    if not loud:
        sys.exit("the rendered audio is silent")
    edge = SAMPLE_RATE * EDGE_MS // 1000
    start = max(0, loud[0] - edge)
    end = min(len(samples), loud[-1] + edge)
    return pcm[start * 2 : end * 2]


def to_wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)
    return buf.getvalue()


def level(pcm: bytes) -> bytes:
    """Scale to -20 LUFS integrated; less if a peak would go over a
    ceiling (then say so). Never limited: the clip is played as is."""
    gain = PROGRAM_TARGET_LUFS - integrated_lufs(pcm)
    headroom = min(
        TRUE_PEAK_CEILING_DBFS - true_peak_dbfs(pcm), WIRE_CEILING_DBFS - sample_peak_dbfs(pcm)
    )
    if gain > headroom:
        print(f"peaks allow {headroom:+.1f} dB of the {gain:+.1f} dB the loudness target needs")
        gain = headroom - 0.05
    return scale_pcm(pcm, gain)


def report(path: pathlib.Path, pcm: bytes) -> str:
    return (
        f"{path.relative_to(ROOT)}: {len(pcm) // 48} ms, {integrated_lufs(pcm):.1f} LUFS,"
        f" true peak {true_peak_dbfs(pcm):+.1f} dBFS"
    )


def relevel(persona: str, name: str) -> None:
    out = ROOT / f"server/personas/{persona}/sounds/{name}.wav"
    with wave.open(str(out)) as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, SAMPLE_RATE):
            sys.exit(f"{out}: not PCM16 mono {SAMPLE_RATE} Hz")
        pcm = w.readframes(w.getnframes())
    print("before:", report(out, pcm))
    pcm = level(pcm)
    out.write_bytes(to_wav(pcm))
    print("after: ", report(out, pcm))


def words(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return re.findall(r"[a-z]+", plain)


def main() -> None:
    args = sys.argv[1:]
    relevel_only = "--level" in args
    args = [a for a in args if a != "--level"]
    if len(args) != 2:
        sys.exit(__doc__)
    persona, name = args
    if relevel_only:
        relevel(persona, name)
        return
    if name not in CLIPS.get(persona, {}):
        sys.exit(f"no clip {name!r} for {persona!r}; known: {CLIPS}")
    text, instructions = CLIPS[persona][name]
    spec = yaml.safe_load((ROOT / f"server/personas/{persona}/persona.yaml").read_text())
    voice, language = spec["voice"], spec.get("language_code", "en")
    client = OpenAI(api_key=api_key())
    pcm = client.audio.speech.create(
        model=MODEL,
        voice=voice,
        input=text,
        instructions=instructions,
        response_format="pcm",  # 24 kHz PCM16 mono
    ).content
    pcm = level(trim(pcm))
    wav = to_wav(pcm)
    probe = io.BytesIO(wav)
    probe.name = f"{name}.wav"
    heard = client.audio.transcriptions.create(
        model="gpt-4o-transcribe", file=probe, language=language
    ).text
    if words(heard) != words(text):
        sys.exit(f"{persona}/{name}: rendered {text!r} but it says {heard!r}")
    out = ROOT / f"server/personas/{persona}/sounds/{name}.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(wav)
    print(f"{report(out, pcm)}, heard {heard!r}")


if __name__ == "__main__":
    main()
