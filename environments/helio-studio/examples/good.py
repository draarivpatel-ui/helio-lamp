"""Helio in one file, joined from helio/ by scripts/bundle.py. Edit helio/ and join it again."""

from __future__ import annotations

import logging
import math
import os
import queue
import re
import signal
import sys
import threading
import time
from bisect import bisect_right
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from enum import IntEnum
from types import MappingProxyType
from typing import Any

import pai


# -------------------- helio/kinematics.py --------------------

# The order of the numbers in a frame, the same as pai.MOVE_JOINTS.
JOINTS = ("head_pitch", "head_roll", "base_yaw", "shoulder", "elbow")
HOME = (0.0, 0.0, 0.0, 0.0, 0.0)

STEP_MS_RANGE = (40, 1000)
CLIP_MS_RANGE = (1500, 10000)
DEFAULT_STEP_MS = 80

# One encoder count, and which way each joint's degrees run against its counts. Only the head's
# pitch is reversed: up is positive degrees and fewer counts.
DEGREES_PER_COUNT = 360.0 / 4096.0
COUNT_SIGN = (-1, 1, 1, 1, 1)

# How far the body takes any clip, in counts each side of standing, in frame order. The body
# refuses a clip that goes further, so this holds even where body/limits says nothing of reach.
BODY_REACH_COUNTS = (200, 200, 250, 350, 350)
# The fastest the body accepts each joint, in counts a second. In degrees: 79, 114, 88, 70, 70.
BODY_SPEED_COUNTS = (900.0, 1300.0, 1000.0, 800.0, 800.0)

MAX_DEG_PER_S = 100.0
SPEED_MARGIN = 0.9
# What Helio plans to: 90 percent of the body's own ceiling, and never past 100 degrees a second.
JOINT_DEG_PER_S = tuple(
    min(MAX_DEG_PER_S, counts * DEGREES_PER_COUNT * SPEED_MARGIN) for counts in BODY_SPEED_COUNTS
)

_EPSILON = 1e-6

Pose = Sequence[float]


def is_number(value: Any) -> bool:
    """Whether a value from outside is a real, finite number. JSON may hold 1e999, NaN or a vast integer."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # a whole number too large for a float
        return False


class UnsafeClip(ValueError):
    """A clip that breaks one of the body's rules, or poses no safe clip can be made from."""


@dataclass(frozen=True)
class JointLimits:
    """The least and most degrees each joint may be taken to, from the standing pose."""

    low: tuple[float, ...]
    high: tuple[float, ...]
    source: str = "conservative"

    def __post_init__(self) -> None:
        if len(self.low) != len(JOINTS) or len(self.high) != len(JOINTS):
            raise ValueError("limits need five lows and five highs")
        for joint, low, high in zip(JOINTS, self.low, self.high):
            if not (is_number(low) and is_number(high) and low <= 0.0 <= high):
                raise ValueError(f"{joint}: a joint's limits run from 0 or less to 0 or more")

    @classmethod
    def conservative(cls, share: float = 0.9) -> JointLimits:
        """Limits for planning with no robot connected: a share of the body's own reach."""
        if not 0.0 < share <= 1.0:
            raise ValueError("share is above 0 and at most 1")
        reach = tuple(counts * DEGREES_PER_COUNT * share for counts in BODY_REACH_COUNTS)
        return cls(tuple(-value for value in reach), reach, "conservative")

    @classmethod
    def from_body_limits(cls, message: Any) -> JointLimits:
        """Limits from a live ``body/limits`` message, in counts, as degrees from standing.

        A joint is held to the tightest of three things: its least and most count, the ``reach``
        this robot says a move may use, and, where it says none, the body's own standard reach.
        A joint that is missing or makes no sense keeps the conservative limits.
        """
        fallback = cls.conservative()
        joints = message.get("joints") if isinstance(message, Mapping) else None
        if not isinstance(joints, (list, tuple)):
            return fallback
        said = {
            each["name"]: each for each in joints if isinstance(each, Mapping) and isinstance(each.get("name"), str)
        }
        lows, highs, live = [], [], False
        for index, joint in enumerate(JOINTS):
            window = _count_window(said.get(joint), BODY_REACH_COUNTS[index])
            if window is None:
                lows.append(fallback.low[index])
                highs.append(fallback.high[index])
                continue
            live = True
            ends = sorted(count * COUNT_SIGN[index] * DEGREES_PER_COUNT for count in window)
            lows.append(min(0.0, ends[0]))
            highs.append(max(0.0, ends[1]))
        return cls(tuple(lows), tuple(highs), "body/limits" if live else "conservative")

    def clamp(self, pose: Pose) -> tuple[float, ...]:
        """The nearest pose inside the limits."""
        values = _pose(pose)
        return tuple(max(low, min(high, value)) for value, low, high in zip(values, self.low, self.high))

    def allows(self, pose: Pose, tolerance: float = 1e-3) -> bool:
        return all(
            low - tolerance <= value <= high + tolerance
            for value, low, high in zip(_pose(pose), self.low, self.high)
        )


@dataclass(frozen=True)
class Clip:
    """Frames ready for pai.move, and what the planner changed to make them safe."""

    frames: tuple[tuple[float, ...], ...]
    step_ms: int
    notes: tuple[str, ...] = field(default=())

    @property
    def duration_ms(self) -> int:
        return (len(self.frames) - 1) * self.step_ms

    @property
    def duration_s(self) -> float:
        return self.duration_ms / 1000.0

    @property
    def peak_deg_per_s(self) -> tuple[float, ...]:
        """The fastest each joint is asked to turn between two neighbouring frames."""
        return peak_speeds(self.frames, self.step_ms)

    @property
    def farthest(self) -> tuple[float, ...]:
        """The most degrees from standing each joint is taken, either way."""
        return tuple(max(abs(frame[joint]) for frame in self.frames) for joint in range(len(JOINTS)))

    def counts(self) -> list[list[int]]:
        """The frames in encoder counts, as a skill's moves/NAME.json keeps them."""
        return [to_counts(frame) for frame in self.frames]


