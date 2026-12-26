"""The real program against the SDK's own simulated robot: real sockets, real pai calls."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import closing

import pai
import pytest
from conftest import ROOT, STUDIO
from pai import testing

from helio import main as helio_main


def wait_for(ready, within_s=10.0):
    until = time.monotonic() + within_s
    while time.monotonic() < until:
        if got := ready():
            return got
        time.sleep(0.02)
    raise AssertionError("it never happened")


class Lamp:
    """A simulated lamp, and what a program did to it, in order."""

    def __init__(self, bridge) -> None:
        self.bridge = bridge
        self.did: list[tuple[str, object]] = []
        bridge.on_emit.append(self._emitted)

    def _emitted(self, topic, message) -> None:
        if topic == "body/gesture" and message.get("state") == "began" and message.get("name") != "idle":
            self.did.append(("move", message["name"]))
        elif topic == "light/drawn" and message.get("on", True):
            self.did.append(("light", (message.get("colour"), message.get("level"))))
        elif topic == "voice/said" and message.get("finished", True):
            self.did.append(("say", message.get("text")))

    def happened(self, kind, what=None):
        return [each for each in list(self.did) if each[0] == kind and what in (None, each[1])]

    def say(self, topic, **message) -> None:
        self.bridge.emit(topic, message, keep=topic not in ("voice/heard", "ears/sudden", "controls/pet"))

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.bridge.port}"


@pytest.fixture
def lamp():
    with closing(testing.lamp_bridge()) as bridge:
        testing.FakeBody(bridge, limits=testing.LIMITS_WITH_REACH)
        testing.FakeRing(bridge)
        testing.FakeAgent(bridge)
        testing.seed_catalog(bridge)
        bridge.emit("room/presence", {**testing.PRESENCE, "someone": False, "nobody_s": 60}, keep=True)
        yield Lamp(bridge)


def start(command, lamp, cwd, **env):
    keep = {key: os.environ[key] for key in ("PATH", "HOME", "SYSTEMROOT", "LANG", "TMPDIR") if key in os.environ}
    return subprocess.Popen(
        command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        env={**keep, "ROBOT": lamp.address, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", **env},
    )


def stop(process) -> str:
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
    try:
        return process.communicate(timeout=10)[0]
    except subprocess.TimeoutExpired:
        process.kill()
        return process.communicate()[0]


@pytest.fixture(params=["module", "folder", "one_file"])
def program(request, lamp, tmp_path):
    """The three ways Helio is started: python -m, a deployed folder of any name, and the joined file."""
    if request.param == "module":
        command, cwd = [sys.executable, "-m", "helio.main"], ROOT
    elif request.param == "folder":
        shutil.copytree(ROOT / "helio", tmp_path / "evening-lamp", ignore=shutil.ignore_patterns("__pycache__"))
        command, cwd = [sys.executable, "main.py"], tmp_path / "evening-lamp"
    else:
        shutil.copyfile(STUDIO / "examples" / "good.py", tmp_path / "main.py")
        command, cwd = [sys.executable, "main.py"], tmp_path
    process = start(command, lamp, cwd)
    try:
        wait_for(lambda: process.poll() is not None or "body/gesture" in lamp.bridge.subscribed(), 15)
        assert process.poll() is None, process.communicate()[0]
        yield process
    finally:
        stop(process)


@pytest.mark.live
def test_it_greets_a_person_and_leaves_the_ring_as_it_was(program, lamp):
    lamp.say("room/presence", **{**testing.PRESENCE, "someone": True, "nobody_s": 0})
    wait_for(lambda: lamp.happened("move", "awaken_sunrise") and lamp.happened("light", ("warm", 1)))
    program.send_signal(signal.SIGTERM)
    said = program.communicate(timeout=10)[0]
    assert "Traceback" not in said, said
    assert lamp.happened("say") == []


@pytest.mark.live
def test_main_plays_a_whole_act_on_a_lamp_with_few_senses(lamp, monkeypatch):
    """This lamp has no ears/sudden, no body/hand and no build topic. main() runs all the same."""
    monkeypatch.setenv("ROBOT", lamp.address)
    monkeypatch.setattr(helio_main, "_wall_minutes", lambda: 12 * 60)
    done, result = threading.Event(), []
    thread = threading.Thread(target=lambda: result.append(helio_main.main(done)), daemon=True)
    thread.start()
    try:
        wait_for(lambda: "air/state" in lamp.bridge.subscribed())
        assert "sim/clock" not in lamp.bridge.subscribed()  # a real lamp has no room clock
        lamp.say("air/state", co2_ppm=1250)
        lamp.say("room/presence", **{**testing.PRESENCE, "someone": True, "nobody_s": 0})
        wait_for(lambda: lamp.happened("say"), 20)
    finally:
        done.set()
        thread.join(10)
        pai.close()
    assert result == [0]
    resting = ("light", (testing.BASE_LIGHT["colour"], testing.BASE_LIGHT["level"]))  # the ring's own, not Helio's
    did = [each for each in lamp.did if each != resting]
    first = list(dict.fromkeys(kind for kind, _ in did))
    assert set(first[:2]) == {"move", "light"} and first[2] == "say"
    assert lamp.happened("move")[0] == ("move", "window_co2_glance")
    assert next(each for each in did if each[0] == "light") == ("light", ("cyan", 1))
    assert lamp.happened("say") == [("say", "Air's getting heavy. Crack the window a little?")]
