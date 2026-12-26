"""Which sense wins, what is said once, and what a hand on the lamp stops."""

from __future__ import annotations

import itertools
import json
import math

import pytest
from conftest import DAY, NIGHT

from helio.choreography import MOVE_NAMES
from helio.light_grammar import LIGHT_SCORES, Light
from helio.sensor_fusion import (
    AIR_LINE, ARRIVAL, BREATHE, DEEP_WORK, FAILED, GOODNIGHT, PASSED, RELEASED, SOOTHE, STALE_AIR, STARTLE, TOPICS, UNSLUMP,
    YIELD, Config, StudioMind, Tier, intent,
)

ACTS = (AIR_LINE, ARRIVAL, YIELD, RELEASED, SOOTHE, STARTLE, STALE_AIR, PASSED, FAILED, DEEP_WORK, BREATHE, GOODNIGHT, UNSLUMP)


# What a sensor or a careless server can put where a number belongs.
NOT_NUMBERS = (math.inf, -math.inf, math.nan, json.loads("1e999"), 10**400, -(10**400), {"bad": 1}, [[1200]], "1e999")


def mind(minute=DAY, **config) -> StudioMind:
    return StudioMind(Config(**config), wall_minutes=lambda: minute)


def present(**config) -> StudioMind:
    """Someone is here, and has been greeted by 2 seconds in."""
    each = mind(**config)
    each.sense("room/presence", {"someone": True}, 0.0)
    assert each.next_act(1.5) is ARRIVAL
    return each


def air(each, ppm, now):
    each.sense("air/state", {"co2_ppm": ppm}, now)


def say(each, text, now, finished=True):
    each.sense("voice/heard", {"text": text, "finished": finished}, now)


def clap(each, now, rise=40):
    each.sense("ears/sudden", {"peak_db": -60 + rise, "floor_db": -60}, now)


def pet(each, now, contact=1):
    each.sense("controls/pet", {"enabled": True, "session_id": "s", "contact_id": contact}, now)


def hand(each, pushed, now):
    each.sense("body/hand", {"pushed": pushed}, now)


def lean(each, size, start, stop):
    at = start
    while at <= stop:
        each.sense("eyes/near", {"size": size}, at)
        at += 0.5


# The tiers.

CUES = {
    0: (YIELD, lambda m, t: hand(m, True, t)),
    1: (STARTLE, lambda m, t: clap(m, t)),
    2: (STALE_AIR, lambda m, t: air(m, 1200, t)),
    3: (PASSED, lambda m, t: m.sense("ci/build", {"state": "passed", "run": 1}, t)),
    4: (UNSLUMP, lambda m, t: lean(m, 0.5, t - 3, t)),
}


@pytest.mark.parametrize("low, high", list(itertools.combinations(CUES, 2)))
def test_the_lower_tier_always_goes_first(low, high):
    each = present(slump_hold_s=2)
    CUES[high][1](each, 10.0)
    CUES[low][1](each, 10.0)
    assert each.next_act(10.0) is CUES[low][0]


@pytest.mark.parametrize("tier", CUES)
def test_each_cue_alone_gets_its_own_act(tier):
    each = present(slump_hold_s=2)
    CUES[tier][1](each, 10.0)
    act = each.next_act(10.0)
    assert act is CUES[tier][0] and act.tier == tier


def test_every_cue_at_once_plays_in_order():
    each = present(slump_hold_s=2)
    for tier in (4, 3, 2):
        CUES[tier][1](each, 10.0)
    pet(each, 10.0)
    assert [each.next_act(10.0 + i) for i in range(5)] == [SOOTHE, STALE_AIR, PASSED, UNSLUMP, None]


@pytest.mark.parametrize("playing", range(1, 6))
def test_only_a_lower_tier_may_cut_in(playing):
    each = present()
    air(each, 1200, 10.0)
    assert (each.next_act(10.0, Tier(playing)) is STALE_AIR) is (playing > Tier.AIR)


def test_acts_name_real_moves_and_lights():
    for act in ACTS:
        assert act.light in LIGHT_SCORES
        assert act.move is None or act.move in MOVE_NAMES
    assert {act.move for act in ACTS} - {None} == set(MOVE_NAMES)


# Tier 0: the hand.

