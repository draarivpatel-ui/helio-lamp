"""Helio's loop on a robot that only remembers, in time that only we move."""

from __future__ import annotations

import pai
import pytest
from conftest import NIGHT, ROBOT_LIMITS, Desk

from helio.light_grammar import Light
from helio.main import SOURCE
from helio.sensor_fusion import Config


AIR = "Air's getting heavy. Crack the window a little?"


def kinds(desk):
    """The first time each kind of thing was done, in order."""
    return list(dict.fromkeys(kind for kind, _ in desk.robot.log if kind != "release"))


def test_body_then_light_then_voice(settled):
    settled.tell("air/state", co2_ppm=1200)
    settled.run(10)
    assert kinds(settled) == ["move", "light", "say"]
    assert settled.robot.moves() == ["window_co2_glance"]
    assert settled.robot.said() == ["Air's getting heavy. Crack the window a little?"]


def test_the_line_waits_until_the_body_is_still(settled):
    settled.robot.speaking.clear()
    settled.tell("air/state", co2_ppm=1200)
    settled.run(3.9)
    assert settled.helio.voice._speaking is None
    settled.run(0.5)
    assert settled.helio.voice.busy
    settled.robot.speaking.set()
    settled.helio.voice.finish(2)


def test_a_greeting_has_no_words(desk):
    desk.tell("room/presence", someone=True)
    desk.run(10)
    assert desk.acts() == ["arrival"]
    assert desk.robot.said() == []


def test_a_hand_stops_an_act_before_it_speaks(settled):
    settled.tell("air/state", co2_ppm=1200)
    settled.run(1.0)
    settled.tell("body/hand", pushed=True)
    settled.run(3.0)
    assert settled.acts() == ["stale_air", "hand_on"]
    assert settled.robot.said() == []
    assert settled.robot.lights()[-1] == ("warm", 1)
    settled.tell("body/hand", pushed=False)
    settled.run(1.0)
    assert settled.acts()[-1] == "hand_off" and settled.robot.said() == []
    settled.run(30.0)  # the bow ends, and the air is still stale: the line it owed is said once
    assert settled.robot.moves() == ["window_co2_glance", "hand_yield_bow"]
    assert settled.robot.said() == [AIR]


def test_a_hand_is_answered_within_one_turn_of_the_loop(settled):
    settled.tell("ci/build", state="passed", run=1)
    settled.run(0.5)
    settled.tell("body/hand", pushed=True)
    settled.run(0.05)
    assert settled.robot.lights()[-1] == ("warm", 1)


def test_nothing_moves_while_held(settled):
    settled.tell("body/hand", pushed=True)
    settled.run(0.2)
    settled.robot.log.clear()
    for topic, message in (("ears/sudden", {"peak_db": 0, "floor_db": -60}), ("air/state", {"co2_ppm": 2000}),
                           ("ci/build", {"state": "failed", "run": 3}), ("voice/heard", {"text": "status", "finished": True})):
        settled.tell(topic, **message)
        settled.run(1.0)
    assert settled.robot.moves() == [] and settled.robot.said() == []


def test_a_second_push_interrupts_the_bow(settled):
    settled.tell("body/hand", pushed=True)
    settled.run(1.0)
    settled.tell("body/hand", pushed=False)
    settled.run(0.5)
    settled.tell("body/hand", pushed=True)
    settled.run(0.1)
    assert settled.acts() == ["hand_on", "hand_off", "hand_on"]


def test_clips_never_cut_each_other_off(settled):
    settled.tell("ci/build", state="passed", run=1)
    settled.run(1.0)
    settled.tell("controls/pet", enabled=True, session_id="s", contact_id=1)
    settled.run(1.0)
    assert settled.robot.moves() == ["build_victory_bow"]
    assert settled.robot.lights()[-1][0] == "pink"  # its light shows at once
    settled.run(4.0)
    assert settled.robot.moves() == ["build_victory_bow", "pet_soothe_dip"]


