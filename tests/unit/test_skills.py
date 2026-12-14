"""Skills: SKILL.md files with front matter, loaded by name (03 §4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from m365_assistant.agent.skills import SKILLS_DIR, SkillError, load_skill, parse_skill

GOOD = "---\nname: demo\ndescription: A demo skill. Use for tests.\n---\n\n# Demo\n\nDo the thing.\n"


def test_parse_a_skill(tmp_path: Path) -> None:
    skill = parse_skill(GOOD.replace("\n", "\r\n"), tmp_path / "demo")
    assert (skill.name, skill.description) == ("demo", "A demo skill. Use for tests.")
    assert skill.body == "# Demo\n\nDo the thing."


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("# No front matter", "no front matter"),
        ("---\nname: demo\n---\nbody", "name and a description"),
        (GOOD.replace("name: demo", "name: other"), "folder of the same name"),
    ],
)
def test_bad_skills_are_refused(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(SkillError, match=message):
        parse_skill(text, tmp_path / "demo")


def test_references_stay_inside_the_skill(tmp_path: Path) -> None:
    folder = tmp_path / "demo"
    (folder / "references").mkdir(parents=True)
    (folder / "references" / "style.md").write_text("Be brief.", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")
    skill = parse_skill(GOOD, folder)
    assert skill.reference("references/style.md") == "Be brief."
    with pytest.raises(SkillError, match="outside"):
        skill.reference("../secret.txt")


def test_unknown_skill(tmp_path: Path) -> None:
    with pytest.raises(SkillError, match="no skill named"):
        load_skill("nothing-here", tmp_path)


def test_every_skill_in_the_repo_loads() -> None:
    names = sorted(path.parent.name for path in SKILLS_DIR.glob("*/SKILL.md"))
    assert {"plan-request", "draft-email"} <= set(names)
    for name in names:
        skill = load_skill(name)
        assert len(skill.description) <= 300, name
        assert "Output" in skill.body, name
