"""The repository itself: clean to publish, and nothing generated out of date."""

from __future__ import annotations

import ast
import subprocess
import sys

import pytest
from conftest import ROOT

sys.path.insert(0, str(ROOT / "scripts"))

import bundle  # noqa: E402
import check  # noqa: E402


def run(script, *arguments):
    return subprocess.run([sys.executable, str(ROOT / "scripts" / script), *arguments], capture_output=True, text=True,
                          timeout=60)


def test_the_repository_is_clean():
    done = run("check.py")
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip().endswith("0 problems")


@pytest.mark.parametrize(
    "text, what",
    [("a" + chr(0x2014) + "b", "em dash"), ("1" + chr(0x2013) + "2", "en dash"),
     ("/" + "Users/someone/x", "home folder path"), ("/" + "home/someone/x", "home folder path"),
     ("C:" + "\\Users\\someone", "home folder path"), ("someone" + "@" + "example.com", "email address"),
     ("call 415" + "-555-0100", "phone number"), ("ghp" + "_" + "a1" * 12, "access token")],
)
def test_the_scan_finds_what_it_should(text, what):
    assert what in [found for _, found in check.scan(f"fine\n{text}\n")]
    assert check.scan(f"fine\n{text}\n")[0][0] == 2


@pytest.mark.parametrize("text", ["a - b", "/usr/bin", "1.0.0", "4:7:8", "@pytest.fixture", "0.1.113", "[1, 200, 3000]"])
def test_the_scan_leaves_ordinary_text_alone(text):
    assert check.scan(text) == []


def test_generated_files_match_the_package():
    done = run("bundle.py", "--check")
    assert done.returncode == 0, done.stdout


def test_the_joined_file_defines_everything_once():
    names = [name for node in ast.parse(bundle.bundle()).body for name in bundle._names(node)]
    assert len(names) == len(set(names)) and {"plan", "StudioMind", "Helio", "main"} <= set(names)


def test_the_package_has_no_stubs():
    for path in (ROOT / "helio").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not any(word in text for word in ("TODO", "FIXME", "NotImplemented")), path.name


def test_the_license_and_readme_are_there():
    assert (ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License\n\nCopyright (c) 2026 draarivpatel-ui\n")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "AI coding assistants helped design, implement, and test this project" in readme
    for command in ("pip install physical-ai-sdk", "pai env open", "pai env check", "pai skill check", "pytest"):
        assert command in readme