def test_a_hand_drops_the_noise_it_made():
    each = present()
    clap(each, 10.0)
    pet(each, 10.0)
    hand(each, True, 10.1)
    assert each.next_act(10.1) is YIELD
    hand(each, False, 12.0)
    assert each.next_act(12.0) is RELEASED
    assert each.next_act(12.1) is None


def test_nothing_begins_while_a_hand_holds_on():
    each = present(slump_hold_s=2)
    hand(each, True, 10.0)
    assert each.next_act(10.0) is YIELD
    for tier in (1, 2, 3, 4):
        CUES[tier][1](each, 12.0)
    pet(each, 12.0)
    say(each, "Goodnight, Helio.", 12.0)
    assert each.next_act(12.0) is None
    hand(each, False, 13.0)
    assert each.next_act(13.0) is RELEASED


def test_one_long_push_is_one_yield():
    each = present()
    for at in (10.0, 10.2, 10.4):
        hand(each, True, at)
    assert each.next_act(10.5) is YIELD
    assert each.next_act(10.6) is None


def test_a_hand_is_felt_even_with_nobody_seen():
    each = mind()
    hand(each, True, 0.0)
    assert each.next_act(0.0) is YIELD


# Tier 1: affection and startle.

@pytest.mark.parametrize("first, second", [(pet, clap), (clap, pet)])
def test_a_pat_that_makes_a_noise_is_only_a_pat(first, second):
    each = present()
    first(each, 10.0)
    second(each, 10.1)
    assert each.next_act(10.1) is SOOTHE
    assert each.next_act(10.2) is None


def test_one_contact_is_one_pet():
    each = present()
    for at in (10.0, 10.5, 11.0):
        pet(each, at)
        got = each.next_act(at)
        assert (got is SOOTHE) is (at == 10.0)
    pet(each, 15.0, contact=2)
    assert each.next_act(15.0) is SOOTHE


@pytest.mark.parametrize("gesture, source, counts", [("stroke", "head", True), ("hold", "head", True),
                                                      ("touch", "head", True), ("tap", "head", False),
                                                      ("stroke", "base", False)])
def test_only_a_gentle_touch_on_the_head_is_affection(gesture, source, counts):
    each = present()
    each.sense("controls/touch", {"source": source, "gesture": gesture}, 10.0)
    assert (each.next_act(10.0) is SOOTHE) is counts


def test_touch_that_is_switched_off_is_ignored():
    each = present()
    each.sense("controls/pet", {"enabled": False, "contact_id": 1}, 10.0)
    assert each.next_act(10.0) is None


def test_a_small_noise_is_no_startle():
    each = present()
    clap(each, 10.0, rise=19)
    assert each.next_act(10.0) is None


def test_a_noisy_room_startles_it_once():
    each = present()
    got = []
    for at in range(10, 26, 2):
        clap(each, float(at))
        got.append(each.next_act(float(at)))
    assert got.count(STARTLE) == 2  # at 10 s, and after the 8 second rest


@pytest.mark.parametrize("nobody_s", [None, 0, 30])
def test_an_empty_room_is_never_startled(nobody_s):
    each = present()
    clap(each, 10.0)  # a door shut on the way out
    each.sense("room/presence", {"someone": False, "nobody_s": nobody_s}, 10.1)
    for turn in range(30):
        assert each.next_act(10.2 + 10 * turn) is None
        clap(each, 20.2 + 10 * turn)
    each.sense("room/presence", {"someone": True}, 400.0)
    each.next_act(402.0)
    clap(each, 403.0)
    assert each.next_act(403.0) is STARTLE  # and it still looks up when somebody is there


def test_a_room_never_seen_to_hold_anyone_is_not_startled():
    each = mind()
    clap(each, 1.0)
    assert each.next_act(1.0) is None


def test_its_own_voice_does_not_startle_it():
    each = present()
    each.sense("ears/level", {"own_voice": True, "level_db": -10, "floor_db": -60}, 10.0)
    clap(each, 10.0)
    assert each.next_act(10.0) is None
    assert not each.room_is_talking(10.0)


# Tier 2: the air, said once.

def test_stale_air_has_hysteresis_and_never_nags():
    each = present()
    heard = []
    for at, ppm in enumerate((900, 1100, 1101, 1500, 1000, 1200, 850, 1300, 849, 1000, 1101), start=10):
        air(each, ppm, float(at))
        heard.append(each.next_act(float(at)) is STALE_AIR)
    #        900    1100   1101  1500   1000   1200   850    1300   849    1000   1101
    assert heard == [False, False, True, False, False, False, False, False, False, False, True]