def plan(
    keyframes: Iterable[tuple[float, Pose]],
    limits: JointLimits | None = None,
    *,
    step_ms: int = DEFAULT_STEP_MS,
    speed_deg_per_s: float | Sequence[float] | None = None,
) -> Clip:
    """A safe clip through ``keyframes``: (seconds, five degrees) pairs, times increasing.

    Poses are clamped to ``limits``. The path between them is a cubic Hermite spline that never
    overshoots a pose, so a path through safe poses is safe all the way along. If a joint would
    turn too fast the clip is slowed down. If slowing it would pass ten seconds, the whole
    gesture is made smaller instead. The ends are always standing.
    """
    limits = limits or JointLimits.conservative()
    allowed = _ceilings(speed_deg_per_s)
    # Half a percent under, so rounding the finished frames can never carry one over.
    ceilings = tuple(value * 0.995 for value in allowed)
    _check_step(step_ms)
    times, poses = _read_keyframes(keyframes)
    notes: list[str] = []

    clamped = [limits.clamp(pose) for pose in poses]
    if clamped != poses:
        notes.append(f"poses clamped to {limits.source} limits")
    poses = clamped
    if times[0] > 0.0 and poses[0] != HOME:
        times.insert(0, 0.0)
        poses.insert(0, HOME)
    if poses[0] != HOME:
        poses.insert(0, HOME)
        times = [0.0, *(at + 0.4 for at in times)]
        notes.append("began from standing")
    if poses[-1] != HOME:
        poses.append(HOME)
        times.append(times[-1] + 0.8)
        notes.append("returned to standing")
    if len(poses) < 2:
        raise UnsafeClip("a clip needs at least two poses")
    start = times[0]
    times = [at - start for at in times]

    # The shortest and longest clips the body takes that are a whole number of steps.
    fewest = math.ceil(CLIP_MS_RANGE[0] / step_ms)
    most = math.floor(CLIP_MS_RANGE[1] / step_ms)
    asked = max(1, math.ceil(times[-1] * 1000.0 / step_ms - _EPSILON))
    steps = max(fewest, min(most, asked))
    if asked < fewest:
        notes.append("slowed to 1.5 s, the shortest clip")
    elif asked > most:
        notes.append("quickened to 10 s, the longest clip")

    frames = _sample(times, poses, steps)
    ratio = _speed_ratio(frames, step_ms, ceilings)
    slowed = False
    while ratio > 1.0 + _EPSILON and steps < most:
        steps = min(most, max(steps + 1, math.ceil(steps * ratio)))
        frames = _sample(times, poses, steps)
        ratio = _speed_ratio(frames, step_ms, ceilings)
        slowed = True
    if slowed:
        notes.append("slowed to keep every joint under its speed limit")
    if ratio > 1.0 + _EPSILON:
        poses = [tuple(value / ratio for value in pose) for pose in poses]
        frames = _sample(times, poses, steps)
        while _speed_ratio(frames, step_ms, ceilings) > 1.0 + _EPSILON:
            frames = [tuple(value * 0.98 for value in frame) for frame in frames]
        notes.append("made smaller to keep every joint under its speed limit")

    frames = [limits.clamp(tuple(round(value, 4) + 0.0 for value in frame)) for frame in frames]
    frames[0] = frames[-1] = HOME
    clip = Clip(tuple(frames), step_ms, tuple(notes))
    check(clip, limits, speed_deg_per_s=allowed)
    return clip


def problems(
    clip: Clip,
    limits: JointLimits | None = None,
    *,
    speed_deg_per_s: float | Sequence[float] | None = None,
) -> list[str]:
    """Every rule ``clip`` breaks, in plain words. An empty list means it is safe to send."""
    found: list[str] = []
    ceilings = _ceilings(speed_deg_per_s)
    try:
        frames = [_pose(frame) for frame in clip.frames]
    except (TypeError, ValueError) as error:
        return [str(error)]
    if len(frames) < 2:
        return ["a clip needs at least two frames"]
    try:
        _check_step(clip.step_ms)
    except ValueError as error:
        return [str(error)]
    if frames[0] != HOME or frames[-1] != HOME:
        found.append("the first and last frames must be [0, 0, 0, 0, 0]")
    lasts = (len(frames) - 1) * clip.step_ms
    if not CLIP_MS_RANGE[0] <= lasts <= CLIP_MS_RANGE[1]:
        found.append(f"it lasts {lasts} ms, not {CLIP_MS_RANGE[0]} to {CLIP_MS_RANGE[1]}")
    limits = limits or JointLimits.conservative()
    for joint, name in enumerate(JOINTS):
        for index, frame in enumerate(frames):
            if not limits.low[joint] - 1e-3 <= frame[joint] <= limits.high[joint] + 1e-3:
                found.append(
                    f"frame {index} takes {name} to {frame[joint]:.1f} degrees, outside "
                    f"{limits.low[joint]:.1f} to {limits.high[joint]:.1f}"
                )
                break
    for name, speed, ceiling in zip(JOINTS, peak_speeds(frames, clip.step_ms), ceilings):
        if speed > ceiling + _EPSILON:
            found.append(f"{name} turns at {speed:.0f} degrees a second, faster than {ceiling:.0f}")
    return found


def check(
    clip: Clip,
    limits: JointLimits | None = None,
    *,
    speed_deg_per_s: float | Sequence[float] | None = None,
) -> Clip:
    """``clip`` itself when it is safe. UnsafeClip, naming every broken rule, when it is not."""
    found = problems(clip, limits, speed_deg_per_s=speed_deg_per_s)
    if found:
        raise UnsafeClip("; ".join(found))
    return clip


def peak_speeds(frames: Sequence[Pose], step_ms: int) -> tuple[float, ...]:
    """The fastest each joint turns between neighbouring frames, in degrees a second."""
    step_s = step_ms / 1000.0
    return tuple(
        max((abs(after[joint] - before[joint]) / step_s for before, after in zip(frames, frames[1:])), default=0.0)
        for joint in range(len(JOINTS))
    )


def to_counts(pose: Pose) -> list[int]:
    """A pose in whole encoder counts from standing, rounded as pai.move_counts rounds."""
    return [
        math.floor(value * sign / DEGREES_PER_COUNT + 0.5) for value, sign in zip(_pose(pose), COUNT_SIGN)
    ]


def spline(times: Sequence[float], values: Sequence[float], at: float) -> float:
    """One joint's angle at a time, on a cubic Hermite spline through (time, value) points.

    Slopes start as Catmull-Rom slopes for uneven times. They are flattened at every turning
    point and at both ends, then limited (Fritsch and Carlson) so the curve cannot overshoot.
    """
    return _hermite(times, values, _slopes(times, values), at)


def _slopes(times: Sequence[float], values: Sequence[float]) -> list[float]:
    count = len(times)
    slopes = [0.0] * count
    if count < 3:
        return slopes
    gaps = [times[i + 1] - times[i] for i in range(count - 1)]
    chords = [(values[i + 1] - values[i]) / gaps[i] for i in range(count - 1)]
    for i in range(1, count - 1):
        if chords[i - 1] * chords[i] <= 0.0:
            continue  # a turning point, or a hold: the joint comes to rest there
        slopes[i] = (chords[i - 1] * gaps[i] + chords[i] * gaps[i - 1]) / (gaps[i - 1] + gaps[i])
    for i, chord in enumerate(chords):
        if chord == 0.0:
            slopes[i] = slopes[i + 1] = 0.0
            continue
        size = math.hypot(slopes[i] / chord, slopes[i + 1] / chord)
        if size > 3.0:
            slopes[i] *= 3.0 / size
            slopes[i + 1] *= 3.0 / size
    return slopes


def _hermite(times: Sequence[float], values: Sequence[float], slopes: Sequence[float], at: float) -> float:
    if at <= times[0]:
        return values[0]
    if at >= times[-1]:
        return values[-1]
    i = bisect_right(times, at) - 1
    gap = times[i + 1] - times[i]
    s = (at - times[i]) / gap
    s2, s3 = s * s, s * s * s
    value = (
        (2 * s3 - 3 * s2 + 1) * values[i]
        + (s3 - 2 * s2 + s) * gap * slopes[i]
        + (-2 * s3 + 3 * s2) * values[i + 1]
        + (s3 - s2) * gap * slopes[i + 1]
    )
    low, high = sorted((values[i], values[i + 1]))
    return max(low, min(high, value))  # rounding noise only: the slopes already keep it inside


def _sample(times: Sequence[float], poses: Sequence[Pose], steps: int) -> list[tuple[float, ...]]:
    total = times[-1]
    columns = []
    for joint in range(len(JOINTS)):
        values = [pose[joint] for pose in poses]
        slopes = _slopes(times, values)
        columns.append([_hermite(times, values, slopes, total * i / steps) for i in range(steps + 1)])
    return [tuple(column[i] for column in columns) for i in range(steps + 1)]


