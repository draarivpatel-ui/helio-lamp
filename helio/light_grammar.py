"""What Helio's light means, and how bright it may be at this hour.

pai.light sets the whole ring to one of ten colours at a level of 1 to 5. The ring has no
patterns through that call, so Helio's grammar is made of time: short scores that swell, hold and
fade by stepping the level. Colour says what it is about, and the rhythm says how it feels.

From 22:00 to 07:00 nothing here goes above level 2. Every light Helio shows passes ``quiet_cap``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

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