def test_the_cyan_glow_stays_until_the_air_clears():
    each = present()
    air(each, 1200, 10.0)
    each.next_act(10.0)
    assert each.ambient(11.0) == Light("cyan", 1)
    air(each, 900, 12.0)
    assert each.ambient(12.0) == Light("cyan", 1)
    air(each, 800, 13.0)
    assert each.ambient(13.0) == Light("warm", 2)


def test_stale_air_waits_for_someone_to_tell():
    each = mind()
    air(each, 1500, 0.0)
    assert each.next_act(0.0) is None
    each.sense("room/presence", {"someone": True}, 5.0)
    assert each.next_act(6.5) is STALE_AIR  # tier 2 comes before the greeting
    assert each.next_act(6.6) is ARRIVAL


def test_an_unsaid_air_line_is_owed_until_the_moment_is_calm():
    each = present()
    air(each, 1200, 10.0)
    assert each.next_act(10.0) is STALE_AIR
    each.unsaid(STALE_AIR)
    pet(each, 11.0)
    assert each.next_act(11.0) is SOOTHE
    assert each.next_act(12.9) is None  # still being petted
    each.sense("ears/level", {"level_db": -20, "floor_db": -60}, 13.0)
    assert each.next_act(13.5) is None  # someone is talking
    assert each.next_act(14.0, may_speak=False) is None  # it spoke a moment ago
    assert each.next_act(14.0, Tier.WORK) is None  # it cuts nothing short
    assert each.next_act(14.0) is AIR_LINE
    assert each.next_act(14.1) is None


def test_stale_air_is_not_started_once_the_latest_reading_has_recovered():
    """The glance is only started while the latest CO2 is still strictly above the high mark."""
    each = present()
    air(each, 1200, 10.0)
    air(each, 900, 10.1)  # recovered below the high mark before the next turn
    assert each.next_act(10.1) is None
    air(each, 1200, 10.2)  # stale again: a fresh warning is due
    assert each.next_act(10.2) is STALE_AIR


def test_a_queued_stale_air_glance_is_dropped_when_the_air_recovers():
    """A STALE_AIR waiting behind a higher-priority act is dropped once CO2 falls to the high mark."""
    each = present()
    pet(each, 10.0)
    air(each, 1200, 10.0)
    assert each.next_act(10.0) is SOOTHE  # the pat goes first; STALE_AIR waits
    air(each, 1100, 10.1)  # exactly at the high mark: no longer strictly above it
    assert each.next_act(10.1) is None
    assert each.next_act(10.2) is None


def test_a_queued_stale_air_glance_survives_a_reading_still_above_the_high_mark():
    each = present()
    pet(each, 10.0)
    air(each, 1200, 10.0)
    assert each.next_act(10.0) is SOOTHE
    air(each, 1101, 10.1)  # still strictly above: the glance stays queued
    assert each.next_act(10.1) is STALE_AIR


@pytest.mark.parametrize("ppm", [None, "1500", -1, 0, float("nan"), True, *NOT_NUMBERS])
def test_a_broken_reading_changes_nothing(ppm):
    each = present()
    air(each, ppm, 10.0)
    assert each.next_act(10.0) is None and each.co2_ppm is None


# Tier 3: builds and requests.

@pytest.mark.parametrize("topic", ["ci/build", "work/build"])
@pytest.mark.parametrize("state, act", [("passed", PASSED), ("failed", FAILED), ("running", None), ("odd", None)])
def test_builds_on_either_topic(topic, state, act):
    each = present()
    each.sense(topic, {"state": state, "run": 7}, 10.0)
    assert each.next_act(10.0) is act


def test_the_same_run_is_told_once():
    each = present()
    for at in (10.0, 11.0):
        each.sense("ci/build", {"state": "failed", "run": 7}, at)
    assert each.next_act(11.0) is FAILED
    each.sense("ci/build", {"state": "failed", "run": 7}, 12.0)
    assert each.next_act(12.0) is None
    each.sense("ci/build", {"state": "failed", "run": 8}, 13.0)
    assert each.next_act(13.0) is FAILED