def _speed_ratio(frames: Sequence[Pose], step_ms: int, ceilings: Sequence[float]) -> float:
    """How far over its ceiling the fastest joint is: 1 or less means every joint is within."""
    return max(speed / ceiling for speed, ceiling in zip(peak_speeds(frames, step_ms), ceilings))


def _ceilings(speed: float | Sequence[float] | None) -> tuple[float, ...]:
    if speed is None:
        return JOINT_DEG_PER_S
    values = [speed] * len(JOINTS) if isinstance(speed, (int, float)) else list(speed)
    if len(values) != len(JOINTS) or not all(is_number(value) and value >= 1.0 for value in values):
        raise ValueError("a speed limit is one number, or five, of 1 degree a second or more")
    # A caller may ask for slower. Nobody may ask for faster than the body takes, or than 100.
    most = [min(MAX_DEG_PER_S, counts * DEGREES_PER_COUNT) for counts in BODY_SPEED_COUNTS]
    return tuple(min(value, ceiling) for value, ceiling in zip(values, most))


def _check_step(step_ms: Any) -> None:
    if isinstance(step_ms, bool) or not isinstance(step_ms, int):
        raise ValueError("step_ms is a whole number of milliseconds")
    if not STEP_MS_RANGE[0] <= step_ms <= STEP_MS_RANGE[1]:
        raise ValueError(f"step_ms {step_ms} is not {STEP_MS_RANGE[0]} to {STEP_MS_RANGE[1]}")


def _pose(pose: Any) -> tuple[float, ...]:
    if isinstance(pose, (str, bytes, Mapping)):
        raise ValueError("a pose is five numbers of degrees")
    values = tuple(pose)
    if len(values) != len(JOINTS):
        raise ValueError(f"a pose is five numbers of degrees, not {len(values)}")
    for name, value in zip(JOINTS, values):
        if not is_number(value):
            raise ValueError(f"{name} is {value!r}, not a number of degrees")
    return tuple(float(value) + 0.0 for value in values)


def _read_keyframes(keyframes: Iterable[tuple[float, Pose]]) -> tuple[list[float], list[tuple[float, ...]]]:
    times: list[float] = []
    poses: list[tuple[float, ...]] = []
    for at, pose in keyframes:
        if not is_number(at) or at < 0:
            raise ValueError(f"a pose's time is 0 or more seconds, not {at!r}")
        if times and at <= times[-1]:
            raise ValueError(f"pose times must increase: {at} comes after {times[-1]}")
        times.append(float(at))
        poses.append(_pose(pose))
    if not poses:
        raise ValueError("a clip needs at least one pose")
    return times, poses


def _count_window(joint: Any, standard: int) -> tuple[float, float] | None:
    """How far a joint may go, in counts from standing, toward fewer and toward more."""
    if not isinstance(joint, Mapping):
        return None
    zero = joint.get("home") if joint.get("home") is not None else joint.get("stand")
    least, most = joint.get("min"), joint.get("max")
    if not all(is_number(value) for value in (zero, least, most)):
        return None
    if not least <= zero <= most:
        return None
    low, high = least - zero, most - zero
    reach = joint.get("reach")
    fewer, more = (reach.get("low"), reach.get("high")) if isinstance(reach, Mapping) else (None, None)
    if not all(is_number(value) and value >= 0 for value in (fewer, more)):
        fewer = more = standard
    return max(low, -fewer), min(high, more)


# -------------------- helio/choreography.py --------------------

# The body remembers at most 64 move names until it restarts. Helio only ever uses these.
MOST_MOVE_NAMES = 16

Score = tuple[tuple[float, tuple[float, float, float, float, float]], ...]

MOVE_SCORES: Mapping[str, Score] = MappingProxyType({
    # Presence arrives: fold in a little, rise like first light, look around, rest.
    "awaken_sunrise": (
        (0.0, HOME),
        (0.7, (-4.0, 0.0, 0.0, 9.0, -11.0)),
        (1.9, (9.0, 0.0, 0.0, -9.0, 15.0)),
        (2.5, (8.0, 3.0, 8.0, -7.0, 12.0)),
        (3.1, (6.0, -2.0, -6.0, -4.0, 8.0)),
        (3.9, HOME),
    ),
    # Deep work: one slow lean toward the page, then stillness.
    "focus_settle": (
        (0.0, HOME),
        (1.1, (-3.0, 0.0, 4.0, 11.0, -6.0)),
        (1.7, (-3.0, 0.0, 4.0, 11.0, -6.0)),
        (2.8, HOME),
    ),
    # Stale air: turn to the window, wilt while looking at it, come back.
    "window_co2_glance": (
        (0.0, HOME),
        (0.9, (6.0, 0.0, -18.0, -3.0, 5.0)),
        (1.6, (6.0, 0.0, -18.0, -3.0, 5.0)),
        (2.5, (-7.0, -4.0, -17.0, 9.0, -13.0)),
        (3.0, (-7.0, -4.0, -17.0, 9.0, -13.0)),
        (4.0, HOME),
    ),
    # A sudden sound: pull back, check one side, check the other, relax.
    "startle_scan": (
        (0.0, HOME),
        (0.35, (6.0, 0.0, 0.0, -11.0, 7.0)),
        (0.8, (7.0, 2.0, 15.0, -9.0, 8.0)),
        (1.35, (7.0, 2.0, 15.0, -9.0, 8.0)),
        (2.0, (7.0, -2.0, -14.0, -8.0, 8.0)),
        (2.4, (7.0, -2.0, -14.0, -8.0, 8.0)),
        (3.2, HOME),
    ),
    # A pet: sink under the hand, then nuzzle side to side.
    "pet_soothe_dip": (
        (0.0, HOME),
        (0.8, (-5.0, 5.0, 3.0, 10.0, -14.0)),
        (1.4, (-4.0, -5.0, -4.0, 10.0, -13.0)),
        (2.0, (-5.0, 5.0, 4.0, 9.0, -13.0)),
        (3.0, HOME),
    ),
    # A hand moved the lamp and let go: a small bow that says, your call.
    "hand_yield_bow": (
        (0.0, HOME),
        (0.8, (-6.0, 0.0, 0.0, 12.0, -12.0)),
        (1.2, (-6.0, 0.0, 0.0, 12.0, -12.0)),
        (2.0, HOME),
    ),
    # The build passed: two springy lifts, then a proper bow.
    "build_victory_bow": (
        (0.0, HOME),
        (0.5, (8.0, 4.0, 8.0, -7.0, 13.0)),
        (0.9, (2.0, 0.0, 0.0, 2.0, 2.0)),
        (1.4, (8.0, -4.0, -8.0, -7.0, 13.0)),
        (1.9, (2.0, 0.0, 0.0, 2.0, 0.0)),
        (2.6, (-8.0, 0.0, 0.0, 17.0, -17.0)),
        (3.0, (-8.0, 0.0, 0.0, 17.0, -17.0)),
        (3.9, HOME),
    ),
    # The build failed: come closer, tilt, stay a moment. No drama.
    "build_empathy_lean": (
        (0.0, HOME),
        (1.2, (-3.0, 7.0, -9.0, 13.0, -9.0)),
        (2.2, (-3.0, 7.0, -9.0, 13.0, -9.0)),
        (3.4, HOME),
    ),
    # One breath in the 4:7:8 ratio at half pace: in 2 s, hold 3.5 s, out 4 s.
    "breathe_478_wave": (
        (0.0, HOME),
        (2.0, (9.0, 0.0, 0.0, -8.0, 16.0)),
        (5.5, (9.0, 0.0, 0.0, -8.0, 16.0)),
        (9.5, HOME),
    ),
    # Goodnight: look around once, lower slowly, rest.
    "quiet_dusk_settle": (
        (0.0, HOME),
        (1.3, (2.0, 0.0, -6.0, 2.0, 0.0)),
        (3.2, (-7.0, 0.0, 0.0, 14.0, -18.0)),
        (4.2, (-7.0, 0.0, 0.0, 14.0, -18.0)),
        (6.2, HOME),
    ),
})

