"""Eight words, rarely, and never over a hand."""

from __future__ import annotations

import pytest

from helio.voice_policy import LINES, MOST_WHISPER_WORDS, MOST_WORDS, Line, VoicePolicy, fit, status_line, tidy_question, words

HELLO = Line("Hello there.", "Hello.")


@pytest.mark.parametrize("name", LINES)
def test_every_line_is_eight_words_or_fewer(name):
    line = LINES[name]
    assert 1 <= words(line.text) <= MOST_WORDS == 8
    assert line.whisper is None or words(line.whisper) <= MOST_WHISPER_WORDS


def test_the_air_cue_offers_a_window_in_eight_words():
    assert LINES["air"].text == "Air's getting heavy. Crack the window a little?"


@pytest.mark.parametrize("text, whisper", [("", None), ("one two three four five six seven eight nine", None),
                                           ("fine", "one two three four five"), ("fine", "")])
def test_a_long_or_empty_line_is_refused(text, whisper):
    with pytest.raises(ValueError):
        Line(text, whisper)


def test_a_hand_on_the_lamp_silences_everything():
    assert VoicePolicy().choose(HELLO, 0, quiet=False, held=True, reply=True) is None


def test_night_uses_the_whisper():
    assert VoicePolicy().choose(HELLO, 0, quiet=True, held=False) == "Hello."


def test_night_drops_a_line_with_no_whisper():
    assert VoicePolicy().choose(LINES["air"], 0, quiet=True, held=False) is None


@pytest.mark.parametrize("quiet, text, said", [
    (False, "one two three four five six seven eight", "one two three four five six seven eight"),
    (True, "one two three four five six seven eight", "Hush."), (True, "one two three four", "one two three four"),
    (True, "one two three four five", "Hush."), (False, "one two three four five six seven eight nine", "Hush."),
])
def test_the_last_gate_holds_any_text_to_the_hour(quiet, text, said):
    assert fit(text, "Hush.", quiet) == said


def test_the_last_gate_says_nothing_when_there_is_no_whisper():
    assert fit("one two three four five", None, True) is None


def test_lines_keep_a_gap():
    policy = VoicePolicy(gap_s=20)
    assert policy.choose(HELLO, 0, quiet=False, held=False)
    assert policy.choose(HELLO, 19.9, quiet=False, held=False) is None
    assert policy.choose(HELLO, 20, quiet=False, held=False)


def test_an_hour_has_a_budget_that_comes_back():
    policy = VoicePolicy(gap_s=1, most_an_hour=2)
    assert [bool(policy.choose(HELLO, at, quiet=False, held=False)) for at in (0, 10, 20, 3601)] == [
        True, True, False, True]


def test_an_answer_skips_the_budget_and_does_not_spend_it():
    policy = VoicePolicy(gap_s=20)
    assert policy.choose(HELLO, 0, quiet=False, held=False, reply=True)
    assert policy.choose(HELLO, 1, quiet=False, held=False)
    assert policy.choose(HELLO, 2, quiet=False, held=False, reply=True)


@pytest.mark.parametrize("co2", [None, 700, 1300])
@pytest.mark.parametrize("build", [None, "running", "passed", "failed"])
def test_status_fits_every_state(co2, build):
    line = status_line(co2, bool(co2 and co2 > 1100), build)
    assert words(line.text) <= 8 and words(line.whisper) <= 4
    assert ("Air unknown." in line.text) is (co2 is None)


def test_status_does_not_call_the_unknown_calm():
    assert status_line(None, False, None).whisper == "No news yet."
    assert status_line(700, False, None).whisper == "All calm."


@pytest.mark.parametrize("said", ['"What did you change?"', "  What did   you change? "])
def test_a_good_model_question_is_tidied(said):
    assert tidy_question(said, "fallback") == "What did you change?"


@pytest.mark.parametrize(
    "said", [None, 7, "", "Try again.", "What broke? And why?", "Hm. What broke?", "?" * 3,
             "What on earth could possibly have gone wrong here today?", "What\x07 broke?"],
)
def test_anything_else_becomes_the_written_question(said):
    assert tidy_question(said, "fallback") == "fallback"