def test_a_body_that_never_answers_does_not_jam_the_loop(settled):
    settled.answers = False
    settled.tell("ci/build", state="passed", run=1)
    settled.run(20)
    assert settled.helio.now_playing is None
    settled.tell("ci/build", state="passed", run=2)
    settled.run(1)
    assert settled.robot.moves() == ["build_victory_bow"] * 2


@pytest.mark.parametrize("error", [pai.LampError("asleep"), ValueError("too far")])
def test_a_refused_move_still_gets_its_light_and_line(settled, error):
    settled.robot.move_error = error
    settled.tell("air/state", co2_ppm=1200)
    settled.run(8)
    assert ("cyan", 3) in settled.robot.lights()
    assert len(settled.robot.said()) == 1


def test_a_robot_with_no_ring_still_moves_and_speaks(settled):
    settled.robot.light_error = pai.LampError("no clock")
    settled.tell("air/state", co2_ppm=1200)
    settled.run(8)
    assert settled.robot.moves() and settled.robot.said()


def test_a_light_that_fails_on_arrival_leaves_nothing_to_give_back(desk):
    desk.robot.light_error = pai.LampError("no clock")
    desk.tell("room/presence", someone=True, nobody_s=0)
    desk.run(8)
    assert desk.acts() == ["arrival"] and desk.helio.ring.shown is None
    desk.tell("room/presence", someone=False, nobody_s=30)
    desk.run(2)
    desk.helio.close()
    assert ("release", None) not in desk.robot.log


def test_a_light_that_fails_for_a_status_reply_in_an_empty_room(desk):
    desk.robot.light_error = pai.LampError("no clock")
    desk.tell("voice/heard", text="Helio, status", finished=True)
    desk.run(8)
    assert desk.acts() == ["status"] and len(desk.robot.said()) == 1
    assert desk.helio.now_playing is None and desk.helio.ring.shown is None


def test_a_light_that_fails_keeps_the_one_already_held(settled):
    settled.robot.light_error = pai.LampError("no clock")
    settled.tell("ci/build", state="passed", run=1)
    settled.run(1)
    assert settled.helio.ring.shown == Light("warm", 2)  # as the SDK does: the older light holds on
    settled.tell("room/presence", someone=False, nobody_s=30)
    settled.run(8)
    assert settled.robot.log[-1] == ("release", None) and settled.helio.ring.shown is None


def test_a_refused_light_is_not_asked_for_again_every_turn(desk, monkeypatch):
    asked = []

    def refuse(colour, level, **_):
        asked.append((colour, level))
        raise pai.LampError("no clock")

    monkeypatch.setattr(desk.robot, "light", refuse)
    desk.tell("room/presence", someone=True, nobody_s=0)
    desk.run(30)
    assert asked == [("warm", 1), ("warm", 2), ("warm", 3), ("warm", 2)]


def test_a_failed_voice_does_not_stop_it(settled):
    settled.robot.say_error = pai.LampError("muted")
    settled.tell("air/state", co2_ppm=1200)
    settled.run(8)
    assert settled.helio.now_playing is None


@pytest.mark.parametrize("part", ["move_error", "light_error"])
def test_a_lost_connection_is_not_hidden(settled, part):
    setattr(settled.robot, part, pai.NotConnected("gone"))
    settled.tell("air/state", co2_ppm=1200)
    with pytest.raises(pai.NotConnected):
        settled.run(1)


def test_it_lets_people_finish_talking(settled):
    settled.tell("air/state", co2_ppm=1200)
    for _ in range(12):  # six seconds of talk, through the end of the glance
        settled.tell("ears/level", level_db=-20, floor_db=-60)
        settled.run(0.5)
    assert settled.robot.said() == []
    settled.run(2)
    assert len(settled.robot.said()) == 1


def test_a_line_nobody_has_room_for_is_let_go(settled):
    settled.tell("ci/build", state="failed", run=1)
    for _ in range(30):
        settled.tell("ears/level", level_db=-20, floor_db=-60)
        settled.run(0.5)
    settled.run(5)
    assert settled.robot.said() == []


def talk(desk, seconds):
    for _ in range(round(seconds / 0.5)):
        desk.tell("ears/level", level_db=-20, floor_db=-60)
        desk.run(0.5)


