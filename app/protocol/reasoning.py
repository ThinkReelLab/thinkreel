# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import Optional, Literal

from pydantic import Field

from app.protocol.event import Event


class ReasoningStart(Event):
    """推理思考开始事件类，继承自 Event
    {
      "type": "REASONING_MESSAGE_START",
      "timestamp": 1703123456789,
      "threadId": "thread_abc123",
      "runId": "run_def456",
      "messageId": "msg_jkl012",
      "role": "assistant",
      "name": "数据分析",
      "description": "对用户输入进行深度分析和推理",
      "external": {
        "analysis_type": "statistical",
        "complexity": "high"
      }
    }

    Reasoning-start event extending Event; name and description describe the analysis, with
    optional analysis type and complexity in external.
    """
    type: Literal['REASONING_MESSAGE_START'] = Field(default='REASONING_MESSAGE_START',
                                                     description="事件类型，固定为 'REASONING_MESSAGE_START'")
    messageId: str = Field(description="消息的唯一标识符")
    role: str = Field(default="assistant", description="消息角色，固定为 'assistant'")
    name: str = Field(description="推理思考的名称")
    description: Optional[str] = Field(default=None, description="可选的推理思考描述")


class ReasoningContent(Event):
    """推理思考内容事件类，继承自 Event
    {
      "type": "REASONING_MESSAGE_CONTENT",
      "timestamp": 1703123456790,
      "messageId": "reasoning_abc123",
      "role": "assistant",
      "name": "推理思考",
      "description": "AI助手的推理过程",
      "delta": "首先，我需要分析用户的问题..."
    }

    Reasoning-content event extending Event; delta carries the assistant's reasoning text.
    """
    type: Literal['REASONING_MESSAGE_CONTENT'] = Field(default='REASONING_MESSAGE_CONTENT',
                                                       description="事件类型，固定为 'REASONING_MESSAGE_CONTENT'")
    messageId: str = Field(description="消息的唯一标识符")
    role: str = Field(default="assistant", description="消息角色，固定为 'assistant'")
    name: str = Field(description="推理思考的名称")
    description: Optional[str] = Field(default=None, description="可选的推理思考描述")
    delta: str = Field(description="新增的推理思考内容片段")


class ReasoningEnd(Event):
    """推理思考结束事件类，继承自 Event
    {
      "type": "REASONING_MESSAGE_END",
      "timestamp": 1703123456890,
      "messageId": "reasoning_abc123",
      "role": "assistant",
      "name": "推理思考",
      "description": "AI助手的推理过程"
    }

    Reasoning-end event extending Event; see the example payload above.
    """
    type: Literal['REASONING_MESSAGE_END'] = Field(default='REASONING_MESSAGE_END',
                                                   description="事件类型，固定为 'REASONING_MESSAGE_END'")
    messageId: str = Field(description="消息的唯一标识符")
    role: str = Field(default="assistant", description="消息角色，固定为 'assistant'")
    name: str = Field(description="推理思考的名称")
    description: Optional[str] = Field(default=None, description="可选的推理思考描述")
