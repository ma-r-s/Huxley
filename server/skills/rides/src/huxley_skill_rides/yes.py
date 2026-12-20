"""Is this a plain yes? (docs/rides.md, "Nothing is booked without a plain yes")

Copied from WhatsApp's send check (`huxley_skill_whatsapp.skill._verdict`),
not shared: the words differ, the SDK holds no language data, and sharing it
would change grandpa's WhatsApp sending for this feature. A third user is
when it moves into the SDK.

A booking costs money and can't be taken back, so it needs a yes and nothing
else: a list of refusals always has gaps ("yes, cancel it"), a list of what a
yes is made of only asks again.
"""

from __future__ import annotations

import unicodedata

_YES = frozenset(
    """si sip claro dale listo bueno ok okey okay vale hagale hagalo hazlo correcto perfecto
    exacto aja uju eso asi bien acuerdo una seguro obvio pidelo pidela pide pidalo pidala
    pidamelo pidemelo reservalo reserva yes yeah yep yup sure book go order do""".split()  # noqa: SIM905
)
_WITH_A_YES = frozenset(
    """a al de mi el la lo le se ya pues que por favor porfa gracias huxley un una ese este esa
    viaje carro uber it please the ride one that ahead thanks for me""".split()  # noqa: SIM905
)
# These say nothing alone: "eso", "go", "do" need another yes word.
_WEAK = frozenset({"eso", "asi", "bien", "acuerdo", "una", "go", "do", "order", "book", "reserva"})
_YES_PHRASES = (
    "de una",
    "de acuerdo",
    "esta bien",
    "eso es",
    "asi es",
    "go ahead",
    "do it",
    "book it",
    "order it",
)
_NO = frozenset(
    {"no", "nunca", "tampoco", "cancela", "cancelalo", "espera", "not", "nope", "never", "wait"}
)


def fold(text: str) -> str:
    """Lower case, no accents, letters, digits and spaces only."""
    plain = unicodedata.normalize("NFKD", text.lower())
    return "".join(
        c for c in plain if not unicodedata.combining(c) and (c.isalnum() or c.isspace())
    )


def verdict(answer: str, also_yes: frozenset[str] = frozenset()) -> str | None:
    """None for a plain yes; otherwise why it isn't one: `said_no` or `unclear`.

    `also_yes`: words that are a yes to this question only ("cancélalo" to
    "cancel your ride?", where it would be a no to "book it?")."""
    yes, no = _YES | also_yes, _NO - also_yes
    said = " ".join(fold(answer.replace("n't", " not").replace("'", " ")).split())
    # "Cómo no" is a yes, and "pídalo no más" too.
    said = (
        f" {said} ".replace(" como no ", " si ").replace(" no mas ", " ").replace(" nomas ", " ")
    )
    words = said.split()
    if no & set(words):
        return "said_no"
    rest = set(words) - yes - _WITH_A_YES
    strong = (yes - _WEAK) & set(words) or any(f" {p} " in said for p in _YES_PHRASES)
    return None if strong and not rest and "?" not in answer else "unclear"