MOVE_NAMES = tuple(MOVE_SCORES)
QUIET_SIZE = 0.6


def build(name: str, limits: JointLimits | None = None, *, size: float = 1.0) -> Clip:
    """One named move, planned inside ``limits``. ``size`` under 1 plays the same shape smaller."""
    if name not in MOVE_SCORES:
        raise KeyError(f"Helio has no move called {name!r}. It has {', '.join(MOVE_NAMES)}")
    if not 0.0 < size <= 1.0:
        raise ValueError("size is above 0 and at most 1")
    score = [(at, tuple(value * size for value in pose)) for at, pose in MOVE_SCORES[name]]
    return plan(score, limits)


def library(limits: JointLimits | None = None, *, size: float = 1.0) -> dict[str, Clip]:
    """Every move, planned for one robot's limits. Do this once at start, not in the loop."""
    return {name: build(name, limits, size=size) for name in MOVE_NAMES}


# -------------------- helio/light_grammar.py --------------------

COLOURS = ("yellow", "red", "green", "blue", "cyan", "purple", "orange", "pink", "white", "warm")
DIMMEST, BRIGHTEST = 1, 5

QUIET_FROM = 22 * 60
QUIET_UNTIL = 7 * 60
QUIET_LEVEL = 2

# The ring is asked again at most this often, so a score never floods the robot's bus.
LEAST_STEP_S = 0.25


@dataclass(frozen=True)
class Light:
    colour: str
    level: int

    def __post_init__(self) -> None:
        if self.colour not in COLOURS:
            raise ValueError(f"{self.colour!r} is not a colour the ring shows: {', '.join(COLOURS)}")
        if isinstance(self.level, bool) or not isinstance(self.level, int):
            raise ValueError("a light's level is a whole number")
        if not DIMMEST <= self.level <= BRIGHTEST:
            raise ValueError(f"a light's level is {DIMMEST} to {BRIGHTEST}, not {self.level}")


@dataclass(frozen=True)
class LightScore:
    """Lights at times, in seconds from the start, and how long the whole score lasts."""

    name: str
    steps: tuple[tuple[float, Light], ...]
    lasts_s: float

    def __post_init__(self) -> None:
        times = [at for at, _ in self.steps]
        if not times or times[0] != 0.0:
            raise ValueError(f"{self.name}: a score starts at 0")
        if any(after - before < LEAST_STEP_S for before, after in zip(times, times[1:])):
            raise ValueError(f"{self.name}: steps are at least {LEAST_STEP_S} s apart")
        if self.lasts_s <= times[-1]:
            raise ValueError(f"{self.name}: a score lasts past its last step")

    def at(self, elapsed_s: float) -> Light:
        """The light to show this long after the score began."""
        shown = self.steps[0][1]
        for at, light in self.steps:
            if at > elapsed_s + 1e-9:
                break
            shown = light
        return shown


def _score(name: str, colour: str, lasts_s: float, *levels: tuple[float, int]) -> LightScore:
    return LightScore(name, tuple((at, Light(colour, level)) for at, level in levels), lasts_s)


LIGHT_SCORES: Mapping[str, LightScore] = MappingProxyType({
    score.name: score
    for score in (
        # Someone came: first light, then day.
        _score("sunrise", "warm", 4.5, (0.0, 1), (0.9, 2), (1.9, 3), (3.4, 2)),
        # Deep work: one clean steady white.
        _score("focus", "white", 3.0, (0.0, 1), (0.8, 2), (1.6, 3), (2.4, 2)),
        # Stale air: a cyan tide that comes in, goes out, comes in.
        _score("tide", "cyan", 6.0, (0.0, 1), (0.8, 2), (1.6, 3), (2.6, 2), (3.4, 1), (4.2, 2), (5.0, 3)),
        # A sudden sound: eyes open, then nothing to worry about.
        _score("startle", "yellow", 3.0, (0.0, 3), (1.2, 2), (2.2, 1)),
        # A pet: a slow pink purr.
        _score("purr", "pink", 3.6, (0.0, 2), (0.8, 3), (1.6, 2), (2.4, 3), (3.0, 2)),
        # A hand on the lamp: as low as it goes, and still.
        _score("yield", "warm", 1.0, (0.0, 1)),
        _score("released", "warm", 2.2, (0.0, 1), (1.2, 2)),
        # The build passed: bright, twice.
        _score("victory", "green", 4.5, (0.0, 3), (0.9, 4), (1.4, 3), (1.9, 4), (3.2, 3)),
        # The build failed: red long enough to be read, then softened.
        LightScore("empathy", ((0.0, Light("red", 2)), (2.2, Light("orange", 2))), 5.0),
        # A 4:7:8 breath at half pace: in over 2 s, hold 3.5 s, out over 4 s.
        _score("breath", "blue", 9.5, (0.0, 1), (0.6, 2), (1.2, 3), (2.0, 4), (5.5, 3), (6.8, 2), (8.1, 1)),
        # An answer to a question.
        _score("reply", "purple", 3.0, (0.0, 2)),
        # Goodnight: down one step at a time.
        _score("dusk", "warm", 7.0, (0.0, 2), (3.0, 1)),
    )
})


def minutes(clock: object) -> int | None:
    """Minutes past midnight for a "HH:MM" clock reading, or None when it is not one."""
    if not isinstance(clock, str) or not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", clock):
        return None
    hours, mins = clock.split(":")
    return int(hours) * 60 + int(mins)


def is_quiet(minute_of_day: int) -> bool:
    """Whether it is quiet hours: 22:00 up to, not including, 07:00."""
    minute = minute_of_day % (24 * 60)
    return minute >= QUIET_FROM or minute < QUIET_UNTIL


def quiet_cap(light: Light, quiet: bool) -> Light:
    """The same colour, no brighter than quiet hours allow."""
    return Light(light.colour, QUIET_LEVEL) if quiet and light.level > QUIET_LEVEL else light


def pulse(colour: str, now: float, *, low: int = 1, high: int = 2, period_s: float = 4.0) -> Light:
    """A slow two-step heartbeat for something still under way."""
    return Light(colour, high if (now % period_s) < period_s / 2 else low)


# -------------------- helio/voice_policy.py --------------------

MOST_WORDS = 8
MOST_WHISPER_WORDS = 4


@dataclass(frozen=True)
class Line:
    """A line by day, and its whisper. ``whisper=None`` means the light says it at night."""

    text: str
    whisper: str | None = None

    def __post_init__(self) -> None:
        if not 1 <= words(self.text) <= MOST_WORDS:
            raise ValueError(f"a line is 1 to {MOST_WORDS} words: {self.text!r}")
        if self.whisper is not None and not 1 <= words(self.whisper) <= MOST_WHISPER_WORDS:
            raise ValueError(f"a whisper is 1 to {MOST_WHISPER_WORDS} words: {self.whisper!r}")


def words(text: str) -> int:
    return len(text.split())


