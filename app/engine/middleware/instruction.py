# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel


from langchain.agents.middleware import AgentMiddleware


class InstructionMiddleware(AgentMiddleware):
    """自定义指令中间件

    动态注入额外的系统指令。

    Custom instruction middleware.

    Dynamically inject additional system instructions.
    """

    def __init__(self, extra_instructions: str):
        self.extra_instructions = extra_instructions

    async def modify_system_prompt(self, system_prompt: str) -> str:
        """修改系统提示词

        Update the system prompt.
        """
        return system_prompt + "\n\n" + self.extra_instructions
