"""Ten colours, five levels, and never above two at night."""

from __future__ import annotations

import pai
import pytest

from helio.light_grammar import (
    COLOURS, LEAST_STEP_S, LIGHT_SCORES, QUIET_LEVEL, Light, LightScore, is_quiet, minutes, pulse, quiet_cap,
)


def test_the_colours_are_the_sdk_own():
    assert set(COLOURS) == set(pai.COLOURS)


@pytest.mark.parametrize("colour", COLOURS)
def test_every_colour_works_at_every_level_and_is_capped_at_night(colour):
    for level in range(1, 6):
        light = Light(colour, level)
        assert quiet_cap(light, False) == light
        assert quiet_cap(light, True) == Light(colour, min(level, QUIET_LEVEL))


@pytest.mark.parametrize("colour", ["magenta", "", "WARM", None])
def test_other_colours_are_refused(colour):
    with pytest.raises(ValueError):
        Light(colour, 1)


@pytest.mark.parametrize("level", [0, 6, -1, 2.0, True, "3"])
def test_other_levels_are_refused(level):
    with pytest.raises(ValueError):
        Light("warm", level)


@pytest.mark.parametrize("name", LIGHT_SCORES)
def test_every_score_stays_in_range_and_dim_at_night(name):
    score = LIGHT_SCORES[name]
    for tick in range(int(score.lasts_s * 20) + 20):
        light = score.at(tick / 20)
        assert light.colour in pai.COLOURS and 1 <= light.level <= 5
        assert quiet_cap(light, True).level <= 2


@pytest.mark.parametrize("name", LIGHT_SCORES)
def test_no_score_flashes(name):
    steps = [at for at, _ in LIGHT_SCORES[name].steps]
    assert all(after - before >= LEAST_STEP_S for before, after in zip(steps, steps[1:]))
    changes = max((sum(at <= t < at + 1.0 for t in steps) for at in steps), default=0)
    assert changes <= 3  # the ceiling for flashes in any one second


@pytest.mark.parametrize(
    "steps, lasts",
    [((), 1.0), (((0.5, Light("warm", 1)),), 1.0), (((0.0, Light("warm", 1)), (0.1, Light("warm", 2))), 1.0),
     (((0.0, Light("warm", 1)),), 0.0)],
)
def test_a_broken_score_is_refused(steps, lasts):
    with pytest.raises(ValueError):
        LightScore("broken", steps, lasts)


@pytest.mark.parametrize(
    "clock, quiet",
    [("21:59", False), ("22:00", True), ("23:59", True), ("00:00", True), ("06:59", True), ("07:00", False),
     ("12:00", False)],
)
def test_quiet_hours_begin_at_ten_and_end_at_seven(clock, quiet):
    assert is_quiet(minutes(clock)) is quiet


@pytest.mark.parametrize("clock", ["24:00", "7:00", "12:60", "", "noon", None, 1200, "12:00\n"])
def test_a_clock_that_is_no_clock_is_none(clock):
    assert minutes(clock) is None


def test_the_pulse_only_steps_between_two_levels():
    levels = {pulse("blue", tick / 10).level for tick in range(80)}
    assert levels == {1, 2}


def test_red_is_never_bright():
    reds = [light.level for score in LIGHT_SCORES.values() for _, light in score.steps if light.colour == "red"]
    assert reds and max(reds) <= 2