LINES: Mapping[str, Line] = MappingProxyType({
    "air": Line("Air's getting heavy. Crack the window a little?"),
    "build_question": Line("What changed since it last passed?", "What changed last?"),
    "stretch": Line("Shoulders down. Look far away. Welcome back."),
    "goodnight": Line("Goodnight. The studio can wait.", "Goodnight."),
})


@dataclass
class VoicePolicy:
    """Decides whether a line may be said now. Answers to a person skip the budget."""

    gap_s: float = 20.0
    most_an_hour: int = 6

    def __post_init__(self) -> None:
        self._spoken: deque[float] = deque()

    def choose(self, line: Line, now: float, *, quiet: bool, held: bool, reply: bool = False) -> str | None:
        """The words to say, or None to stay quiet. Words returned count against the budget."""
        if held:
            return None
        text = line.whisper if quiet else line.text
        if text is None:
            return None
        if not reply:
            if not self.ready(now):
                return None
            self._spoken.append(now)
        return text

    def ready(self, now: float) -> bool:
        """Whether the budget has room for a line nobody asked for."""
        while self._spoken and now - self._spoken[0] >= 3600.0:
            self._spoken.popleft()
        if self._spoken and now - self._spoken[-1] < self.gap_s:
            return False
        return len(self._spoken) < self.most_an_hour


def most_words(quiet: bool) -> int:
    return MOST_WHISPER_WORDS if quiet else MOST_WORDS


def fit(text: str, whisper: str | None, quiet: bool) -> str | None:
    """The last gate before speech: ``text`` if it is short enough for this hour, else its whisper."""
    return text if words(text) <= most_words(quiet) else whisper


def status_line(co2_ppm: int | None, air_high: bool, build: str | None) -> Line:
    """One honest sentence or two about the air and the build, from what was last read."""
    air = "Air unknown." if co2_ppm is None else "Air is stale." if air_high else "Air is good."
    work = {
        "passed": "Build passed.",
        "failed": "Build failed.",
        "running": "Build is running.",
    }.get(build or "", "No build yet.")
    if build == "failed":
        whisper = "Build failed."
    elif air_high:
        whisper = "Stale air."
    else:
        whisper = "No news yet." if co2_ppm is None and build is None else "All calm."
    return Line(f"{air} {work}", whisper)


def tidy_question(text: object, fallback: str) -> str:
    """A model's question, kept only if it is one short question. Otherwise the written one."""
    if not isinstance(text, str):
        return fallback
    said = " ".join(text.split()).strip("\"'")
    short = 1 <= words(said) <= MOST_WORDS
    single = said.endswith("?") and not any(mark in said[:-1] for mark in "?!.")
    return said if short and single and said.isprintable() else fallback


# -------------------- helio/sensor_fusion.py --------------------

class Tier(IntEnum):
    HAND = 0
    REFLEX = 1
    AIR = 2
    WORK = 3
    POSTURE = 4
    AMBIENT = 5


@dataclass(frozen=True)
class Act:
    """One performance: a move, a light score and, last and only sometimes, a line."""

    name: str
    tier: Tier
    light: str
    move: str | None = None
    line: Line | None = None
    reply: bool = False
    think: bool = False
    good_for_s: float = 30.0


@dataclass(frozen=True)
class Config:
    """Every threshold in one place. ``from_facts`` lets a studio's facts.json change them."""

    co2_high_ppm: int = 1100
    co2_clear_ppm: int = 850
    slump_size: float = 0.40
    slump_clear_size: float = 0.36
    slump_hold_s: float = 45.0
    slump_rest_s: float = 900.0
    settle_s: float = 1.0
    away_s: float = 20.0
    startle_rise_db: float = 20.0
    startle_rest_s: float = 8.0
    pet_covers_s: float = 2.0
    talk_rise_db: float = 20.0
    talk_floor_db: float = -40.0

    def __post_init__(self) -> None:
        if self.co2_clear_ppm >= self.co2_high_ppm:
            raise ValueError("stale air clears below the level that starts it")
        if self.slump_clear_size >= self.slump_size:
            raise ValueError("a lean clears below the size that starts it")

    @classmethod
    def from_facts(cls, facts: Any) -> Config:
        """Defaults, with any numbers under facts["helio"] that name a setting here."""
        given = facts.get("helio") if isinstance(facts, Mapping) else None
        if not isinstance(given, Mapping):
            return cls()
        known = {each.name for each in fields(cls)}
        return cls(**{
            key: value for key, value in given.items() if key in known and _number(value) is not None and value > 0
        })


ARRIVAL = Act("arrival", Tier.AMBIENT, "sunrise", "awaken_sunrise")
YIELD = Act("hand_on", Tier.HAND, "yield")
RELEASED = Act("hand_off", Tier.HAND, "released", "hand_yield_bow", good_for_s=10.0)
SOOTHE = Act("soothe", Tier.REFLEX, "purr", "pet_soothe_dip", good_for_s=5.0)
STARTLE = Act("startle", Tier.REFLEX, "startle", "startle_scan", good_for_s=4.0)
STALE_AIR = Act("stale_air", Tier.AIR, "tide", "window_co2_glance", LINES["air"])
AIR_LINE = Act("air_line", Tier.AIR, "tide", None, LINES["air"])  # the glance was made, but the line was not said
PASSED = Act("build_passed", Tier.WORK, "victory", "build_victory_bow", good_for_s=120.0)
FAILED = Act("build_failed", Tier.WORK, "empathy", "build_empathy_lean", LINES["build_question"], think=True,
             good_for_s=120.0)
DEEP_WORK = Act("deep_work", Tier.WORK, "focus", "focus_settle", reply=True)
BREATHE = Act("breathe_asked", Tier.WORK, "breath", "breathe_478_wave", reply=True)
GOODNIGHT = Act("goodnight", Tier.WORK, "dusk", "quiet_dusk_settle", LINES["goodnight"], reply=True)
UNSLUMP = Act("unslump", Tier.POSTURE, "breath", "breathe_478_wave", LINES["stretch"])

BUILD_TOPICS = ("ci/build", "work/build")  # Helio's own, and the one the SDK's sample scenes use
TOPICS = (
    "body/hand", "controls/pet", "controls/touch", "ears/sudden", "ears/level", "air/state",
    *BUILD_TOPICS, "voice/heard", "eyes/near", "room/presence", "sim/clock",
)

STALE_LOOK_S = 5.0  # a face not seen for this long is no longer known to be close

INTENTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("goodnight", re.compile(r"\bgood ?night\b", re.IGNORECASE)),
    ("breathe", re.compile(r"\bbreath(e|ing)?\b", re.IGNORECASE)),
    ("deep work", re.compile(r"\bdeep work\b", re.IGNORECASE)),
    ("status", re.compile(r"\bstatus\b", re.IGNORECASE)),
)
_NAMED = re.compile(r"\b(helio|lamp)\b", re.IGNORECASE)
_SHORT = 5  # with no name in it, only a line this short counts as said to the lamp


def intent(text: object) -> str | None:
    """What a finished line asks Helio for, or None. Talk that merely mentions a word is ignored."""
    if not isinstance(text, str) or not (_NAMED.search(text) or len(text.split()) <= _SHORT):
        return None
    return next((name for name, pattern in INTENTS if pattern.search(text)), None)


@dataclass
class _Waiting:
    act: Act
    since: float


