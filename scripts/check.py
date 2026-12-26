"""Check that this repository is fit to publish. Standard library only.

    python scripts/check.py

It compiles every Python file, reads every JSON and TOML file, and looks through every file git
tracks (or would track) for long dashes, home folder paths, personal details and secrets. It also
reads the commit messages. Prints each problem with its place, and exits 1 if there are any.
"""

from __future__ import annotations

import getpass
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Spelled so that this file does not contain what it looks for.
RULES = (
    ("em dash", re.compile(chr(0x2014))),
    ("en dash", re.compile(chr(0x2013))),
    ("home folder path", re.compile("/" + r"(?:Users|home)/")),
    ("home folder path", re.compile(r"[A-Za-z]:\\+" + r"Users\\", re.IGNORECASE)),
    ("email address", re.compile(r"[A-Za-z0-9._%+-]+@(?!users\.noreply\.github\.com)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    ("phone number", re.compile(r"(?<![\w.])(?:\+?1[ .-])?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?![\w.])")),
    ("private key", re.compile("-----BEGIN [A-Z ]*" + "PRIVATE KEY")),
    ("access token", re.compile(r"\b(?:gh[pousr]_|github_pat_|sk-|xox[abprs]-|AKIA)[A-Za-z0-9_-]{16,}")),
)
SHARED_ACCOUNTS = {"root", "user", "runner", "admin", "ubuntu", "build", "vscode", "codespace"}
IMAGES = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


def rules() -> tuple[tuple[str, re.Pattern[str]], ...]:
    """The rules, and this computer's own account name, which no file here has reason to hold."""
    try:
        account = getpass.getuser()
    except (KeyError, OSError):
        return RULES
    if len(account) < 5 or account.lower() in SHARED_ACCOUNTS:
        return RULES
    return (*RULES, ("this computer's account name", re.compile(rf"\b{re.escape(account)}\b", re.IGNORECASE)))


def git(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout


def files() -> list[Path]:
    """Every file git tracks, and every new one it does not ignore."""
    listed = git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
    return sorted({ROOT / name for name in listed if name and (ROOT / name).is_file()})


def scan(text: str) -> list[tuple[int, str]]:
    """(line, what) for every rule ``text`` breaks."""
    found = []
    for number, line in enumerate(text.splitlines(), start=1):
        found += [(number, what) for what, pattern in rules() if pattern.search(line)]
    return found


def check_file(path: Path) -> list[str]:
    where = path.relative_to(ROOT).as_posix()
    problems = [f"{where}: {what} in the file's name" for _, what in scan(where)]
    raw = path.read_bytes()
    if path.suffix.lower() in IMAGES:
        # Only what a camera or an editor may have written into it: pixels are not words.
        if b"Exif\0\0" in raw or b"http://ns.adobe.com/xap" in raw:
            problems.append(f"{where}: the picture carries metadata")
        return problems
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return [*problems, f"{where}: not UTF-8 text, and not a picture"]
    problems += [f"{where}:{line}: {what}" for line, what in scan(text)]
    try:
        if path.suffix == ".py":
            compile(text, where, "exec", dont_inherit=True)
        elif path.suffix == ".json":
            json.loads(text)
        elif path.suffix == ".toml":
            tomllib.loads(text)
    except (SyntaxError, ValueError) as error:
        problems.append(f"{where}: does not parse: {error}")
    return problems


def check_history() -> tuple[int, list[str]]:
    """How many commits there are, and what is wrong with their messages and authors."""
    try:
        log = git("log", "--format=%h%x1f%ae%x1f%ce%x1f%B%x1e")
    except subprocess.CalledProcessError:
        return 0, []  # nothing is committed yet
    problems, commits = [], [each.strip("\n") for each in log.split("\x1e") if each.strip()]
    for commit in commits:
        short, author, committer, message = commit.split("\x1f", 3)
        problems += [f"commit {short}: {what} in its message" for _, what in scan(message)]
        for address in {author, committer}:
            if not address.endswith("noreply.github.com"):
                problems.append(f"commit {short}: made with a personal email address")
    return len(commits), problems


def main() -> int:
    every = files()
    problems = [problem for path in every for problem in check_file(path)]
    commits, wrong = check_history()
    problems += wrong
    for problem in problems:
        print(problem)
    python = sum(path.suffix == ".py" for path in every)
    print(f"{len(every)} files ({python} Python) and {commits} commits checked: {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
