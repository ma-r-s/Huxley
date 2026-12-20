"""The searching tone: one soft note, played every few seconds while Uber
looks for a driver (Mario's ask: "some tones just to know it's thinking")."""

from __future__ import annotations

import array
import math

SAMPLE_RATE = 24_000  # PCM16 mono, what every client plays


def note(freq: float = 740.0, ms: int = 140, level: float = 0.08) -> bytes:
    """A short, quiet bell-ish note: a fundamental and a soft octave, with a
    raised-cosine attack and an exponential fade (no clicks)."""
    n = SAMPLE_RATE * ms // 1000
    attack = SAMPLE_RATE * 8 // 1000
    out = array.array("h")
    for i in range(n):
        t = i / SAMPLE_RATE
        env = 0.5 - 0.5 * math.cos(math.pi * i / attack) if i < attack else 1.0
        env *= math.exp(-5.0 * i / n)
        wave = math.sin(2 * math.pi * freq * t) + 0.3 * math.sin(4 * math.pi * freq * t)
        out.append(round(32767 * level * env * wave / 1.3))
    return out.tobytes()


NOTE = note()