def test_a_stale_air_line_waits_out_a_conversation_and_is_said_once(settled):
    talk(settled, 2)
    settled.tell("air/state", co2_ppm=1200)
    talk(settled, 60)
    assert settled.robot.said() == [] and settled.acts() == ["stale_air"]  # held without fidgeting
    settled.run(3)
    assert settled.robot.said() == [AIR]
    for _ in range(60):
        settled.tell("air/state", co2_ppm=1300)
        settled.run(10)
    assert settled.robot.said() == [AIR]
    assert settled.robot.moves() == ["window_co2_glance"]  # one glance, however late the line


@pytest.mark.parametrize("pat_at", [0.0, 0.5, 2.0, 3.5])
def test_a_stale_air_line_waits_out_a_pat_and_is_said_once(settled, pat_at):
    settled.tell("air/state", co2_ppm=1200)
    settled.run(pat_at)
    for _ in range(20):  # ten seconds of one long stroke
        settled.tell("controls/pet", enabled=True, session_id="s", contact_id=1)
        settled.run(0.5)
    if pat_at:
        assert settled.robot.said() == []
    settled.run(300)
    assert settled.robot.said() == [AIR]
    assert settled.robot.moves().count("window_co2_glance") == 1


def test_a_stale_air_line_waits_for_the_gap_between_lines(settled):
    settled.tell("ci/build", state="failed", run=1)
    settled.run(9)
    settled.tell("air/state", co2_ppm=1200)
    settled.run(8)
    assert len(settled.robot.said()) == 1
    settled.run(60)
    assert settled.robot.said()[1:] == [AIR]
    assert settled.acts() == ["build_failed", "stale_air", "air_line"]


def test_a_stale_air_line_is_forgotten_once_the_air_improves(settled):
    settled.tell("air/state", co2_ppm=1200)
    talk(settled, 12)
    settled.tell("air/state", co2_ppm=950)
    settled.run(30)
    assert settled.robot.said() == []
    settled.tell("air/state", co2_ppm=1150)  # worse again before it cleared: still owed
    settled.run(30)
    assert settled.robot.said() == [AIR]
    settled.tell("air/state", co2_ppm=800)
    settled.run(1)
    settled.tell("air/state", co2_ppm=1200)  # a new spell of stale air
    settled.run(30)
    assert settled.robot.said() == [AIR, AIR]


def test_no_stale_air_speech_once_the_air_recovers_while_talking_blocks_the_line(settled):
    """CO2 1200, talking blocks the line, CO2 drops to 800 then 500: zero stale-air speech."""
    settled.tell("air/state", co2_ppm=1200)
    talk(settled, 2)
    settled.tell("air/state", co2_ppm=800)
    talk(settled, 6)
    settled.tell("air/state", co2_ppm=500)
    settled.run(30)
    assert settled.robot.said() == []


def test_no_stale_air_speech_once_the_air_recovers_during_the_window_glance(settled):
    """CO2 1200, drops to 600 during the glance: zero stale-air speech."""
    settled.tell("air/state", co2_ppm=1200)
    settled.run(0.5)  # the glance is under way
    settled.tell("air/state", co2_ppm=600)
    settled.run(30)
    assert settled.robot.said() == []


def test_no_stale_air_glance_or_speech_once_the_air_recovers_while_a_hand_holds(settled):
    """Hand on lamp + CO2 1200, drops to 900, hand lets go: zero glance and zero speech."""
    settled.tell("body/hand", pushed=True)
    settled.tell("air/state", co2_ppm=1200)
    settled.run(1.0)
    settled.tell("air/state", co2_ppm=900)
    settled.tell("body/hand", pushed=False)
    settled.run(30)
    assert settled.robot.moves() == ["hand_yield_bow"]
    assert settled.robot.said() == []


def test_no_stale_air_glance_or_speech_once_the_air_recovers_during_a_pat(settled):
    """Pat in progress + CO2 1200, drops to 900: zero glance and zero speech."""
    settled.tell("controls/pet", enabled=True, session_id="s", contact_id=1)
    settled.tell("air/state", co2_ppm=1200)
    settled.run(0.5)
    settled.tell("air/state", co2_ppm=900)
    settled.run(30)
    assert settled.robot.moves() == ["pet_soothe_dip"]
    assert settled.robot.said() == []


