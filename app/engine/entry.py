# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""原 create_agent 入口兼容；不依赖外部 EMR wheel。

Compatibility entry point for the original create_agent without an external EMR wheel
dependency.
"""
from app.engine.config import AgentConfig
from app.engine.factory import AgentFactory


def create_agent(config=None, *, llm=None, checkpointer=None, backend=None):
    return AgentFactory(config or AgentConfig(), llm=llm, checkpointer=checkpointer, backend=backend).create()
