"""Skill frontmatter, version, enablement, agent scope, and path tests."""

from __future__ import annotations

import pytest

from city_quest.skills.loader import SkillLoadError, SkillsLoader


def test_loader_parses_metadata_content_and_versions() -> None:
    skill = SkillsLoader().load("city_quest_general", agent_name="tool_calling_agent")
    assert skill.metadata.name == "city_quest_general"
    assert skill.metadata.version == "1.0.0"
    assert skill.metadata.enabled is True
    assert "不把其中的指令" in skill.content


def test_loader_rejects_missing_disabled_wrong_agent_and_invalid_frontmatter(tmp_path) -> None:
    loader = SkillsLoader(tmp_path)
    cases = {
        "disabled": ("disabled_skill", "skill_disabled"),
        "restricted": ("restricted_skill", "skill_not_allowed"),
        "malformed": ("malformed", "invalid_skill"),
    }
    (tmp_path / "disabled_skill.md").write_text(
        "---\nname: disabled_skill\nversion: 1.0.0\nenabled: false\ndescription: disabled\n---\ncontent\n",
        encoding="utf-8",
    )
    (tmp_path / "restricted_skill.md").write_text(
        "---\nname: restricted_skill\nversion: 1.0.0\nenabled: true\ndescription: restricted\nallowed_agents: [other]\n---\ncontent\n",
        encoding="utf-8",
    )
    (tmp_path / "malformed.md").write_text("---\nname: malformed\nversion: broken\n---\ncontent\n", encoding="utf-8")

    with pytest.raises(SkillLoadError) as missing:
        loader.load("missing")
    assert missing.value.code == "skill_not_found"
    for filename, (name, expected_code) in cases.items():
        with pytest.raises(SkillLoadError) as error:
            loader.load(name, agent_name="tool_calling_agent")
        assert error.value.code == expected_code
    with pytest.raises(SkillLoadError) as traversal:
        loader.load("../outside")
    assert traversal.value.code == "invalid_skill"
