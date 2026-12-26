"""Safe, smooth five-joint clips for Autonomous Lamp. Copy this one file into any project.

    from kinematics import plan

    clip = plan([(0.0, (0, 0, 0, 0, 0)), (0.8, (4, 0, -14, 6, 4)), (2.0, (0, 0, 0, 0, 0))])
    pai.move(clip.frames, step_ms=clip.step_ms, name="glance")

Give it a few timed poses in degrees. It returns frames that keep every rule pai.move and the
body's own move check hold a clip to: it starts and ends standing, it stays inside this robot's
reach, no joint is asked to turn faster than it can, and it lasts 1.5 to 10 seconds.

Standard library only. No robot is needed to plan or to check a clip.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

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