def test_no_stale_air_glance_or_speech_once_the_air_recovers_after_a_long_hold(settled):
    """Hand held 10 min + CO2 1101, drops to 851: zero glance and zero speech."""
    settled.tell("body/hand", pushed=True)
    settled.run(600)
    settled.tell("air/state", co2_ppm=1101)
    settled.run(1.0)
    settled.tell("air/state", co2_ppm=851)
    settled.tell("body/hand", pushed=False)
    settled.run(30)
    assert settled.robot.moves() == ["hand_yield_bow"]
    assert settled.robot.said() == []


def test_no_stale_air_glance_when_air_recovers_behind_build_passed(settled):
    """CO2 1200 arrives during build_victory_bow, then drops to 600: zero glance and zero speech."""
    settled.tell("ci/build", state="passed", run=1)
    settled.run(0.5)
    settled.tell("air/state", co2_ppm=1200)
    settled.run(0.2)
    settled.tell("air/state", co2_ppm=600)
    settled.run(150)
    assert settled.robot.moves() == ["build_victory_bow"]
    assert settled.robot.said() == []


def test_no_stale_air_glance_when_air_recovers_behind_arrival(desk):
    """CO2 1200 arrives once awaken_sunrise is playing (past settle_s=1.0), then drops to 900."""
    desk.tell("room/presence", someone=True, nobody_s=0)
    desk.run(1.2)
    desk.tell("air/state", co2_ppm=1200)
    desk.run(0.2)
    desk.tell("air/state", co2_ppm=900)
    desk.run(150)
    assert desk.robot.moves() == ["awaken_sunrise"]
    assert desk.robot.said() == []


def test_cancelled_stale_air_glance_still_plays_on_re_rise_at_night():
    """Cancelled glance behind arrival does not suppress a genuine re-rise above 1100 at night."""
    desk = Desk(minute=NIGHT)
    desk.tell("room/presence", someone=True, nobody_s=0)
    desk.run(1.2)
    desk.tell("air/state", co2_ppm=1200)
    desk.run(0.2)
    desk.tell("air/state", co2_ppm=900)
    desk.run(0.2)
    desk.tell("air/state", co2_ppm=1200)
    desk.run(15)
    assert desk.robot.moves() == ["awaken_sunrise", "window_co2_glance"]
    assert desk.robot.said() == []


def test_suppressed_air_line_does_not_spend_the_voice_budget(settled):
    """When stale air clears during the glance, a build failure right after still asks its question."""
    settled.tell("air/state", co2_ppm=1200)
    settled.run(1.0)
    settled.tell("air/state", co2_ppm=600)
    settled.run(8.0)
    assert settled.robot.said() == []
    settled.tell("ci/build", state="failed", run=1)
    settled.run(9.0)
    assert len(settled.robot.said()) == 1


def test_at_night_the_light_alone_says_the_air_is_stale(night):
    night.tell("air/state", co2_ppm=1200)
    talk(night, 12)
    night.run(60)
    assert night.acts() == ["stale_air"] and night.robot.said() == []


def test_thirty_loud_sounds_do_not_stir_an_empty_room(settled):
    settled.tell("room/presence", someone=False, nobody_s=0)
    for second in range(30):
        settled.tell("ears/sudden", peak_db=-10, floor_db=-60)
        settled.run(10)
        settled.tell("room/presence", someone=False, nobody_s=10 * (second + 1))
    assert settled.acts() == [] and settled.robot.moves() == []


def test_a_request_after_goodnight_wakes_it(settled):
    settled.tell("voice/heard", text="Goodnight, Helio.", finished=True)
    settled.run(15)
    settled.tell("voice/heard", text="Helio, deep work.", finished=True)
    settled.run(8)
    assert settled.robot.moves() == ["quiet_dusk_settle", "focus_settle"]
    assert settled.helio.ring.shown == Light("white", 2)


