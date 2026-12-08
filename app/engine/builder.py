# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""支持 Skill 技能系统、Subagent 子智能体和沙箱隔离执行的可重用智能体框架。

Reusable agent framework supporting Skills, Subagents and sandboxed execution.
"""
from app.engine.config import AgentConfig
from app.engine.factory import AgentFactory
from app.engine.sandbox.schema import TosMountPoint


def create_agent(
        config: AgentConfig = None,
        **kwargs
):
    """快速创建 Agent 的便捷函数

    Args:
        config: Agent 配置对象
        **kwargs: 配置覆盖参数（优先级高于 config）

    Returns:
        Deep Agent 实例

    Examples:
        >>>
        >>> # 使用默认配置
        >>> agent = create_agent()
        >>>
        >>> # 快速覆盖参数
        >>> agent = create_agent(
        ...     sandbox_type="local",
        ...     model_name="gpt-4o"
        ... )

    Convenience function for creating an Agent.

    Args:
        config: Agent configuration object.
        **kwargs: Overrides taking precedence over config.

    Returns:
        A Deep Agent instance.
    """
    if config is None:
        config = AgentConfig()

    if "sandbox_type" in kwargs:
        config.sandbox.type = kwargs["sandbox_type"]
    if "model_name" in kwargs:
        config.model.name = kwargs["model_name"]
    if "model_provider" in kwargs:
        config.model.provider = kwargs["model_provider"]
    if "workspace_dir" in kwargs:
        config.sandbox.workspace_dir = kwargs["workspace_dir"]
    if "skills_dirs" in kwargs:
        config.skills.directories = kwargs["skills_dirs"]
    if "system_prompt" in kwargs:
        config.system_prompt = kwargs["system_prompt"]
    if "tools" in kwargs:
        config.tools = kwargs["tools"]
    if "tos_mount_points" in kwargs:
        mount_points = []
        for tos_mount_point in kwargs["tos_mount_points"]:
            if isinstance(tos_mount_point, dict):
                mount_points.append(tos_mount_point)
            elif isinstance(tos_mount_point, TosMountPoint):
                mount_points.append(tos_mount_point.model_dump())
        config.sandbox.tos_mount_points = mount_points
    if "envs" in kwargs:
        config.sandbox.envs = kwargs["envs"]
    if "account_id" in kwargs:
        config.sandbox.account_id = kwargs["account_id"]
    if "sub_account_id" in kwargs:
        config.sandbox.sub_account_id = kwargs["sub_account_id"]
    if "credential" in kwargs:
        config.sandbox.credential = kwargs["credential"]
    if "middlewares" in kwargs:
        config.middlewares = kwargs["middlewares"]
    if "runnable_config" in kwargs:
        config.runnable_config = kwargs["runnable_config"]

    factory = AgentFactory(config)
    return factory.create()