class StudioMind:
    """Feed it every message with ``sense``. Ask it for the next act with ``next_act``."""

    def __init__(self, config: Config | None = None, *, wall_minutes: Callable[[], int] | None = None) -> None:
        self.config = config or Config()
        self._wall_minutes = wall_minutes or (lambda: 12 * 60)
        self._room_minutes: int | None = None
        self._waiting: dict[str, _Waiting] = {}
        self._readers: dict[str, Callable[[Mapping[str, Any], float], None]] = {
            "body/hand": self._hand,
            "controls/pet": self._affection,
            "controls/touch": self._touch,
            "ears/sudden": self._sudden,
            "ears/level": self._level,
            "air/state": self._air,
            "voice/heard": self._heard,
            "eyes/near": self._near,
            "room/presence": self._presence,
            "sim/clock": self._clock,
            **dict.fromkeys(BUILD_TOPICS, self._build),
        }
        self.held = False
        self.present = False
        self.resting = False
        self.focused = False
        self.air_high = False
        self.co2_ppm: int | None = None
        self.build: str | None = None
        self._air_over = False  # above the high mark right now, not only since it was last clear
        self._air_told = False
        self._air_owed = False
        self._build_seen: tuple[Any, Any] | None = None
        self._here_since: float | None = None
        self._was_away = True
        self._contact: Any = None
        self._petted_at = float("-inf")
        self._startled_at = float("-inf")
        self._talking_at = float("-inf")
        self._own_voice = False
        self._slump_since: float | None = None
        self._slump_seen = 0.0
        self._slump_told = False
        self._breathed_at = float("-inf")

    # What the runtime asks.

    @property
    def quiet(self) -> bool:
        """Quiet hours, by the room's clock where there is one, else by the wall clock."""
        return is_quiet(self._wall_minutes() if self._room_minutes is None else self._room_minutes)

    @property
    def air_over(self) -> bool:
        """Whether the latest CO2 reading is still strictly above the stale threshold."""
        return self._air_over

    def room_is_talking(self, now: float) -> bool:
        return now - self._talking_at < 0.8

    def sense(self, topic: str, message: Any, now: float) -> None:
        """Take one message. Anything unknown or malformed is ignored, never an error."""
        reader = self._readers.get(topic)
        if reader is not None and isinstance(message, Mapping):
            reader(message, now)

    def next_act(self, now: float, playing: Tier | None = None, *, may_speak: bool = True) -> Act | None:
        """The act to begin now, or None.

        While something is playing only a strictly lower tier may cut in. The others wait their
        turn and are forgotten once they are stale. While a hand holds the lamp nothing begins
        but the yield itself. An owed line also waits for ``may_speak``, the voice's budget.
        """
        self._notice(now)
        self._waiting = {
            name: each for name, each in self._waiting.items() if now - each.since <= each.act.good_for_s
        }
        ready = [
            each for each in self._waiting.values()
            if (playing is None or each.act.tier < playing) and self._may_begin(each.act)
            and (each.act is not AIR_LINE or (playing is None and may_speak and self._is_calm(now)))
        ]
        if not ready:
            return None
        chosen = min(ready, key=lambda each: (each.act.tier, each.since)).act
        del self._waiting[chosen.name]
        self._began(chosen, now)
        return chosen

    def unsaid(self, act: Act) -> None:
        """The runtime's word that an act ended before its line. Only stale air is worth another try."""
        if act.tier is Tier.AIR and self.air_high:
            self._air_owed = True

    def cancel_air_act(self) -> None:
        """Undo beginning a stale-air act when CO2 recovers before the lamp has moved."""
        self._air_told = False
        self._air_owed = False
        self._waiting.pop(STALE_AIR.name, None)
        self._waiting.pop(AIR_LINE.name, None)

    def ambient(self, now: float) -> Light | None:
        """The light between acts. None gives the ring back to the person's own setting."""
        if not self.present or self.resting:
            return None
        if self.air_high:
            return Light("cyan", 1)
        if self.build == "running":
            return pulse("blue", now)
        if self.focused:
            return Light("white", 2)
        return Light("warm", 1 if self.quiet else 2)

    # What may begin, and what beginning it changes.

    def _may_begin(self, act: Act) -> bool:
        if self.held:
            return act is YIELD
        if act.tier <= Tier.REFLEX or act.reply:
            return True
        return self.present and not self.resting

    def _is_calm(self, now: float) -> bool:
        return not self.room_is_talking(now) and now - self._petted_at >= self.config.pet_covers_s

    def _began(self, act: Act, now: float) -> None:
        if act is STALE_AIR:
            self._air_told = True
        elif act is AIR_LINE:
            self._air_owed = False
        elif act is DEEP_WORK:
            self.resting, self.focused = False, True
        elif act is BREATHE:
            self.resting = False
        elif act is GOODNIGHT:
            self.resting, self.focused = True, False
        elif act is STARTLE:
            self._startled_at = now
        if act.move == "breathe_478_wave":
            self._breathed_at = now
            self._waiting.pop(UNSLUMP.name, None)

    def _ask(self, act: Act, now: float) -> None:
        self._waiting[act.name] = _Waiting(act, now)

    def _notice(self, now: float) -> None:
        """Acts that come from how long something has been so, not from one message."""
        if self._was_away and self._here_since is not None and now - self._here_since >= self.config.settle_s:
            self._was_away = False
            self.present = True
            self.resting = False
            self._ask(ARRIVAL, now)
        if self.air_high and self._air_over and not self._air_told and self.present:
            self._ask(STALE_AIR, now)
        elif self._air_owed and self._air_over and self.present:
            self._ask(AIR_LINE, now)
        hold = self.config.slump_hold_s * (2 if self.focused else 1)
        if (
            self._slump_since is not None
            and not self._slump_told
            and now - self._slump_seen <= STALE_LOOK_S
            and now - self._slump_since >= hold
            and now - self._breathed_at >= self.config.slump_rest_s
        ):
            self._slump_told = True
            self._ask(UNSLUMP, now)

    # Tier 0.

    def _hand(self, message: Mapping[str, Any], now: float) -> None:
        pushed = message.get("pushed") is True
        if pushed and not self.held:
            self._waiting.pop(RELEASED.name, None)
            self._drop_reflexes()  # the hand explains the touch and the noise
            self._ask(YIELD, now)
        elif self.held and not pushed:
            self._waiting.pop(YIELD.name, None)
            self._drop_reflexes()
            self._ask(RELEASED, now)
        self.held = pushed

    # Tier 1.

    def _touch(self, message: Mapping[str, Any], now: float) -> None:
        if message.get("source") == "head" and message.get("gesture") in ("touch", "stroke", "hold"):
            self._affection(message, now)

    def _affection(self, message: Mapping[str, Any], now: float) -> None:
        if message.get("enabled") is False or self.held:
            return
        self._petted_at = now
        self._waiting.pop(STARTLE.name, None)
        contact = message.get("session_id"), message.get("contact_id")
        if contact[1] is not None and contact == self._contact:
            return  # one hand on the head is one pet, however many messages say so
        self._contact = contact
        self._ask(SOOTHE, now)

    def _sudden(self, message: Mapping[str, Any], now: float) -> None:
        peak, floor = _number(message.get("peak_db")), _number(message.get("floor_db"))
        if peak is None or floor is None or peak - floor < self.config.startle_rise_db:
            return
        if self.held or self.resting or self._own_voice:
            return
        if not self.present or self._here_since is None:
            return  # nobody is there to look up for: an empty room stays still
        if now - self._petted_at < self.config.pet_covers_s or now - self._startled_at < self.config.startle_rest_s:
            return
        self._ask(STARTLE, now)

    def _drop_reflexes(self) -> None:
        self._waiting.pop(SOOTHE.name, None)
        self._waiting.pop(STARTLE.name, None)

    # Tier 2.

    def _air(self, message: Mapping[str, Any], now: float) -> None:
        ppm = _number(message.get("co2_ppm"))
        if ppm is None or ppm <= 0:
            return
        self.co2_ppm = int(ppm)
        self._air_over = ppm > self.config.co2_high_ppm
        if self._air_over:
            self.air_high = True
            return
        self._waiting.pop(AIR_LINE.name, None)  # already getting better: no need to say it now
        self._waiting.pop(STALE_AIR.name, None)  # and no glance either
        if ppm < self.config.co2_clear_ppm:
            self.air_high = self._air_told = self._air_owed = False

    # Tier 3.

    def _build(self, message: Mapping[str, Any], now: float) -> None:
        state = message.get("state")
        if state not in ("running", "passed", "failed"):
            self.build = None
            return
        seen = (state, message.get("run"))
        if seen == self._build_seen:
            return
        self._build_seen = seen
        self.build = state
        self._waiting.pop(PASSED.name, None)
        self._waiting.pop(FAILED.name, None)
        if state != "running":
            self._ask(PASSED if state == "passed" else FAILED, now)

    def _heard(self, message: Mapping[str, Any], now: float) -> None:
        if message.get("finished") is not True:
            return
        asked = intent(message.get("text"))
        if asked == "status":
            line = status_line(self.co2_ppm, self.air_high, self.build)
            self._ask(Act("status", Tier.WORK, "reply", None, line, reply=True), now)
        elif asked is not None:
            self._ask({"goodnight": GOODNIGHT, "breathe": BREATHE, "deep work": DEEP_WORK}[asked], now)

    # Tier 4.

    def _near(self, message: Mapping[str, Any], now: float) -> None:
        size = _number(message.get("size"))
        if size is None:
            return
        # A long silence between looks, or a clock that jumped, is not a long lean.
        jumped = now - self._slump_seen > STALE_LOOK_S
        self._slump_seen = now
        if size >= self.config.slump_size:
            if self._slump_since is None or jumped:
                self._slump_since = now
        elif size < self.config.slump_clear_size:
            self._slump_since = None
            self._slump_told = False
            self._waiting.pop(UNSLUMP.name, None)
        elif jumped:
            self._slump_since = None

    # Tier 5, and the senses that only inform.

    def _presence(self, message: Mapping[str, Any], now: float) -> None:
        if message.get("someone") is True:
            if self._here_since is None:
                self._here_since = now
            if not self._was_away:
                self.present = True
            return
        self._here_since = None
        self._waiting.pop(STARTLE.name, None)
        gone_s = _number(message.get("nobody_s")) or 0.0
        if gone_s >= self.config.away_s:
            self._was_away = True
            self.present = self.focused = False
            self._waiting.pop(ARRIVAL.name, None)

    def _level(self, message: Mapping[str, Any], now: float) -> None:
        self._own_voice = message.get("own_voice") is True
        level, floor = _number(message.get("level_db")), _number(message.get("floor_db"))
        if self._own_voice or level is None or floor is None:
            return
        if level >= self.config.talk_floor_db and level - floor >= self.config.talk_rise_db:
            self._talking_at = now

    def _clock(self, message: Mapping[str, Any], now: float) -> None:
        self._room_minutes = minutes(message.get("time"))


