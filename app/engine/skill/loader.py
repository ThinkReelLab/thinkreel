# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""技能加载器 - 支持渐进式披露

Skill loader supporting progressive disclosure.
"""
import os
from pathlib import Path
from typing import List, Dict

import yaml

from ..utility.logger import logger


class SkillLoader:
    """技能加载器

    实现渐进式披露：
    - 启动时只加载 YAML frontmatter（约几十 tokens）
    - 使用时 Agent 决定调用某个 Skill 后才加载完整 Markdown 内容

    Skill 本质上是一个包含 SKILL.md 描述文件和可选逻辑脚本的独立文件夹。

    Skill loader.

    Use progressive disclosure: load only YAML frontmatter (a few dozen tokens) at startup, then load full Markdown when the Agent chooses a Skill.

    A Skill is a separate directory containing SKILL.md and optional scripts.
    """

    def __init__(self, skills_dirs: List[str]):
        self.skills_dirs = skills_dirs
        self._skills_metadata: Dict[str, dict] = {}
        self._load_all_metadata()

    def _load_all_metadata(self):
        """加载所有 Skill 的元数据（仅 YAML frontmatter）

        Load metadata for all Skills (YAML frontmatter only).
        """
        for skills_dir in self.skills_dirs:
            if not os.path.exists(skills_dir):
                logger.warning(f"Skills directory not found: {skills_dir}")
                continue

            for skill_path in Path(skills_dir).iterdir():
                if skill_path.is_dir():
                    skill_md = skill_path / "SKILL.md"
                    if skill_md.exists():
                        metadata = self._parse_frontmatter(skill_md.read_text())
                        skill_name = metadata.get("name", skill_path.name)
                        self._skills_metadata[skill_name] = {
                            "path": str(skill_md),
                            "description": metadata.get("description", ""),
                            "name": skill_name,
                            "license": metadata.get("license", ""),
                        }
                        logger.debug(f"Loaded skill: {skill_name}")

    def _parse_frontmatter(self, content: str) -> dict:
        """解析 SKILL.md 的 YAML frontmatter

        Parse YAML frontmatter from SKILL.md.
        """
        metadata = {}
        if content.startswith("---"):
            parts = content.split("---", 2)
            if len(parts) >= 3:
                frontmatter = parts[1].strip()
                try:
                    metadata = yaml.safe_load(frontmatter) or {}
                except yaml.YAMLError:
                    for line in frontmatter.split("\n"):
                        if ":" in line:
                            key, val = line.split(":", 1)
                            metadata[key.strip()] = val.strip()
        return metadata

    def get_skill_descriptions(self) -> str:
        """获取所有技能的描述列表（用于注入系统提示）

        Get descriptions of all skills for system prompt injection.
        """
        if not self._skills_metadata:
            return ""

        descriptions = ["\n## Available Skills\n"]
        for name, meta in self._skills_metadata.items():
            descriptions.append(f"- **{name}**: {meta['description']}")
        return "\n".join(descriptions)

    def get_skills_dirs(self) -> List[str]:
        """获取技能目录列表（供 deepagents 使用）

        Get skill directories for deepagents.
        """
        return self.skills_dirs

    @property
    def has_skills(self) -> bool:
        return len(self._skills_metadata) > 0
