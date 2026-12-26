"""Every rule a clip must keep, held against clips meant to break it."""

from __future__ import annotations

import ast
import math
import random
import sys

import pai
import pytest
from conftest import ROBOT_LIMITS, ROOT, limits_named
from pai import testing
from pai.store import moves as store_moves

from helio import kinematics as k
from helio.kinematics import HOME, Clip, JointLimits, UnsafeClip, check, plan, problems


def wild_scores(count: int = 60):
    """Scores with far, fast and crowded poses, the same ones every run."""
    dice = random.Random(20261226)
    for _ in range(count):
        at, score = 0.0, []
        for _ in range(dice.randint(1, 9)):
            score.append((at, tuple(dice.uniform(-90, 90) for _ in range(5))))
            at += dice.choice((0.05, 0.3, 0.8, 2.5))
        yield score, dice.choice((40, 60, 80, 125, 250))


WILD = list(wild_scores())


@pytest.mark.parametrize("robot", ROBOT_LIMITS)
def test_wild_scores_always_become_safe_clips(robot):
    limits = limits_named(robot)
    for score, step_ms in WILD:
        clip = plan(score, limits, step_ms=step_ms)
        assert clip.frames[0] == clip.frames[-1] == HOME
        assert 1500 <= clip.duration_ms <= 10000
        assert 40 <= clip.step_ms <= 1000
        assert all(limits.allows(frame) for frame in clip.frames)
        assert max(clip.peak_deg_per_s) <= 100.0
        assert problems(clip, limits) == []


def test_wild_scores_pass_the_sdk_own_move_check():
    for score, step_ms in WILD:
        clip = plan(score, step_ms=step_ms)
        assert pai.move_counts(clip.frames) == clip.counts()


@pytest.mark.parametrize("joint", range(5), ids=k.JOINTS)
def test_no_joint_passes_the_body_own_speed(joint):
    pose = [0.0] * 5
    pose[joint] = 90.0
    back = [-each for each in pose]
    clip = plan([(0.0, HOME), (0.1, pose), (0.2, back), (0.3, pose), (0.4, HOME)])
    ceiling = k.BODY_SPEED_COUNTS[joint] * k.DEGREES_PER_COUNT
    assert clip.peak_deg_per_s[joint] <= min(100.0, 0.9 * ceiling) + 1e-6
    assert "slowed" in " ".join(clip.notes)


def test_constants_match_the_installed_sdk():
    assert k.BODY_SPEED_COUNTS == tuple(float(each) for each in store_moves.MOVE_FASTEST)
    assert k.JOINTS == tuple(pai.MOVE_JOINTS)
    assert k.BODY_REACH_COUNTS == tuple(
        dict(zip(testing.JOINT_NAMES, testing.PRODUCT_REACH))[joint] for joint in k.JOINTS
    )


def test_home_and_ranges_are_the_documented_ones():
    assert HOME == (0.0,) * 5
    assert k.STEP_MS_RANGE == (40, 1000)
    assert k.CLIP_MS_RANGE == (1500, 10000)
    assert k.MAX_DEG_PER_S == 100.0
    assert max(k.JOINT_DEG_PER_S) <= 100.0


def test_a_short_score_is_slowed_to_a_second_and_a_half():
    clip = plan([(0.0, HOME), (0.2, (2, 0, 0, 0, 0)), (0.4, HOME)])
    assert clip.duration_ms >= 1500
    assert any("shortest" in note for note in clip.notes)


def test_a_long_score_is_quickened_to_ten_seconds():
    clip = plan([(0.0, HOME), (20.0, (2, 0, 0, 0, 0)), (40.0, HOME)])
    assert clip.duration_ms == 10000
    assert any("longest" in note for note in clip.notes)


def test_a_score_too_busy_for_ten_seconds_is_made_smaller():
    pose, back = (0, 0, 20, 0, 0), (0, 0, -20, 0, 0)
    score = [(i * 0.1, pose if i % 2 else back) for i in range(1, 60)]
    clip = plan(score)
    assert any("smaller" in note for note in clip.notes)
    assert clip.farthest[2] < 19
    assert problems(clip) == []


def test_missing_ends_are_filled_with_standing():
    clip = plan([(0.0, (5, 0, 5, 5, 5))])
    assert clip.frames[0] == clip.frames[-1] == HOME
    assert "began from standing" in clip.notes and "returned to standing" in clip.notes


def test_a_first_pose_after_zero_begins_from_standing():
    clip = plan([(1.0, (0, 0, 10, 0, 0)), (2.0, HOME)])
    assert clip.frames[0] == HOME
    assert clip.duration_s == pytest.approx(2.0, abs=0.1)


def test_a_safe_score_is_left_alone():
    clip = plan([(0.0, HOME), (1.0, (5, 0, 5, 5, 5)), (2.0, HOME)])
    assert clip.notes == ()
    assert clip.duration_ms == 2000