def _number(value: Any) -> float | None:
    return value if is_number(value) else None


# -------------------- helio/main.py --------------------

SOURCE = "skill:helio"
TICK_S = 0.03
TALK_PATIENCE_S = 4.0  # how long a line waits for people to finish talking before it is let go
BODY_PATIENCE_S = 8.0  # past a clip's own length: a folded lamp stands up first
QUESTION_PROMPT = (
    "A developer's build just failed. Ask one calm rubber-duck question that helps them think. "
    "At most {most} words. One question only."
)

log = logging.getLogger("helio")


class Voice:
    """Says one line at a time on its own thread, so talking never delays letting go.

    A model may take seconds to word a line, and the room can change meanwhile. So the hand and the
    hour are looked at again right before the words go out.
    """

    def __init__(self, robot: Any, *, think: bool = False, quiet: Callable[[], bool] = lambda: False,
                 still_ok: Callable[[], bool] = lambda: True) -> None:
        self._robot = robot
        self._think = think
        self._quiet = quiet
        self._still_ok = still_ok
        self._hushed = threading.Event()
        self._speaking: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        return self._speaking is not None and self._speaking.is_alive()

    def say(self, text: str, *, whisper: str | None = None, think: bool = False) -> None:
        """Say ``text``, or ``whisper`` if quiet hours leave no room for it."""
        self._hushed = threading.Event()  # each line its own: a late line cannot outlive its hush
        self._speaking = threading.Thread(
            target=self._say, args=(text, whisper, think and self._think, self._hushed), name="helio voice", daemon=True
        )
        self._speaking.start()

    def hush(self) -> None:
        """A hand is on the lamp: a line not yet begun is never said, even once the hand lets go."""
        self._hushed.set()

    def _say(self, text: str, whisper: str | None, think: bool, hushed: threading.Event) -> None:
        try:
            if think:
                prompt = QUESTION_PROMPT.format(most=most_words(self._quiet()))
                try:
                    text = tidy_question(self._robot.think_fast(prompt, persona=False, timeout=6.0), text)
                except pai.LampError as error:
                    log.info("the written question it is: %s", error)
                if hushed.is_set() or not self._still_ok():
                    log.info("not said: the room changed while the model thought")
                    return
            line = fit(text, whisper, self._quiet())
            if line is None or hushed.is_set():
                log.info("not said: %s", "a hand is on the lamp" if hushed.is_set() else "too long for quiet hours")
                return
            answer = self._robot.say(line, retries=0)
            if not isinstance(answer, dict) or answer.get("outcome") != "spoken":
                log.info("not said: %s", answer)
        except pai.LampError as error:
            log.info("not said: %s", error)

    def finish(self, within_s: float) -> None:
        if self._speaking is not None:
            self._speaking.join(within_s)


class Ring:
    """The one light Helio holds. Asks only when it changes, and gives it back when it is done.

    ``shown`` is the light really held, so it is None exactly when there is nothing to give back.
    """

    def __init__(self, robot: Any) -> None:
        self._robot = robot
        self._glow: Any = None
        self.shown: Light | None = None
        self._refused: Light | None = None  # not asked for again until something else is wanted

    def show(self, light: Light | None, quiet: bool) -> None:
        wanted = None if light is None else quiet_cap(light, quiet)
        if wanted is not None and wanted == self._refused:
            return
        self._refused = None
        if wanted == self.shown:
            return
        try:
            if wanted is None:
                glow, self._glow, self.shown = self._glow, None, None
                if glow is not None:
                    glow.release()
            else:
                self._glow = self._robot.light(
                    wanted.colour, wanted.level, source=SOURCE, priority="skill", wait=False
                )
                self.shown = wanted
        except pai.NotConnected:
            raise
        except pai.LampError as error:  # a robot with no ring clock: the body still speaks
            log.info("no light: %s", error)
            self._refused = wanted

    def release(self) -> None:
        if self._glow is not None:
            self.show(None, False)


