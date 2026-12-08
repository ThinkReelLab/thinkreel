# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""子智能体定义 - 支持用户自定义

Subagent definitions supporting user customization.
"""
from typing import List, Dict, Any, Optional, Callable
from pydantic import BaseModel, Field


class SubagentSpec(BaseModel):
    """子智能体规范 - 用户可自定义

    User-customizable subagent specification.
    """
    name: str = Field(..., description="子智能体名称")
    description: str = Field(..., description="子智能体描述，用于主智能体判断何时调用")
    system_prompt: str = Field(..., description="子智能体系统提示词")
    tools: List[str] = Field(default_factory=list, description="工具列表（工具名称）")
    skills_dirs: Optional[List[str]] = Field(default=None, description="技能目录")
    model: Optional[str] = Field(default=None, description="专用模型（可选）")

    def to_deepagents_format(self) -> Dict[str, Any]:
        """转换为deepagents框架格式

        Convert to the deepagents framework format.
        """
        result = {
            "name": self.name,
            "description": self.description,
            "system_prompt": self.system_prompt,
        }
        if self.tools:
            result["tools"] = self.tools
        if self.skills_dirs:
            result["skills"] = self.skills_dirs
        return result


class SubagentRegistry:
    """子智能体注册中心 - 支持动态注册和发现

    Subagent registry supporting dynamic registration and discovery.
    """

    _instance = None
    _subagents: Dict[str, SubagentSpec] = {}

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def register(self, spec: SubagentSpec) -> None:
        """注册子智能体

        Register a subagent.
        """
        self._subagents[spec.name] = spec

    def register_from_dict(self, data: Dict[str, Any]) -> None:
        """从字典注册子智能体

        Register a subagent from a dictionary.
        """
        spec = SubagentSpec(**data)
        self.register(spec)

    def get(self, name: str) -> Optional[SubagentSpec]:
        """获取子智能体

        Get a subagent.
        """
        return self._subagents.get(name)

    def list_all(self) -> List[SubagentSpec]:
        """列出所有子智能体

        List all subagents.
        """
        return list(self._subagents.values())

    def clear(self) -> None:
        """清空注册表

        Clear the registry.
        """
        self._subagents.clear()

    def to_deepagents_format(self) -> List[Dict[str, Any]]:
        """转换为deepagents格式

        Convert to deepagents format.
        """
        return [spec.to_deepagents_format() for spec in self._subagents.values()]


# 全局注册中心实例
# Global registry instance.
subagent_registry = SubagentRegistry()


def register_subagent(name: str, description: str, system_prompt: str, **kwargs):
    """装饰器：注册子智能体

    Decorator for registering a subagent.
    """
    def decorator(func: Callable) -> Callable:
        spec = SubagentSpec(
            name=name,
            description=description,
            system_prompt=system_prompt,
            **kwargs
        )
        subagent_registry.register(spec)
        return func
    return decorator


# 预定义子智能体
# Predefined subagents.
def register_default_subagents():
    """注册默认子智能体

    Register default subagents.
    """
    from app.prompt.loader import load

    # 编剧子智能体
    # Screenwriting subagent.
    subagent_registry.register(SubagentSpec(
        name="screenwriter",
        description="长文整理、剧本改编、分集与叙事节奏",
        system_prompt=load("agentic/screenwriter.md"),
        tools=["inspect_project", "read_production_notes"],
    ))

    # 视觉导演
    # Visual director.
    subagent_registry.register(SubagentSpec(
        name="visual-director",
        description="角色场景、视觉隐喻、参考素材一致性与分镜",
        system_prompt=load("agentic/visual_director.md"),
        tools=["inspect_project", "read_production_notes"],
    ))

    # 后期专家
    # Post-production specialist.
    subagent_registry.register(SubagentSpec(
        name="post-producer",
        description="视频提示词、分段生成、剪辑、字幕和音频处理",
        system_prompt=load("agentic/post_producer.md"),
        tools=["inspect_project", "read_production_notes"],
    ))


# 初始化默认子智能体
# Initialize default subagents.
register_default_subagents()
