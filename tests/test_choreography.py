"""The ten moves: named once, safe on every robot, and shaped like what they mean."""

from __future__ import annotations

import pai
import pytest
from conftest import ROBOT_LIMITS, limits_named

from helio.choreography import MOST_MOVE_NAMES, MOVE_NAMES, MOVE_SCORES, QUIET_SIZE, build, library
from helio.kinematics import HOME, problems
from helio.light_grammar import LIGHT_SCORES

EXPECTED = {
    "awaken_sunrise", "focus_settle", "window_co2_glance", "startle_scan", "pet_soothe_dip",
    "hand_yield_bow", "build_victory_bow", "build_empathy_lean", "breathe_478_wave", "quiet_dusk_settle",
}


def test_the_names_are_few_and_fixed():
    assert set(MOVE_NAMES) == EXPECTED
    assert len(MOVE_NAMES) <= MOST_MOVE_NAMES == 16


def test_the_scores_cannot_be_changed_while_running():
    with pytest.raises(TypeError):
        MOVE_SCORES["another"] = ()


@pytest.mark.parametrize("name", MOVE_NAMES)
def test_a_name_is_one_the_body_takes(name):
    assert len(name) <= 32 and name.replace("_", "").isalnum() and name == name.lower()
    assert name not in pai.GESTURES


@pytest.mark.parametrize("size", [1.0, QUIET_SIZE])
@pytest.mark.parametrize("robot", ROBOT_LIMITS)
@pytest.mark.parametrize("name", MOVE_NAMES)
def test_every_move_is_safe_on_every_robot(name, robot, size):
    limits = limits_named(robot)
    clip = build(name, limits, size=size)
    assert problems(clip, limits) == []
    assert clip.frames[0] == clip.frames[-1] == HOME
    assert max(clip.peak_deg_per_s) <= 100.0
    assert 1.5 <= clip.duration_s <= 10.0
    assert 40 <= clip.step_ms <= 1000
    assert pai.move_counts(clip.frames) == clip.counts()


@pytest.mark.parametrize("name", MOVE_NAMES)
def test_quiet_hours_play_the_same_move_smaller(name):
    loud, soft = build(name), build(name, size=QUIET_SIZE)
    assert max(soft.farthest) < max(loud.farthest)


@pytest.mark.parametrize("robot", ["product", "app_reach"])
@pytest.mark.parametrize("name", MOVE_NAMES)
def test_a_real_head_that_hardly_turns_does_not_flatten_a_move(name, robot):
    clip = build(name, limits_named(robot))
    assert max(clip.farthest[2:]) >= 5.0


def frames_of(name):
    return build(name).frames


def test_sunrise_lifts():
    assert max(frame[4] for frame in frames_of("awaken_sunrise")) > 10


def test_the_glance_looks_at_the_window_only():
    yaws = [frame[2] for frame in frames_of("window_co2_glance")]
    assert min(yaws) < -15 and max(yaws) <= 0


def test_the_startle_looks_both_ways():
    yaws = [frame[2] for frame in frames_of("startle_scan")]
    assert min(yaws) < -10 and max(yaws) > 10


@pytest.mark.parametrize("name", ["pet_soothe_dip", "hand_yield_bow", "build_victory_bow", "quiet_dusk_settle"])
def test_bows_go_forward_and_down(name):
    assert any(frame[3] > 8 and frame[4] < -8 for frame in frames_of(name))


def test_the_breath_keeps_four_seven_eight():
    clip = build("breathe_478_wave")
    top = max(frame[4] for frame in clip.frames)
    held = [i for i, frame in enumerate(clip.frames) if frame[4] > top - 0.01]
    breathe_in = held[0] * clip.step_ms / 1000
    hold = (held[-1] - held[0]) * clip.step_ms / 1000
    out = clip.duration_s - breathe_in - hold
    assert hold / breathe_in == pytest.approx(7 / 4, rel=0.12)
    assert out / breathe_in == pytest.approx(8 / 4, rel=0.12)


def test_the_breath_and_its_light_last_alike():
    assert build("breathe_478_wave").duration_s == pytest.approx(LIGHT_SCORES["breath"].lasts_s, abs=0.2)


def test_the_library_holds_every_move():
    assert tuple(library()) == MOVE_NAMES


def test_an_unknown_move_says_what_there_is():
    with pytest.raises(KeyError, match="awaken_sunrise"):
        build("moonwalk")


@pytest.mark.parametrize("size", [0, -1, 1.01])
def test_a_senseless_size_is_refused(size):
    with pytest.raises(ValueError):
        build("focus_settle", size=size)
