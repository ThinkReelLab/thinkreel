# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse


CHINESE_LANGUAGE_REMINDER = (
    "本轮所有用户可见的自然语言内容必须使用中文，包括工具调用前后的进度说明。"
    "不得沿用系统提示、工具结果、Skill 文档或示例中的英文叙述句；"
    "代码、命令、标识符、API 名称和必要的技术术语除外。"
)


class ChineseLanguageMiddleware(AgentMiddleware):
    """每次调用模型前强化中文输出要求。

    Reinforce Chinese output before every model call.
    """

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Any,
    ) -> ModelResponse:
        content_blocks = list(request.system_message.content_blocks)
        content_blocks.append({
            "type": "text",
            "text": CHINESE_LANGUAGE_REMINDER,
        })
        system_message = request.system_message.model_copy(
            update={"content": content_blocks},
        )
        return await handler(request.override(system_message=system_message))
