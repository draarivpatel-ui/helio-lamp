"""Shared pieces: the repository's paths, real sample limits, and a robot that only remembers."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import pytest
from pai import testing

from helio.kinematics import JointLimits
from helio.main import Helio
from helio.sensor_fusion import Config

ROOT = Path(__file__).resolve().parents[1]
STUDIO = ROOT / "environments" / "helio-studio"
SKILL = ROOT / "skills" / "helio-companion"

# The SDK's own samples of what a real lamp says on body/limits.
ROBOT_LIMITS = {
    "conservative": None,
    "product": testing.LIMITS,
    "with_reach": testing.LIMITS_WITH_REACH,
    "app_reach": testing.LIMITS_APP_REACH,
}

DAY, NIGHT = 12 * 60, 23 * 60


def limits_named(name: str) -> JointLimits:
    return JointLimits.from_body_limits(ROBOT_LIMITS[name])


def pai_command() -> str:
    """The pai that belongs to this Python, wherever the environment lives."""
    beside = Path(sys.executable).parent / ("pai.exe" if os.name == "nt" else "pai")
    return str(beside) if beside.is_file() else "pai"


class FakeGlow:
    def __init__(self, robot: "FakeRobot") -> None:
        self.robot = robot

    def release(self) -> None:
        self.robot.log.append(("release", None))


class FakeRobot:
    """Stands where the pai module stands in Helio. Notes every call, in order."""

    def __init__(self) -> None:
        self.log: list[tuple[str, object]] = []
        self.light_error: Exception | None = None
        self.move_error: Exception | None = None
        self.say_error: Exception | None = None
        self.think_error: Exception | None = None
        self.thought = "What did the last commit touch?"
        self.while_thinking = lambda: None  # what happens in the room as the model answers
        self.thoughts = 0
        self.speaking = threading.Event()
        self.speaking.set()  # cleared by a test that wants a line to take a while
        self.move_calls: list[dict[str, object]] = []
        self.light_calls: list[dict[str, object]] = []

    def move(self, frames, step_ms, name, **options):
        if self.move_error:
            raise self.move_error
        self.log.append(("move", name))
        self.move_calls.append({"frames": frames, "step_ms": step_ms, "name": name, **options})
        return {"sent": True}

    def light(self, colour, level, **options):
        if self.light_error:
            raise self.light_error
        self.log.append(("light", (colour, level)))
        self.light_calls.append(options)
        return FakeGlow(self)

    def say(self, text, **options):
        self.speaking.wait(5)
        if self.say_error:
            raise self.say_error
        self.log.append(("say", text))
        return {"outcome": "spoken"}

    def think_fast(self, prompt, **options):
        self.thoughts += 1
        self.while_thinking()
        if self.think_error:
            raise self.think_error
        return self.thought

    def said(self) -> list[object]:
        return [what for kind, what in self.log if kind == "say"]

    def moves(self) -> list[object]:
        return [what for kind, what in self.log if kind == "move"]

    def lights(self) -> list[object]:
        return [what for kind, what in self.log if kind == "light"]


class Desk:
    """Helio on a fake robot in fake time. Its body ends each clip when a real one would."""

    def __init__(self, *, minute: int = DAY, config: Config | None = None, think: bool = False) -> None:
        self.minute = minute
        self.robot = FakeRobot()
        self.helio = Helio(self.robot, config=config, think=think, wall_minutes=lambda: self.minute)
        self.now = 0.0
        self.ends: tuple[float, str] | None = None
        self.answers = True  # whether the body says when a clip is over
        self.begun: list[tuple[float, str]] = []
        self._moves_seen = 0

    @property
    def mind(self):
        return self.helio.mind

    def tell(self, topic: str, **message: object) -> None:
        self.helio.sense(topic, message, self.now)

    def run(self, seconds: float, step: float = 0.05) -> None:
        until = self.now + seconds
        while self.now < until - 1e-9:
            self.now = round(self.now + step, 6)
            if self.ends and self.answers and self.now >= self.ends[0]:
                self.tell("body/gesture", name=self.ends[1], state="over")
                self.ends = None
            before = self.helio.now_playing
            self.helio.step(self.now)
            after = self.helio.now_playing
            if after is not None and after is not before:
                self.begun.append((self.now, after.act.name))
            speaking = self.helio.voice._speaking
            if speaking is not None and self.robot.speaking.is_set():
                speaking.join(2)
            if len(self.robot.move_calls) > self._moves_seen:
                call = self.robot.move_calls[-1]
                self._moves_seen = len(self.robot.move_calls)
                self.ends = (self.now + (len(call["frames"]) - 1) * call["step_ms"] / 1000, call["name"])

    def arrive(self) -> None:
        """Someone sits down, and the greeting plays out."""
        self.tell("room/presence", someone=True, nobody_s=0)
        self.run(8.0)
        assert self.helio.now_playing is None
        self.robot.log.clear()
        self.begun.clear()

    def acts(self) -> list[str]:
        return [name for _, name in self.begun]


@pytest.fixture
def desk() -> Desk:
    return Desk()


@pytest.fixture
def settled(desk: Desk) -> Desk:
    desk.arrive()
    return desk


@pytest.fixture
def night() -> Desk:
    desk = Desk(minute=NIGHT)
    desk.arrive()
    return desk
