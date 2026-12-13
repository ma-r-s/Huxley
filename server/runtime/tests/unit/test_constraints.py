"""Contract tests for the named constraint snippets.

What the model does with these words can't be asserted here (that needs
a live voice session). What can be: the rules that fixed real failures
stay in the text, so a later edit can't silently drop them.
"""

from __future__ import annotations

import pytest

from huxley.constraints import CONSTRAINTS, UnknownConstraintError, compose

ES = CONSTRAINTS["es"]
EN = CONSTRAINTS["en"]


class TestEchoShortInput:
    @pytest.mark.parametrize(
        "command",
        ["pon la radio", "pon música", "pausa", "sigue", "ponlo", "siguiente", "más alto"],
    )
    def test_clear_short_commands_are_exempt(self, command: str) -> None:
        # "Pon radio" was echoed back as "Buscaste rock?" (2026-10-12).
        assert f"'{command}'" in ES["echo_short_input"]

    def test_asking_for_something_by_name_is_a_clear_command(self) -> None:
        # "Pon Adele" is two words; echoing it would bring back the round
        # trip that confirm_if_unclear's best-guess rule removes.
        snippet = ES["echo_short_input"]
        assert "'pon <nombre>'" in snippet
        assert "mejor interpretación" in snippet

    def test_answers_to_a_question_are_exempt(self) -> None:
        snippet = ES["echo_short_input"]
        assert "'sí'" in snippet
        assert "'el segundo'" in snippet

    def test_silence_is_not_echoed_as_invented_words(self) -> None:
        # Presses with no speech got "Dijiste 'hola'?" seven times.
        snippet = ES["echo_short_input"]
        assert "no inventes lo que dijo" in snippet


class TestConfirmIfUnclear:
    def test_reversible_actions_act_on_the_best_guess(self) -> None:
        snippet = ES["confirm_if_unclear"]
        assert "se deshace fácil" in snippet
        assert "mejor interpretación" in snippet

    def test_irreversible_actions_still_ask_first(self) -> None:
        snippet = ES["confirm_if_unclear"]
        assert "llega a otras personas" in snippet
        assert "NO llames ninguna herramienta" in snippet

    def test_a_correction_does_not_repeat_the_same_guess(self) -> None:
        assert "no repitas la misma suposición" in ES["confirm_if_unclear"]


class TestCompose:
    def test_order_is_preserved(self) -> None:
        text = compose(["confirm_if_unclear", "echo_short_input"], "es")
        assert text.index(ES["confirm_if_unclear"]) < text.index(ES["echo_short_input"])

    def test_unknown_name_raises(self) -> None:
        with pytest.raises(UnknownConstraintError, match="nope"):
            compose(["nope"], "en")


class TestLanguage:
    def test_both_languages_have_every_rule(self) -> None:
        assert list(ES) == list(EN)

    @pytest.mark.parametrize("name", list(ES))
    def test_a_rule_has_as_many_parts_in_both(self, name: str) -> None:
        """A bullet added to one language and not the other shows here."""
        assert ES[name].count("\n- ") == EN[name].count("\n- ")

    @pytest.mark.parametrize("language", ["es", "es-CO", "es_CO", "ES"])
    def test_spanish_sessions_get_the_spanish_rules(self, language: str) -> None:
        assert compose(["never_say_no"], language) == ES["never_say_no"]

    @pytest.mark.parametrize("language", ["en", "en-US", "fr", "de"])
    def test_every_other_language_gets_english(self, language: str) -> None:
        assert compose(["never_say_no"], language) == EN["never_say_no"]

    def test_no_rule_names_a_person(self) -> None:
        # `never_say_no` offered to tell Mario, to every persona (T1.69).
        assert "Mario" not in "".join((*ES.values(), *EN.values()))
