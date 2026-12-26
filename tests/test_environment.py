"""Helio Studio: the shipped room, played for real by the SDK's own practice and its own checker."""

from __future__ import annotations

import json
import os
import subprocess

import pytest
from conftest import STUDIO, pai_command
from pai import env_check

from helio.choreography import MOVE_NAMES
from helio.sensor_fusion import Config

CHALLENGE = json.loads((STUDIO / "challenge.json").read_text(encoding="utf-8"))
STORY = CHALLENGE["practice"][0]
SPEED = 4.0  # simulated seconds in each real one


@pytest.fixture(scope="session")
def software_chrome(tmp_path_factory) -> dict[str, str]:
    """An environment whose Chrome draws without the graphics card, so a busy GPU cannot fail a test."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    from pai.env_render import _chrome

    chrome = _chrome()
    if chrome and os.name == "posix":
        folder = tmp_path_factory.mktemp("chrome")
        shim = folder / "google-chrome"
        shim.write_text(f'#!/bin/sh\nexec "{chrome}" --use-angle=swiftshader-webgl "$@"\n', encoding="utf-8")
        shim.chmod(0o755)
        env["PATH"] = f"{folder}{os.pathsep}{env.get('PATH', '')}"
    env["HELIO_HAS_CHROME"] = "1" if chrome else ""
    return env


@pytest.fixture(scope="module")
def official_check(software_chrome, tmp_path_factory):
    """pai env check, begun before the replay below, so the two take one wait and not two."""
    env = {**software_chrome, "XDG_STATE_HOME": str(tmp_path_factory.mktemp("state"))}
    command = [pai_command(), "env", "check", str(STUDIO), "--speed", str(SPEED), "--require-score"]
    if env.pop("HELIO_HAS_CHROME"):
        command.append("--require-render")
    process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    yield process
    if process.poll() is None:
        process.kill()
        process.communicate()


@pytest.fixture(scope="module")
def replay(official_check):
    """The two minutes, played on the SDK's simulated lamp by the file the room is scored with."""
    _, cases = env_check._validate(STUDIO.resolve())
    scene, moment, facts, _ = cases[0]
    return env_check._play(STUDIO / "examples" / "good.py", scene, moment, facts, SPEED)


@pytest.mark.live
def test_helio_meets_every_goal(replay):
    goals, _ = replay
    assert [goal["say"] for goal in goals if goal["status"] != "met"] == []
    assert len(goals) == len(STORY["goals"]) == 24


@pytest.mark.live
def test_the_six_acts_play_in_order(replay):
    _, record = replay
    moves = [each["body"] for each in record["moves"] if each["body"] in MOVE_NAMES]
    assert moves == [
        "awaken_sunrise", "focus_settle", "window_co2_glance", "pet_soothe_dip", "hand_yield_bow", "startle_scan",
        "build_empathy_lean", "build_victory_bow", "breathe_478_wave", "quiet_dusk_settle",
    ]


@pytest.mark.live
def test_each_line_comes_after_its_move_and_its_light(replay):
    _, record = replay
    said = [(each["t"], each["text"]) for each in record["said"] if each["who"] == "lamp"]
    before = {"Air's": ("window_co2_glance", "cyan"), "What": ("build_empathy_lean", "red"),
              "Shoulders": ("breathe_478_wave", "blue"), "Goodnight.": ("quiet_dusk_settle", "warm")}
    assert [text.split()[0] for _, text in said] == list(before)
    for at, text in said:
        move, colour = before[text.split()[0]]
        moved = max(each["t"] for each in record["moves"] if each["body"] == move)
        lit = min(each["t"] for each in record["light"] if each["t"] >= moved - 0.5 and each.get("colour") == colour)
        assert moved < at and lit < at
        assert len(text.split()) <= 8


@pytest.mark.live
def test_nothing_happens_under_a_hand_and_nothing_is_bright_at_night(replay):
    _, record = replay
    push = next(step for step in STORY["steps"] if step["do"] == "push")
    held = push["at"] + 0.3, push["at"] + push["takes"]
    assert not [each for each in record["moves"] if held[0] < each["t"] < held[1]]
    night = next(step["at"] for step in STORY["steps"] if step["do"] == "clock") + 0.5
    levels = [each["level"] for each in record["light"] if each["t"] > night and each.get("on", True)]
    assert levels and max(levels) <= 2


@pytest.mark.live
def test_pai_env_check_passes(official_check, replay):
    out, err = official_check.communicate(timeout=300)
    assert official_check.returncode == 0, out + err
    assert "Warning" not in out, out
    good, weak = (int(word.split()[1]) for word in out.split("goals: ")[1].splitlines()[0].split(", "))
    assert good == 24 and weak < 10


def test_the_story_is_six_acts_in_two_minutes():
    acts = [step["caption"] for step in STORY["steps"] if step.get("caption", "").startswith("Act")]
    assert [act.split(".")[0] for act in acts] == [f"Act {number} of 6" for number in range(1, 7)]
    assert STORY["lasts"] == 120
    times = [step["at"] for step in STORY["steps"]]
    assert times == sorted(times) and times[-1] < 120


def test_every_move_a_goal_names_is_one_helio_has():
    named = {goal["is"]["name"] for goal in STORY["goals"] if "name" in goal.get("is", {})}
    assert named == set(MOVE_NAMES)


def test_the_story_crosses_both_air_thresholds():
    air = [step["co2_ppm"] for step in STORY["steps"] if step["do"] == "air"]
    config = Config.from_facts(CHALLENGE["facts"])
    assert air[0] > config.co2_high_ppm > config.co2_clear_ppm > air[-1]
    assert any(config.co2_clear_ppm < ppm < config.co2_high_ppm for ppm in air)  # the no nagging part


def test_the_starter_matches_and_the_folder_holds_only_its_own_files():
    assert json.loads((STUDIO / "starter" / "facts.json").read_text(encoding="utf-8")) == CHALLENGE["facts"]
    found = {path.relative_to(STUDIO).as_posix() for path in STUDIO.rglob("*") if path.is_file()}
    assert found == {
        "environment.json", "scene.json", "challenge.json", "physics.json", "picture.jpg", "room/helio-studio.ts",
        "starter/main.py", "starter/facts.json", "examples/good.py", "examples/weak.py",
    }


def test_the_picture_is_a_real_drawing():
    from PIL import Image

    with Image.open(STUDIO / "picture.jpg") as picture:
        assert picture.size == (1280, 720)
        small = picture.convert("RGB").resize((64, 36))
        assert len(small.quantize(64).getcolors()) > 40  # a blank capture has one or two