def test_night_is_dim_small_and_nearly_wordless(night):
    for topic, message in (("air/state", {"co2_ppm": 1500}), ("ci/build", {"state": "passed", "run": 1}),
                           ("ci/build", {"state": "failed", "run": 2})):
        night.tell(topic, **message)
        night.run(9)
    night.tell("voice/heard", text="Goodnight, Helio.", finished=True)
    night.run(12)
    assert night.robot.lights() and max(level for _, level in night.robot.lights()) <= 2
    assert night.robot.said() == ["What changed last?", "Goodnight."]


def test_night_moves_are_smaller():
    def farthest(minute):
        desk = Desk(minute=minute)
        desk.arrive()
        call = desk.robot.move_calls[0]
        return max(abs(value) for frame in call["frames"] for value in frame)

    assert farthest(NIGHT) < farthest(12 * 60)


def test_the_light_is_capped_the_moment_night_falls(settled):
    settled.tell("ci/build", state="passed", run=1)
    settled.run(1.0)
    assert settled.robot.lights()[-1][1] > 2
    settled.minute = NIGHT
    settled.run(0.05)
    assert settled.robot.lights()[-1] == ("green", 2)


def test_the_ring_is_only_asked_when_it_changes(settled):
    settled.robot.log.clear()
    settled.run(30)
    assert settled.robot.lights() == []


def test_goodnight_gives_the_ring_back(settled):
    settled.tell("voice/heard", text="Goodnight, Helio.", finished=True)
    settled.run(15)
    assert settled.robot.log[-1] == ("release", None)
    settled.robot.log.clear()
    settled.helio.close()
    assert settled.robot.log == []


def test_closing_gives_the_ring_back(settled):
    settled.helio.close()
    assert settled.robot.log == [("release", None)]


@pytest.mark.parametrize("robot", ROBOT_LIMITS)
def test_live_limits_are_kept_from_the_next_move_on(desk, robot):
    limits = ROBOT_LIMITS[robot]
    if limits:
        desk.tell("body/limits", **limits)
    desk.arrive()
    from helio.kinematics import JointLimits
    allowed = JointLimits.from_body_limits(limits)
    assert all(allowed.allows(frame) for frame in desk.robot.move_calls[0]["frames"])


def test_every_request_says_who_asks_and_yields_to_people(settled):
    for call in (*settled.robot.move_calls, *settled.robot.light_calls):
        assert call["source"] == SOURCE and call["priority"] == "skill" and call["wait"] is False


# The optional model.

def fail_a_build(desk):
    desk.arrive()
    desk.tell("ci/build", state="failed", run=1)
    desk.run(9)
    return desk.robot


def test_no_model_is_called_unless_asked_for():
    robot = fail_a_build(Desk())
    assert robot.thoughts == 0 and robot.said() == ["What changed since it last passed?"]


def test_a_model_may_word_the_question():
    robot = fail_a_build(Desk(think=True))
    assert robot.thoughts == 1 and robot.said() == ["What did the last commit touch?"]


@pytest.mark.parametrize("lets_go", [False, True])
def test_a_hand_that_comes_while_the_model_thinks_stops_the_line(lets_go):
    desk = Desk(think=True)

    def push():
        desk.tell("body/hand", pushed=True)
        if lets_go:
            desk.tell("body/hand", pushed=False)

    desk.robot.while_thinking = push
    robot = fail_a_build(desk)
    assert robot.thoughts == 1 and robot.said() == []


@pytest.mark.parametrize("thought, said", [("What did the very last commit really touch?", "What changed last?"),
                                           ("What did you touch?", "What did you touch?")])
def test_a_model_keeps_to_four_words_at_night(thought, said):
    desk = Desk(minute=NIGHT, think=True)
    desk.robot.thought = thought
    assert fail_a_build(desk).said() == [said]


def test_a_model_that_answers_after_ten_keeps_to_four_words():
    desk = Desk(minute=22 * 60 - 1, think=True)
    desk.robot.while_thinking = lambda: setattr(desk, "minute", 22 * 60)
    assert fail_a_build(desk).said() == ["What changed last?"]