def test_poses_are_clamped_and_said_to_be():
    limits = JointLimits((-1, -1, -1, -1, -1), (2, 2, 2, 2, 2))
    clip = plan([(0.0, HOME), (1.0, (50, -50, 50, -50, 50)), (2.0, HOME)], limits)
    assert clip.farthest == pytest.approx((2, 1, 2, 1, 2), abs=0.02)
    assert any("clamped" in note for note in clip.notes)


def test_a_slower_speed_may_be_asked_for():
    score = [(0.0, HOME), (0.6, (0, 0, 18, 0, 0)), (1.5, HOME)]
    slow = plan(score, speed_deg_per_s=10)
    assert max(slow.peak_deg_per_s) <= 10.0
    assert slow.duration_ms > plan(score).duration_ms


def test_nobody_may_ask_for_faster_than_the_body():
    clip = plan([(0.0, HOME), (0.05, (0, 0, 0, 30, 30)), (1.5, HOME)], speed_deg_per_s=5000)
    assert clip.peak_deg_per_s[3] <= 800 * k.DEGREES_PER_COUNT + 1e-6


@pytest.mark.parametrize("speed", [0, -5, 0.5, math.nan, math.inf, [50, 50]])
def test_a_senseless_speed_is_refused(speed):
    with pytest.raises(ValueError):
        plan([(0.0, HOME), (1.0, (1, 0, 0, 0, 0))], speed_deg_per_s=speed)


@pytest.mark.parametrize("step_ms", [39, 1001, 0, -80, 80.0, True, "80"])
def test_a_step_outside_the_range_is_refused(step_ms):
    with pytest.raises(ValueError):
        plan([(0.0, HOME), (1.0, (1, 0, 0, 0, 0))], step_ms=step_ms)


@pytest.mark.parametrize("step_ms", [40, 1000])
def test_the_ends_of_the_step_range_work(step_ms):
    assert problems(plan([(0.0, HOME), (1.0, (4, 0, 0, 0, 0)), (3.0, HOME)], step_ms=step_ms)) == []


@pytest.mark.parametrize(
    "score",
    [
        [],
        [(0.0, (1, 2, 3))],
        [(0.0, (1, 2, 3, 4, math.nan))],
        [(0.0, (1, 2, 3, 4, True))],
        [(0.0, "12345")],
        [(-1.0, HOME)],
        [(1.0, HOME), (1.0, HOME)],
        [(2.0, HOME), (1.0, HOME)],
        [(math.inf, HOME)],
    ],
)
def test_a_score_that_makes_no_sense_is_refused(score):
    with pytest.raises(ValueError):
        plan(score)


def test_the_spline_passes_through_every_pose():
    times, values = [0.0, 0.5, 1.7, 2.0], [0.0, 8.0, -3.0, 0.0]
    assert [k.spline(times, values, at) for at in times] == pytest.approx(values)


def test_the_spline_never_overshoots():
    dice = random.Random(7)
    for _ in range(40):
        times, values = [0.0], [0.0]
        for _ in range(6):
            times.append(times[-1] + dice.uniform(0.1, 2.0))
            values.append(dice.uniform(-30, 30))
        for i in range(len(times) - 1):
            low, high = sorted(values[i:i + 2])
            for part in range(11):
                at = times[i] + (times[i + 1] - times[i]) * part / 10
                assert low - 1e-9 <= k.spline(times, values, at) <= high + 1e-9


def test_the_spline_is_smooth_and_rests_at_both_ends():
    times, values = [0.0, 1.0, 2.0, 3.0], [0.0, 5.0, 10.0, 0.0]

    def slope(at):
        return (k.spline(times, values, at + 1e-5) - k.spline(times, values, at - 1e-5)) / 2e-5

    assert abs(slope(1e-4)) < 0.05 and abs(slope(3.0 - 1e-4)) < 0.05
    assert slope(1.0 - 1e-3) == pytest.approx(slope(1.0 + 1e-3), abs=0.1)
    assert slope(1.0) == pytest.approx(5.0, abs=0.01)  # the Catmull-Rom slope through the middle


def test_limits_follow_a_live_message_and_reverse_the_head_pitch():
    limits = JointLimits.from_body_limits(testing.LIMITS_WITH_REACH)
    pitch = next(each for each in testing.LIMITS_WITH_REACH["joints"] if each["name"] == "head_pitch")
    assert limits.source == "body/limits"
    assert limits.high[0] == pytest.approx((pitch["home"] - pitch["min"]) * k.DEGREES_PER_COUNT)
    assert limits.low[0] == pytest.approx((pitch["home"] - pitch["max"]) * k.DEGREES_PER_COUNT)


def test_a_robot_that_names_no_reach_still_gets_the_body_own():
    limits = JointLimits.from_body_limits(testing.LIMITS)
    assert limits.high[2] == pytest.approx(250 * k.DEGREES_PER_COUNT)


@pytest.mark.parametrize(
    "message",
    [None, 7, "limits", {}, {"joints": None}, {"joints": []}, {"joints": [None, {"name": "elbow"}]},
     {"joints": [{"name": "elbow", "min": 9, "max": 1, "home": 5}]},
     {"joints": [{"name": "elbow", "min": "1", "max": 9, "home": 5}]}],
)
def test_nonsense_limits_fall_back_to_the_conservative_ones(message):
    assert JointLimits.from_body_limits(message) == JointLimits.conservative()