def test_a_newer_result_replaces_one_still_waiting():
    each = present()
    each.sense("ci/build", {"state": "failed", "run": 7}, 10.0)
    each.sense("ci/build", {"state": "passed", "run": 8}, 10.1)
    assert each.next_act(10.2) is PASSED and each.next_act(10.3) is None


def test_a_running_build_pulses_blue():
    each = present()
    each.sense("ci/build", {"state": "running", "run": 7}, 10.0)
    assert {each.ambient(10.0 + i).colour for i in range(8)} == {"blue"}
    assert {each.ambient(10.0 + i).level for i in range(8)} == {1, 2}


@pytest.mark.parametrize(
    "text, wanted",
    [("Helio, deep work please.", "deep work"), ("Deep work", "deep work"), ("breathe with me", "breathe"),
     ("Helio, can we do a breathing thing together now", "breathe"), ("status", "status"),
     ("Lamp, what is the build status right now", "status"), ("Goodnight, Helio.", "goodnight"),
     ("good night", "goodnight"), ("", None), (None, None), ("hello there", None),
     ("I told them the status of the project was good", None), ("breathtaking view", None)],
)
def test_requests_are_understood_and_chatter_is_not(text, wanted):
    assert intent(text) == wanted


@pytest.mark.parametrize("text, act", [("deep work", DEEP_WORK), ("breathe", BREATHE), ("goodnight", GOODNIGHT)])
def test_a_request_becomes_its_act(text, act):
    each = present()
    say(each, text, 10.0, finished=False)
    assert each.next_act(10.0) is None
    say(each, text, 10.5)
    assert each.next_act(10.5) is act


def test_status_answers_with_what_it_last_read():
    each = present()
    air(each, 700, 10.0)
    each.sense("ci/build", {"state": "running", "run": 1}, 10.0)
    say(each, "Helio, status", 10.0)
    act = each.next_act(10.0)
    assert act.name == "status" and act.line.text == "Air is good. Build is running."


@pytest.mark.parametrize("seen", [True, False])
@pytest.mark.parametrize("text, act", [("Helio, breathe", BREATHE), ("Helio, deep work", DEEP_WORK)])
def test_an_explicit_request_wakes_it_from_goodnight(text, act, seen):
    each = present()
    say(each, "goodnight helio", 10.0)
    assert each.next_act(10.0) is GOODNIGHT and each.resting
    if not seen:  # the light is out, and the camera loses them
        each.sense("room/presence", {"someone": False, "nobody_s": 30}, 50.0)
    say(each, text, 60.0)
    assert each.next_act(60.0) is act and not each.resting


def test_goodnight_said_last_has_the_last_word():
    each = present()
    say(each, "breathe", 10.0)
    say(each, "goodnight", 10.1)
    assert [each.next_act(10.2), each.next_act(10.3)] == [BREATHE, GOODNIGHT] and each.resting


def test_goodnight_rests_until_someone_comes_back():
    each = present()
    say(each, "goodnight helio", 10.0)
    assert each.next_act(10.0) is GOODNIGHT
    assert each.ambient(11.0) is None
    air(each, 1500, 12.0)
    clap(each, 12.0)
    assert each.next_act(12.0) is None
    each.sense("room/presence", {"someone": False, "nobody_s": 30}, 60.0)
    each.sense("room/presence", {"someone": True}, 100.0)
    assert each.next_act(101.5) is STALE_AIR and each.next_act(101.6) is ARRIVAL


# Tier 4: leaning in.

def test_a_long_lean_is_answered_once_until_it_ends():
    each = present(slump_hold_s=5, slump_rest_s=10)
    lean(each, 0.5, 10.0, 14.5)
    assert each.next_act(14.5) is None
    lean(each, 0.5, 15.0, 15.0)
    assert each.next_act(15.0) is UNSLUMP
    lean(each, 0.5, 15.5, 60.0)
    assert each.next_act(60.0) is None
    lean(each, 0.2, 60.5, 60.5)
    lean(each, 0.5, 61.0, 66.0)
    assert each.next_act(66.0) is UNSLUMP


def test_the_lean_has_hysteresis_too():
    each = present(slump_hold_s=5)
    lean(each, 0.5, 10.0, 12.0)
    lean(each, 0.38, 12.5, 13.0)  # a little back, not clear of it
    lean(each, 0.5, 13.5, 15.0)
    assert each.next_act(15.0) is UNSLUMP


