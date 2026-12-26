"""The skill: accepted by the real checker, safe on any lamp, and in step with the program."""

from __future__ import annotations

import json
import subprocess
import tomllib

import pai
import pytest
from conftest import ROBOT_LIMITS, SKILL, limits_named, pai_command
from pai.store import skillcheck

from helio.choreography import MOVE_NAMES
from helio.light_grammar import COLOURS
from helio.sensor_fusion import Config
from helio.voice_policy import LINES

RULES = tomllib.loads((SKILL / "skill.toml").read_text(encoding="utf-8"))
MOVES = sorted((SKILL / "moves").glob("*.json"))
TRIGGERS = {each["name"]: each for each in RULES["trigger"]}


@pytest.mark.live
def test_pai_skill_check_passes():
    done = subprocess.run([pai_command(), "skill", "check", str(SKILL)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "helio-companion: ok" in done.stdout


def fits(value, schema, root, where="skill.toml") -> list[str]:
    """What breaks the SDK's published schema, for the keywords that schema uses.

    pai skill check only checks the shape when jsonschema is installed. This always does.
    """
    import re

    while "$ref" in schema:
        schema = root["$defs"][schema["$ref"].rsplit("/", 1)[1]]
    wrong = []
    types = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}
    if kind := schema.get("type"):
        if not isinstance(value, types[kind]) or (isinstance(value, bool) and kind in ("integer", "number")):
            return [f"{where}: not {kind}"]
    if "enum" in schema and value not in schema["enum"] or "const" in schema and value != schema["const"]:
        wrong.append(f"{where}: {value!r} is not allowed")
    if "oneOf" in schema and sum(not fits(value, each, root, where) for each in schema["oneOf"]) != 1:
        wrong.append(f"{where}: fits none, or more than one, of its forms")
    if isinstance(value, dict):
        known = schema.get("properties", {})
        wrong += [f"{where}: needs {key}" for key in schema.get("required", []) if key not in value]
        for key, each in value.items():
            if key in known:
                wrong += fits(each, known[key], root, f"{where}.{key}")
            elif schema.get("additionalProperties") is False:
                wrong.append(f"{where}: no key {key}")
    elif isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            wrong.append(f"{where}: {len(value)} items")
        for index, each in enumerate(value):
            wrong += fits(each, schema.get("items", {}), root, f"{where}[{index}]")
    elif isinstance(value, str):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", len(value)):
            wrong.append(f"{where}: {len(value)} characters")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            wrong.append(f"{where}: {value!r} does not match")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if not schema.get("minimum", value) <= value <= schema.get("maximum", value):
            wrong.append(f"{where}: {value} is out of range")
    return wrong


def test_the_rules_fit_the_sdk_schema():
    schema = skillcheck.format_schema()
    assert fits(RULES, schema, schema) == []


@pytest.mark.parametrize("change", [{"colour": "magenta"}, {"level": 9}, {"glow": True}])
def test_the_schema_check_would_notice(change):
    schema = skillcheck.format_schema()
    broken = json.loads(json.dumps(RULES))
    next(step for step in broken["do"] if "light" in step)["light"].update(change)
    assert fits(broken, schema, schema)


@pytest.mark.parametrize("path", MOVES, ids=lambda path: path.stem)
def test_its_moves_are_safe_on_every_robot(path):
    move = json.loads(path.read_text(encoding="utf-8"))
    assert set(move) == {"name", "step_ms", "frames"}
    assert move["name"] == path.stem and path.stem in MOVE_NAMES
    assert move["frames"][0] == move["frames"][-1] == [0] * 5
    assert 1500 <= (len(move["frames"]) - 1) * move["step_ms"] <= 10000
    degrees = [[count * (-1 if joint == 0 else 1) * 360 / 4096 for joint, count in enumerate(frame)]
               for frame in move["frames"]]
    assert pai.move_counts(degrees) == move["frames"]
    for robot in ROBOT_LIMITS:
        limits = limits_named(robot)
        assert all(limits.allows(frame, tolerance=0.01) for frame in degrees), robot


def test_every_step_belongs_to_a_trigger_and_goes_body_light_voice():
    for name in TRIGGERS:
        kinds = [next(key for key in step if key != "on") for step in RULES["do"] if step["on"] == name]
        assert kinds == ["body", "light", "say"][:len(kinds)] and len(kinds) >= 2
    assert {step["on"] for step in RULES["do"]} == set(TRIGGERS)


def test_it_plays_only_the_moves_it_carries():
    played = {step["body"]["move"] for step in RULES["do"] if "body" in step}
    assert played == {path.stem for path in MOVES}


def test_it_keeps_the_program_thresholds_and_words():
    config = Config()
    assert TRIGGERS["stale_air"]["above"] == config.co2_high_ppm
    assert TRIGGERS["stale_air"]["rearm"]["below"] == config.co2_clear_ppm
    assert TRIGGERS["long_lean"]["above"] == config.slump_size
    assert TRIGGERS["long_lean"]["rearm"]["below"] == config.slump_clear_size
    assert TRIGGERS["long_lean"]["for"] == f"{config.slump_hold_s:.0f}s"
    said = {step["say"]["text"] for step in RULES["do"] if "say" in step}
    assert said == {LINES["air"].text, LINES["stretch"].text}


def test_it_is_silent_at_night_and_asks_for_no_more_than_it_uses():
    assert RULES["quiet"] == {"from": "22:00", "to": "07:00"}
    asked = {each["topic"] for each in (*RULES["trigger"], *RULES["while"])}
    assert set(RULES["permissions"]["topics"]) == asked
    assert "camera" not in RULES["permissions"]
    assert all(step["light"]["colour"] in COLOURS for step in RULES["do"] if "light" in step)
