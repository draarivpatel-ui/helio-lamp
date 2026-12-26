"""Write the files that are made from helio/, so nothing is ever copied by hand.

    python scripts/bundle.py            write them
    python scripts/bundle.py --check    fail if any is out of date

environments/helio-studio/examples/good.py is the whole package joined into one file, because a
practice runs a single main.py with nothing beside it but its facts. The room therefore scores the
same Helio that runs on a lamp.

skills/helio-companion/moves/ holds the skill's recorded moves. A recorded move cannot be planned
for the lamp it lands on, so these are planned once inside the tightest limits the SDK's own
sample robots have: almost no head roll, a head that barely looks down, and a shorter turn.
"""

from __future__ import annotations

import ast
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helio.choreography import build  # noqa: E402
from helio.kinematics import JointLimits  # noqa: E402

SKILL = ROOT / "skills" / "helio-companion"
SKILL_LIMITS = JointLimits((-1.3, 0.0, -13.0, -30.0, -30.0), (13.0, 0.0, 13.0, 30.0, 30.0), "any lamp")
TARGET = ROOT / "environments" / "helio-studio" / "examples" / "good.py"
MODULES = ("kinematics", "choreography", "light_grammar", "voice_policy", "sensor_fusion", "main")
HEADER = '''"""Helio in one file, joined from helio/ by scripts/bundle.py. Edit helio/ and join it again."""

from __future__ import annotations

'''


def bundle() -> str:
    plain: set[str] = set()
    named: dict[str, set[str]] = {}
    bodies: list[str] = []
    taken: dict[str, str] = {}
    for module in MODULES:
        source = (ROOT / "helio" / f"{module}.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        lines = source.splitlines()
        cut: set[int] = set()
        renames: dict[str, str] = {}
        for index, node in enumerate(tree.body):
            docstring = index == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("helio."):
                renames.update({each.asname: each.name for each in node.names if each.asname})
            elif isinstance(node, ast.ImportFrom) and node.module == "__future__":
                pass
            elif isinstance(node, ast.Import):
                plain.update(each.name for each in node.names)
            elif isinstance(node, ast.ImportFrom):
                named.setdefault(node.module or "", set()).update(each.name for each in node.names)
            elif not docstring and not _finds_package(node):
                for name in _names(node):
                    if taken.setdefault(name, module) != module:
                        raise SystemExit(f"{name} is defined in both {taken[name]}.py and {module}.py")
                continue
            cut.update(range(node.lineno - 1, node.end_lineno or node.lineno))
        if renames:
            raise SystemExit(f"{module}.py renames an import, which a joined file cannot: {renames}")
        body = "\n".join(line for number, line in enumerate(lines) if number not in cut).strip("\n")
        bodies.append(f"# {'-' * 20} helio/{module}.py {'-' * 20}\n\n{body}\n")
    top = [f"import {name}" for name in sorted(plain - {"pai"})]
    top += [f"from {module} import {', '.join(sorted(names))}" for module, names in sorted(named.items())]
    return HEADER + "\n".join([*top, "", "import pai", "", ""]) + "\n" + "\n\n".join(bodies)


def _finds_package(node: ast.stmt) -> bool:
    """main.py's opening block, which lets it find its neighbours. One file has none."""
    return isinstance(node, ast.If) and ast.unparse(node.test) == "not __package__"


def _names(node: ast.stmt) -> list[str]:
    if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        return [node.name]
    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
    return [each.id for target in targets for each in ast.walk(target) if isinstance(each, ast.Name)]


def skill_moves() -> dict[Path, str]:
    """Each move the skill's rules play, as the file the robot reads it from."""
    rules = tomllib.loads((SKILL / "skill.toml").read_text(encoding="utf-8"))
    names = sorted({step["body"]["move"] for step in rules["do"] if "move" in step.get("body", {})})
    files = {}
    for name in names:
        clip = build(name, SKILL_LIMITS)
        frames = ",\n    ".join(json.dumps(frame) for frame in clip.counts())
        files[SKILL / "moves" / f"{name}.json"] = (
            f'{{\n  "name": "{name}",\n  "step_ms": {clip.step_ms},\n  "frames": [\n    {frames}\n  ]\n}}\n'
        )
    return files


def outputs() -> dict[Path, str]:
    return {TARGET: bundle(), **skill_moves()}


def main() -> int:
    made = outputs()
    extra = sorted(set((SKILL / "moves").glob("*.json")) - set(made))
    if "--check" in sys.argv[1:]:
        stale = [path for path, text in made.items() if not path.is_file() or path.read_text("utf-8") != text]
        for path in [*stale, *extra]:
            print(f"{path.relative_to(ROOT).as_posix()} is out of date: run python scripts/bundle.py")
        if not stale and not extra:
            print(f"{len(made)} generated files match helio/")
        return 1 if stale or extra else 0
    for path in extra:
        path.unlink()
    for path, text in made.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