NOT_NUMBERS = (math.inf, -math.inf, math.nan, 1e999, 10**400, -(10**400), {"bad": 1}, [[1]], "9", True, None)


@pytest.mark.parametrize("value", NOT_NUMBERS, ids=lambda value: str(value)[:12])
@pytest.mark.parametrize("part", ["min", "max", "home"])
def test_a_joint_with_a_number_out_of_this_world_keeps_the_conservative_limits(part, value):
    joint = {"name": "elbow", "min": 1000, "max": 3000, "home": 2000, part: value}
    assert JointLimits.from_body_limits({"joints": [joint]}) == JointLimits.conservative()


@pytest.mark.parametrize("value", NOT_NUMBERS, ids=lambda value: str(value)[:12])
@pytest.mark.parametrize("side", ["low", "high"])
def test_a_reach_out_of_this_world_becomes_the_body_own(side, value):
    joint = {"name": "elbow", "min": 1000, "max": 3000, "home": 2000, "reach": {"low": 90, "high": 90, side: value}}
    limits = JointLimits.from_body_limits({"joints": [joint]})
    assert limits.high[4] == -limits.low[4] == pytest.approx(350 * k.DEGREES_PER_COUNT)


@pytest.mark.parametrize("name", [{"bad": 1}, ["elbow"], [["elbow"]], 7, None, math.nan, True])
def test_a_joint_whose_name_is_not_a_name_is_skipped(name):
    elbow = {"name": "elbow", "min": 1900, "max": 2100, "home": 2000}
    limits = JointLimits.from_body_limits({"joints": [{**elbow, "name": name, "max": 9}, elbow, {7: 1}, []]})
    assert limits == JointLimits.from_body_limits({"joints": [elbow]})
    assert limits.high[4] == pytest.approx(100 * k.DEGREES_PER_COUNT)


@pytest.mark.parametrize("value", NOT_NUMBERS, ids=lambda value: str(value)[:12])
def test_numbers_out_of_this_world_are_refused_as_value_errors(value):
    for make in (
        lambda: JointLimits((-1, -1, -1, -1, value), (1,) * 5),
        lambda: plan([(0.0, HOME), (1.0, (0, 0, 0, 0, value))]),
        lambda: plan([(value, HOME), (1.0, HOME)]),
        lambda: plan([(0.0, HOME), (1.0, HOME)], speed_deg_per_s=[value] * 5),
    ):
        with pytest.raises(ValueError):
            make()
    assert problems(Clip((HOME, (0, 0, 0, 0, value), HOME), 800))


def test_conservative_limits_are_inside_the_body_reach():
    limits = JointLimits.conservative()
    for high, counts in zip(limits.high, k.BODY_REACH_COUNTS):
        assert high == pytest.approx(0.9 * counts * k.DEGREES_PER_COUNT)


@pytest.mark.parametrize("low, high", [((1,) * 5, (2,) * 5), ((-1,) * 4, (1,) * 4), ((-math.inf,) * 5, (1,) * 5)])
def test_limits_that_exclude_standing_are_refused(low, high):
    with pytest.raises(ValueError):
        JointLimits(low, high)


STILL = [HOME] * 20


@pytest.mark.parametrize(
    "clip, word",
    [
        (Clip((HOME,), 80), "two frames"),
        (Clip(((1.0, 0, 0, 0, 0), *STILL), 80), "first and last"),
        (Clip((*STILL, (0, 0, 0, 0, 1.0)), 80), "first and last"),
        (Clip(tuple(STILL), 40), "lasts 760 ms"),
        (Clip(tuple(STILL), 1000), "lasts 19000 ms"),
        (Clip(tuple(STILL), 20), "step_ms"),
        (Clip((*STILL, (0, 0, 80.0, 0, 0), HOME), 80), "outside"),
        (Clip((*STILL, (0, 0, 15.0, 0, 0), HOME), 80), "faster than"),
        (Clip((*STILL, (0, 0, 0)), 80), "five numbers"),
    ],
)
def test_check_names_the_broken_rule(clip, word):
    assert any(word in each for each in problems(clip))
    with pytest.raises(UnsafeClip, match=word):
        check(clip)


@pytest.mark.parametrize("pose", [(0, 0, 0, 0, 0), (3.3, -2.2, 15.5, -7.7, 9.9), (-0.04, 0.04, 0.05, -0.05, 0.1)])
def test_counts_round_as_the_sdk_rounds(pose):
    sent = pai.move_counts([HOME, *[pose] * 1, HOME])
    assert sent[1] == k.to_counts(pose)


def test_the_planner_needs_only_the_standard_library():
    tree = ast.parse((ROOT / "helio" / "kinematics.py").read_text(encoding="utf-8"))
    used = {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    used |= {each.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for each in node.names}
    assert used <= set(sys.stdlib_module_names)
