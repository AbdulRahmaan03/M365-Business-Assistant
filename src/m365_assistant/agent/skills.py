"""Load job instructions from skills/<name>/SKILL.md (Agent Skills format, 03 §4).

A skill is a folder with a SKILL.md that starts with front matter (name and description). The planner sees only
names and descriptions; a workflow loads the body of the skill it runs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from ..config import REPO_ROOT

SKILLS_DIR = REPO_ROOT / "skills"
_FRONT_MATTER = re.compile(r"\A---\n(?P<meta>.*?)\n---\n(?P<body>.*)\Z", re.DOTALL)


class SkillError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    description: str
    body: str
    folder: Path

    def reference(self, relative: str) -> str:
        """A reference file from the skill's folder, loaded only when a rule asks for it."""
        path = (self.folder / relative).resolve()
        if self.folder.resolve() not in path.parents:
            raise SkillError(f"{relative!r} is outside the {self.name} skill")
        return path.read_text(encoding="utf-8")


def parse_skill(text: str, folder: Path) -> Skill:
    match = _FRONT_MATTER.match(text.replace("\r\n", "\n"))
    if not match:
        raise SkillError(f"{folder.name}/SKILL.md has no front matter")
    meta: dict[str, str] = {}
    for line in match["meta"].splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip()
    name, description = meta.get("name"), meta.get("description")
    if not name or not description:
        raise SkillError(f"{folder.name}/SKILL.md needs a name and a description")
    if name != folder.name:
        raise SkillError(f"skill {name!r} must live in a folder of the same name, not {folder.name!r}")
    return Skill(name, description, match["body"].strip(), folder)


@cache
def load_skill(name: str, root: Path = SKILLS_DIR) -> Skill:
    folder = root / name
    path = folder / "SKILL.md"
    if not path.is_file():
        raise SkillError(f"no skill named {name!r} in {root}")
    return parse_skill(path.read_text(encoding="utf-8"), folder)
