"""Helio's body language: ten named clips, every one planned and checked by kinematics.py.

Each move is a short score of timed poses in degrees: head pitch, head roll, base yaw, shoulder,
elbow. How they read on the lamp: pitch and elbow up lift the gaze, the shoulder forward (+) with
the elbow down (-) makes a bow, the shoulder back (-) makes it recoil, and yaw left (-) looks away
from the room's open side, where the studio keeps its window.

The scores lean on the shoulder, the elbow and the yaw. A real lamp's head may have only a few
degrees of roll and downward pitch, so no move needs either to be understood.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from helio.kinematics import HOME, Clip, JointLimits, plan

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
