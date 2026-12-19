"""Safe Markdown Skill loader with validated frontmatter and version metadata."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

SkillErrorCode = Literal["skill_not_found", "invalid_skill", "skill_disabled", "skill_not_allowed"]


class SkillLoadError(Exception):
    """Safe Skill loading failure with a stable code for traces and tests."""

    def __init__(self, code: SkillErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class SkillMetadata(BaseModel):
    """Frontmatter contract shared by all runtime Skills."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=80)
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    enabled: bool = True
    description: str = Field(min_length=1, max_length=500)
    allowed_agents: list[str] = Field(default_factory=lambda: ["*"])
    tags: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("name")
    @classmethod
    def require_skill_slug(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", value):
            raise ValueError("Skill name must be a lowercase slug")
        return value


@dataclass(frozen=True)
class SkillDocument:
    """Validated Skill metadata and Markdown instructions supplied to an Agent."""

    metadata: SkillMetadata
    content: str


class SkillsLoader:
    """Load local Markdown Skills without interpreting or executing their content."""

    _SAFE_NAME = re.compile(r"^[a-z][a-z0-9_-]*$")

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or Path(__file__).resolve().parent).resolve()

    def load(self, name: str, *, agent_name: str | None = None) -> SkillDocument:
        """Parse one versioned Markdown Skill and enforce its enabled/agent policy."""
        if not self._SAFE_NAME.fullmatch(name):
            raise SkillLoadError("invalid_skill", "Skill name is not a valid slug.")
        path = (self.root / f"{name}.md").resolve()
        if path.parent != self.root:
            raise SkillLoadError("invalid_skill", "Skill path must remain inside the configured Skill directory.")
        try:
            source = path.read_text(encoding="utf-8")
        except FileNotFoundError as error:
            raise SkillLoadError("skill_not_found", f"Skill '{name}' was not found.") from error
        metadata, content = self._parse(source)
        if metadata.name != name:
            raise SkillLoadError("invalid_skill", "Skill frontmatter name does not match its file name.")
        if not metadata.enabled:
            raise SkillLoadError("skill_disabled", f"Skill '{name}' is disabled.")
        if agent_name and "*" not in metadata.allowed_agents and agent_name not in metadata.allowed_agents:
            raise SkillLoadError("skill_not_allowed", f"Skill '{name}' is not enabled for this Agent.")
        return SkillDocument(metadata=metadata, content=content)

    def load_many(self, names: list[str], *, agent_name: str | None = None) -> list[SkillDocument]:
        """Load Skills in declared order and reject accidental duplicates."""
        if len(names) != len(set(names)):
            raise SkillLoadError("invalid_skill", "A Skill cannot be loaded more than once in one Agent run.")
        return [self.load(name, agent_name=agent_name) for name in names]

    @staticmethod
    def _parse(source: str) -> tuple[SkillMetadata, str]:
        if not source.startswith("---\n"):
            raise SkillLoadError("invalid_skill", "Markdown Skill must begin with YAML frontmatter.")
        parts = source.split("---", maxsplit=2)
        if len(parts) != 3 or not parts[1].strip():
            raise SkillLoadError("invalid_skill", "Markdown Skill frontmatter is incomplete.")
        try:
            raw_metadata = yaml.safe_load(parts[1])
            metadata = SkillMetadata.model_validate(raw_metadata)
        except (yaml.YAMLError, ValidationError, TypeError) as error:
            raise SkillLoadError("invalid_skill", "Markdown Skill frontmatter failed validation.") from error
        content = parts[2].strip()
        if not content:
            raise SkillLoadError("invalid_skill", "Markdown Skill content cannot be empty.")
        return metadata, content