@pytest.mark.parametrize("thought, error", [("I think you should rewrite all of it today.", None),
                                            ("", pai.LampError("offline"))])
def test_a_poor_or_missing_model_falls_back(thought, error):
    desk = Desk(think=True)
    desk.robot.thought, desk.robot.think_error = thought, error
    assert fail_a_build(desk).said() == ["What changed since it last passed?"]


def test_a_think_reply_is_dropped_if_someone_starts_talking_while_the_model_thinks():
    desk = Desk(think=True)

    def talk_over():
        desk.tell("ears/level", level_db=-20, floor_db=-60)

    desk.robot.while_thinking = talk_over
    robot = fail_a_build(desk)
    assert robot.thoughts == 1 and robot.said() == []


def test_a_think_reply_is_dropped_if_the_person_leaves_while_the_model_thinks():
    desk = Desk(think=True)

    def leave():
        desk.tell("room/presence", someone=False, nobody_s=30)

    desk.robot.while_thinking = leave
    robot = fail_a_build(desk)
    assert robot.thoughts == 1 and robot.said() == []


def test_a_think_reply_is_dropped_if_the_build_passes_while_the_model_thinks():
    desk = Desk(think=True)

    def build_passes():
        desk.tell("ci/build", state="passed", run=2)

    desk.robot.while_thinking = build_passes
    robot = fail_a_build(desk)
    assert robot.thoughts == 1 and robot.said() == []


# The six acts, in fake time.

def test_the_storyboard_plays_in_order():
    """The same day as environments/helio-studio, with a perfect body and no clock but ours."""
    desk = Desk(minute=21 * 60 + 20, config=Config(slump_hold_s=2.5))
    heard = {"finished": True}
    script = [
        (1, "room/presence", {"someone": True}),
        (9.8, "voice/heard", {"text": "Helio, deep work please.", **heard}),
        (16, "air/state", {"co2_ppm": 1180}), (26, "air/state", {"co2_ppm": 1240}),
        (30, "air/state", {"co2_ppm": 960}), (31.5, "air/state", {"co2_ppm": 1130}),
        (34, "air/state", {"co2_ppm": 780}),
        (40, "controls/pet", {"enabled": True, "session_id": "s", "contact_id": 1}),
        (40.1, "ears/sudden", {"peak_db": -20, "floor_db": -62}),
        (45, "body/hand", {"pushed": True}), (48, "body/hand", {"pushed": False}),
        (52.5, "ears/sudden", {"peak_db": -15, "floor_db": -62}),
        (58, "ci/build", {"state": "running", "run": 41}), (62, "ci/build", {"state": "failed", "run": 41}),
        (71, "ci/build", {"state": "running", "run": 42}), (74, "ci/build", {"state": "passed", "run": 42}),
        *[(80 + i / 2, "eyes/near", {"size": 0.5}) for i in range(30)],
        (95.5, "eyes/near", {"size": 0.2}),
        (101, "sim/clock", {"time": "22:05"}),
        (104.2, "voice/heard", {"text": "Goodnight, Helio.", **heard}),
    ]
    lights_by_night = None
    for at, topic, message in script:
        desk.run(at - desk.now)
        if topic == "sim/clock":
            lights_by_night = len(desk.robot.lights())
        desk.tell(topic, **message)
    desk.run(120 - desk.now)

    assert desk.acts() == [
        "arrival", "deep_work", "stale_air", "soothe", "hand_on", "hand_off", "startle",
        "build_failed", "build_passed", "unslump", "goodnight",
    ]
    assert desk.robot.moves() == [
        "awaken_sunrise", "focus_settle", "window_co2_glance", "pet_soothe_dip", "hand_yield_bow", "startle_scan",
        "build_empathy_lean", "build_victory_bow", "breathe_478_wave", "quiet_dusk_settle",
    ]
    assert desk.robot.said() == [
        "Air's getting heavy. Crack the window a little?", "What changed since it last passed?",
        "Shoulders down. Look far away. Welcome back.", "Goodnight.",
    ]
    assert max(level for _, level in desk.robot.lights()[lights_by_night:]) <= 2
    assert desk.robot.log[-1] == ("release", None)
