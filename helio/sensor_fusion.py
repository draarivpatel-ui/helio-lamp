"""One calm mind from many senses. Pure logic: messages and times in, one act at a time out.

Senses arrive as the SDK's own topics. Each may ask for an act, and every act has a tier. The
lowest tier wins, always, and safety sits below everything else:

    0  body/hand                          a hand on the lamp: let go of everything
    1  controls/pet, controls/touch,      affection first, then a startle
       ears/sudden
    2  air/state                          stale air, said once until it has cleared. A line that
                                          was blocked is owed, and said when the moment is calm
    3  ci/build, voice/heard              the build, and what a person asks for
    4  eyes/near                          leaning in too long
    5  room/presence, sim/clock           arriving, and the light that stays on between acts

ears/level is the eighth desk sense. It never starts an act: it keeps Helio from talking over people.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from enum import IntEnum
from typing import Any

from helio.kinematics import is_number
from helio.light_grammar import Light, is_quiet, minutes, pulse
from helio.voice_policy import LINES, Line, status_line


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
