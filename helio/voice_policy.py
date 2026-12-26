"""Voice last: what Helio may say, how short it is, and when it keeps quiet instead.

Helio speaks only after its body and its light have made the point. A line is at most eight
words. In quiet hours it is at most four, whoever worded it. The SDK's pai.say takes no volume, so a whisper here
means fewer words and nothing said unprompted that a light can say, not a quieter speaker.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

MOST_WORDS = 8
MOST_WHISPER_WORDS = 4


@dataclass(frozen=True)
class Line:
    """A line by day, and its whisper. ``whisper=None`` means the light says it at night."""

    text: str
    whisper: str | None = None

    def __post_init__(self) -> None:
        if not 1 <= words(self.text) <= MOST_WORDS:
            raise ValueError(f"a line is 1 to {MOST_WORDS} words: {self.text!r}")
        if self.whisper is not None and not 1 <= words(self.whisper) <= MOST_WHISPER_WORDS:
            raise ValueError(f"a whisper is 1 to {MOST_WHISPER_WORDS} words: {self.whisper!r}")


def words(text: str) -> int:
    return len(text.split())


LINES: Mapping[str, Line] = MappingProxyType({
    "air": Line("Air's getting heavy. Crack the window a little?"),
    "build_question": Line("What changed since it last passed?", "What changed last?"),
    "stretch": Line("Shoulders down. Look far away. Welcome back."),
    "goodnight": Line("Goodnight. The studio can wait.", "Goodnight."),
})


@dataclass
class VoicePolicy:
    """Decides whether a line may be said now. Answers to a person skip the budget."""

    gap_s: float = 20.0
    most_an_hour: int = 6

    def __post_init__(self) -> None:
        self._spoken: deque[float] = deque()

    def choose(self, line: Line, now: float, *, quiet: bool, held: bool, reply: bool = False) -> str | None:
        """The words to say, or None to stay quiet. Words returned count against the budget."""
        if held:
            return None
        text = line.whisper if quiet else line.text
        if text is None:
            return None
        if not reply:
            if not self.ready(now):
                return None
            self._spoken.append(now)
        return text

    def ready(self, now: float) -> bool:
        """Whether the budget has room for a line nobody asked for."""
        while self._spoken and now - self._spoken[0] >= 3600.0:
            self._spoken.popleft()
        if self._spoken and now - self._spoken[-1] < self.gap_s:
            return False
        return len(self._spoken) < self.most_an_hour


def most_words(quiet: bool) -> int:
    return MOST_WHISPER_WORDS if quiet else MOST_WORDS


def fit(text: str, whisper: str | None, quiet: bool) -> str | None:
    """The last gate before speech: ``text`` if it is short enough for this hour, else its whisper."""
    return text if words(text) <= most_words(quiet) else whisper


def status_line(co2_ppm: int | None, air_high: bool, build: str | None) -> Line:
    """One honest sentence or two about the air and the build, from what was last read."""
    air = "Air unknown." if co2_ppm is None else "Air is stale." if air_high else "Air is good."
    work = {
        "passed": "Build passed.",
        "failed": "Build failed.",
        "running": "Build is running.",
    }.get(build or "", "No build yet.")
    if build == "failed":
        whisper = "Build failed."
    elif air_high:
        whisper = "Stale air."
    else:
        whisper = "No news yet." if co2_ppm is None and build is None else "All calm."
    return Line(f"{air} {work}", whisper)


def tidy_question(text: object, fallback: str) -> str:
    """A model's question, kept only if it is one short question. Otherwise the written one."""
    if not isinstance(text, str):
        return fallback
    said = " ".join(text.split()).strip("\"'")
    short = 1 <= words(said) <= MOST_WORDS
    single = said.endswith("?") and not any(mark in said[:-1] for mark in "?!.")
    return said if short and single and said.isprintable() else fallback
