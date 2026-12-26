"""Helio, running: read the desk, choose one act, and play it body first, light second, voice last.

    ROBOT=lamp-xxxx.local python -m helio.main     from this repository
    pai program deploy helio                       on the lamp itself

The loop never blocks. Moves and lights are sent without waiting, the body's own word on each move
comes back on body/gesture, and a line is said on a thread of its own.
"""

from __future__ import annotations

if not __package__:  # run as a plain file, or deployed as a folder of any name
    import sys
    import types
    from pathlib import Path

    _here = types.ModuleType("helio")
    _here.__path__ = [str(Path(__file__).resolve().parent)]
    sys.modules.setdefault("helio", _here)

import logging
import os
import queue
import signal
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

import pai

from helio.choreography import QUIET_SIZE, library
from helio.kinematics import Clip, JointLimits
from helio.light_grammar import LIGHT_SCORES, Light, quiet_cap
from helio.sensor_fusion import TOPICS, YIELD, Act, Config, StudioMind
from helio.voice_policy import VoicePolicy, tidy_question

SOURCE = "skill:helio"
TICK_S = 0.03
TALK_PATIENCE_S = 4.0  # how long a line waits for people to finish talking before it is let go
BODY_PATIENCE_S = 8.0  # past a clip's own length: a folded lamp stands up first
QUESTION_PROMPT = (
    "A developer's build just failed. Ask one calm rubber-duck question that helps them think. "
    "At most eight words. One question only."
)

log = logging.getLogger("helio")


class Voice:
    """Says one line at a time on its own thread, so talking never delays letting go."""

    def __init__(self, robot: Any, *, think: bool = False) -> None:
        self._robot = robot
        self._think = think
        self._speaking: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        return self._speaking is not None and self._speaking.is_alive()

    def say(self, text: str, *, think: bool = False) -> None:
        self._speaking = threading.Thread(
            target=self._say, args=(text, think and self._think), name="helio voice", daemon=True
        )
        self._speaking.start()

    def _say(self, text: str, think: bool) -> None:
        try:
            if think:
                try:
                    text = tidy_question(self._robot.think_fast(QUESTION_PROMPT, persona=False, timeout=6.0), text)
                except pai.LampError as error:
                    log.info("the written question it is: %s", error)
            answer = self._robot.say(text, retries=0)
            if not isinstance(answer, dict) or answer.get("outcome") != "spoken":
                log.info("not said: %s", answer)
        except pai.LampError as error:
            log.info("not said: %s", error)

    def finish(self, within_s: float) -> None:
        if self._speaking is not None:
            self._speaking.join(within_s)


class Ring:
    """The one light Helio holds. Asks only when it changes, and gives it back when it is done."""

    def __init__(self, robot: Any) -> None:
        self._robot = robot
        self._glow: Any = None
        self.shown: Light | None = None

    def show(self, light: Light | None, quiet: bool) -> None:
        wanted = None if light is None else quiet_cap(light, quiet)
        if wanted == self.shown:
            return
        try:
            if wanted is None:
                self._glow.release()
                self._glow = None
            else:
                self._glow = self._robot.light(
                    wanted.colour, wanted.level, source=SOURCE, priority="skill", wait=False
                )
            self.shown = wanted
        except pai.NotConnected:
            raise
        except pai.LampError as error:  # a robot with no ring clock: the body still speaks
            log.info("no light: %s", error)
            self.shown = wanted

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
        self.spoke = act.line is None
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
        self.voice = Voice(robot, think=think)
        self.now_playing: Performance | None = None

    def sense(self, topic: str, message: Any, now: float) -> None:
        if topic == "body/gesture":
            self.body.heard(message)
        elif topic == "body/limits":
            self.body.fit(message)
        else:
            self.mind.sense(topic, message, now)

    def step(self, now: float) -> None:
        """One turn of the loop: maybe begin an act, move the current one along, set the light."""
        current = self.now_playing
        act = self.mind.next_act(now, current.act.tier if current else None)
        if act is not None:
            log.info("%s (tier %d)", act.name, act.tier)
            current = self.now_playing = Performance(act, now, self.body.busy(now))
        if current is None:
            self.ring.show(self.mind.ambient(now), self.mind.quiet)
            return
        if self._advance(current, now):
            self.now_playing = None

    def _advance(self, playing: Performance, now: float) -> bool:
        """Move one act along. True once it is over."""
        act, quiet = playing.act, self.mind.quiet
        if self.mind.held and act is not YIELD:
            return True  # the hand took it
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
                text = self.policy.choose(act.line, now, quiet=quiet, held=self.mind.held, reply=act.reply)
                if text is not None:
                    self.voice.say(text, think=act.think)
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