class Body:
    """Sends one clip at a time and listens for the body's own word on when it is over."""

    def __init__(self, robot: Any) -> None:
        self._robot = robot
        self._limits_said: Any = None
        self._playing: str | None = None
        self._free_by = 0.0
        self.clips: dict[bool, dict[str, Clip]] = {}
        self.fit(None)

    def fit(self, limits_message: Any) -> None:
        """Plan every clip for this robot's limits, by day and smaller for quiet hours."""
        if self.clips and limits_message == self._limits_said:
            return
        self._limits_said = limits_message
        limits = JointLimits.from_body_limits(limits_message)
        self.clips = {False: library(limits), True: library(limits, size=QUIET_SIZE)}

    def play(self, name: str, quiet: bool, now: float) -> bool:
        clip = self.clips[quiet][name]
        try:
            self._robot.move(
                [list(frame) for frame in clip.frames], clip.step_ms, name,
                wait=False, timeout=5.0, source=SOURCE, priority="skill",
            )
        except pai.NotConnected:
            raise
        except (pai.LampError, ValueError) as error:
            log.info("%s was not played: %s", name, error)
            return False
        self._playing, self._free_by = name, now + clip.duration_s + BODY_PATIENCE_S
        return True

    def heard(self, gesture: Any) -> None:
        """body/gesture: our clip is over, or the body let it go (a hand, asleep, busy)."""
        if isinstance(gesture, dict) and gesture.get("name") == self._playing:
            if gesture.get("state") in ("over", "dropped"):
                self._playing = None

    def busy(self, now: float) -> bool:
        if self._playing is not None and now > self._free_by:
            log.info("the body said nothing more of %s", self._playing)
            self._playing = None
        return self._playing is not None


class Performance:
    """One act on its way through body, light and voice."""

    def __init__(self, act: Act, now: float, waits_for_body: bool) -> None:
        self.act = act
        self.began = now
        self.waits_for_body = waits_for_body and act.move is not None
        self.moved = act.move is None
        self.spoke = act.line is None  # its line was dealt with, one way or the other
        self.told = act.line is None
        self.calm_by: float | None = None


class Helio:
    def __init__(
        self, robot: Any = pai, *, config: Config | None = None, think: bool = False,
        wall_minutes: Callable[[], int] | None = None,
    ) -> None:
        self.mind = StudioMind(config, wall_minutes=wall_minutes or _wall_minutes)
        self.policy = VoicePolicy()
        self.body = Body(robot)
        self.ring = Ring(robot)
        self._last_now = 0.0
        self.voice = Voice(
            robot, think=think, quiet=lambda: self.mind.quiet, still_ok=self._think_reply_still_ok,
        )
        self.now_playing: Performance | None = None

    def _think_reply_still_ok(self) -> bool:
        """Whether a thought reply may still go out: someone is here, nobody is talking, no build passed."""
        return (
            self.mind.present
            and not self.mind.room_is_talking(self._last_now)
            and self.mind.build != "passed"
        )

    def sense(self, topic: str, message: Any, now: float) -> None:
        self._last_now = now
        if topic == "body/gesture":
            self.body.heard(message)
        elif topic == "body/limits":
            self.body.fit(message)
        else:
            self.mind.sense(topic, message, now)
            if self.mind.held:
                self.voice.hush()

    def step(self, now: float) -> None:
        """One turn of the loop: maybe begin an act, move the current one along, set the light."""
        self._last_now = now
        current = self.now_playing
        act = self.mind.next_act(now, current.act.tier if current else None, may_speak=self.policy.ready(now))
        if act is not None:
            if current is not None:
                self._over(current)
            log.info("%s (tier %d)", act.name, act.tier)
            current = self.now_playing = Performance(act, now, self.body.busy(now))
        if current is None:
            self.ring.show(self.mind.ambient(now), self.mind.quiet)
            return
        if self._advance(current, now):
            self._over(current)
            self.now_playing = None

    def _over(self, played: Performance) -> None:
        """Tell the mind of a line that went unsaid, unless at this hour the light says it alone."""
        line = played.act.line
        if line is not None and not played.told and not (self.mind.quiet and line.whisper is None):
            self.mind.unsaid(played.act)

    def _advance(self, playing: Performance, now: float) -> bool:
        """Move one act along. True once it is over."""
        act, quiet = playing.act, self.mind.quiet
        if self.mind.held and act is not YIELD:
            return True  # the hand took it
        if act.tier is Tier.AIR and not playing.moved and not self.mind.air_over:
            self.mind.cancel_air_act()
            playing.told = True
            return True  # recovered while waiting for the body: no glance, no line, not counted as told
        # Body first. Clips never cut each other off: each one ends standing before the next begins.
        if not playing.moved and not self.body.busy(now):
            playing.moved = True
            if act.move is not None:
                self.body.play(act.move, quiet, now)
            if playing.waits_for_body:
                playing.began, playing.waits_for_body = now, False
        # Light second. An act that cuts in shows at once, even while the last clip finishes.
        score = LIGHT_SCORES[act.light]
        elapsed = now - playing.began
        self.ring.show(score.at(elapsed), quiet)
        if act is YIELD:
            return not self.mind.held
        if not playing.moved or self.body.busy(now):
            return False
        # Voice last.
        if not playing.spoke:
            if playing.calm_by is None:
                playing.calm_by = now + TALK_PATIENCE_S
            if self.voice.busy or self.mind.room_is_talking(now):
                playing.spoke = now >= playing.calm_by
            else:
                playing.spoke = True
                assert act.line is not None
                if act.tier is Tier.AIR and not self.mind.air_over:
                    text = None  # the air cleared while the line waited: keep the voice budget intact
                else:
                    text = self.policy.choose(act.line, now, quiet=quiet, held=self.mind.held, reply=act.reply)
                if text is not None:
                    playing.told = True
                    self.voice.say(text, whisper=act.line.whisper, think=act.think)
        return playing.spoke and not self.voice.busy and elapsed >= score.lasts_s

    def close(self) -> None:
        self.voice.finish(3.0)
        self.ring.release()


def _wall_minutes() -> int:
    local = time.localtime()
    return local.tm_hour * 60 + local.tm_min


def _facts(simulated: bool) -> Any:
    """A practice room's facts, which may tune Helio's thresholds. A real lamp has none."""
    if not simulated:
        return None
    try:
        return pai.latest("sim/facts", timeout=1.0)
    except pai.UnknownTopic:
        return None


def main(stop: threading.Event | None = None) -> int:
    logging.basicConfig(level=os.environ.get("HELIO_LOG", "INFO").upper(), format="helio: %(message)s")
    stop = stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
    pai.connect()
    known = {each["topic"] for each in pai.topics()}
    simulated = "sim/clock" in known
    inbox: queue.SimpleQueue[tuple[str, Any]] = queue.SimpleQueue()
    # expression/state carries the clock every light is asked against. Listening keeps it at hand.
    listening = ("body/gesture", "body/limits", "expression/state", *TOPICS)
    for topic in listening:
        # A sense this lamp lacks is waited for and simply never speaks. The room clock is only
        # a simulator's, so on a real lamp it isn't asked for at all.
        if topic != "sim/clock" or simulated:
            pai.subscribe(topic, lambda message, topic=topic: inbox.put((topic, message)))
    helio = Helio(
        config=Config.from_facts(_facts(simulated)),
        think=os.environ.get("HELIO_THINK", "") == "1",
    )
    clock = pai.now if simulated else time.monotonic
    try:
        while not stop.is_set():
            now = clock()
            while True:
                try:
                    topic, message = inbox.get_nowait()
                except queue.Empty:
                    break
                helio.sense(topic, message, now)
            helio.step(now)
            stop.wait(TICK_S)
    finally:
        try:
            helio.close()
        except pai.LampError:
            pass  # the connection is gone, and a light nobody renews lapses by itself
    return 0


if __name__ == "__main__":
    pai.run(main)