def test_a_face_that_went_away_is_not_a_long_lean():
    each = present(slump_hold_s=5)
    lean(each, 0.5, 10.0, 12.0)
    assert each.next_act(40.0) is None
    lean(each, 0.5, 41.0, 41.0)
    assert each.next_act(41.0) is None


def test_deep_work_is_given_twice_as_long():
    each = present(slump_hold_s=5)
    say(each, "deep work", 9.0)
    assert each.next_act(9.0) is DEEP_WORK
    lean(each, 0.5, 10.0, 16.0)
    assert each.next_act(16.0) is None
    lean(each, 0.5, 16.5, 20.0)
    assert each.next_act(20.0) is UNSLUMP


# Tier 5: arriving, leaving and the clock.

def test_a_passer_by_is_not_greeted():
    each = mind()
    each.sense("room/presence", {"someone": True}, 0.0)
    each.sense("room/presence", {"someone": False, "nobody_s": 0}, 0.5)
    assert each.next_act(5.0) is None


def test_a_moment_away_is_not_a_new_arrival():
    each = present()
    each.sense("room/presence", {"someone": False, "nobody_s": 19}, 30.0)
    each.sense("room/presence", {"someone": True}, 31.0)
    assert each.next_act(33.0) is None and each.present


def test_an_empty_room_gives_the_light_back():
    each = present()
    each.sense("room/presence", {"someone": False, "nobody_s": 20}, 30.0)
    assert each.ambient(30.0) is None


def test_the_room_clock_wins_over_the_wall():
    each = mind(NIGHT)
    assert each.quiet
    each.sense("sim/clock", {"time": "12:00"}, 0.0)
    assert not each.quiet
    each.sense("sim/clock", {"time": "22:00"}, 1.0)
    assert each.quiet
    each.sense("sim/clock", {"time": "broken"}, 2.0)
    assert each.quiet  # back to the wall


def test_an_act_nobody_could_play_goes_stale():
    each = present()
    clap(each, 10.0)
    assert each.next_act(20.0) is None


# Whatever arrives.

JUNK = (None, 7, "text", [], {}, {"someone": "yes"}, {"pushed": 1}, {"co2_ppm": []}, {"text": 3, "finished": True},
        {"size": "big"}, {"state": ["failed"]}, {"level_db": None}, {"time": 5}, {"peak_db": "x", "floor_db": None})


@pytest.mark.parametrize("topic", [*TOPICS, "no/such_topic"])
def test_no_message_can_break_it(topic):
    each = present()
    for at, message in enumerate(JUNK, start=10):
        each.sense(topic, message, float(at))
        each.next_act(float(at))
        each.ambient(float(at))


@pytest.mark.parametrize("value", NOT_NUMBERS, ids=lambda value: str(value)[:12])
def test_no_number_out_of_this_world_can_break_it(value):
    each = present()
    fields = ("co2_ppm", "size", "peak_db", "floor_db", "level_db", "nobody_s", "pm25", "temp_c", "humidity", "time")
    for at, topic in enumerate(TOPICS, start=10):
        for wrong in fields:
            sound = {"co2_ppm": 700, "size": 0.1, "peak_db": -60, "floor_db": -60, "level_db": -60}
            each.sense(topic, {**sound, wrong: value, "someone": topic == "room/presence" and wrong != "nobody_s"}, at)
            each.next_act(float(at))
            each.ambient(float(at))
    assert each.co2_ppm == 700 and not each.air_high and each.present


@pytest.mark.parametrize("value", NOT_NUMBERS, ids=lambda value: str(value)[:12])
def test_facts_out_of_this_world_are_ignored(value):
    assert Config.from_facts({"helio": {"slump_hold_s": value, 7: 1, (1, 2): 3}}) == Config()


def test_facts_tune_known_numbers_only():
    config = Config.from_facts({"helio": {"slump_hold_s": 3, "co2_high_ppm": "lots", "away_s": -1, "other": 9}})
    assert config == Config(slump_hold_s=3)
    assert Config.from_facts(None) == Config.from_facts({"helio": 3}) == Config()


@pytest.mark.parametrize("wrong", [{"co2_high_ppm": 800}, {"slump_size": 0.3}])
def test_thresholds_without_hysteresis_are_refused(wrong):
    with pytest.raises(ValueError):
        Config(**wrong)
