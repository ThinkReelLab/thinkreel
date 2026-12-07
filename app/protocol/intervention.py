# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import Optional, Literal

from pydantic import Field

from app.protocol.event import Event


class InterventionStart(Event):
    """人工介入消息开始事件类，继承自 Event
    {
      "type": "HIL_MESSAGE_START",
      "timestamp": 1703123456789,
      "messageId": "hil_msg_abc123",
      "role": "assistant",
      "name": "Human-in-the-Loop",
      "description": "需要人工干预的消息"
    }

    Human-intervention message start event extending Event; see the example payload above.
    """
    type: Literal['HIL_MESSAGE_START'] = Field(
        default='HIL_MESSAGE_START',
        description="事件类型，固定为 'HIL_MESSAGE_START'"
    )
    messageId: str = Field(description="消息的唯一标识符")
    role: Literal["assistant"] = Field(
        default="assistant",
        description="消息角色，固定为 'assistant'"
    )
    name: str = Field(description="消息名称")
    description: Optional[str] = Field(default=None, description="可选的消息描述")


class InterventionContent(Event):
    """人工介入消息内容事件类，继承自 Event
    {
      "type": "HIL_MESSAGE_CONTENT",
      "timestamp": 1703123456790,
      "messageId": "hil_msg_abc123",
      "role": "assistant",
      "name": "Human-in-the-Loop",
      "description": "需要人工干预的消息",
      "delta": "请"
    }

    Human-intervention message content event extending Event; delta carries the streamed content.
    """
    type: Literal['HIL_MESSAGE_CONTENT'] = Field(
        default='HIL_MESSAGE_CONTENT',
        description="事件类型，固定为 'HIL_MESSAGE_CONTENT'"
    )
    messageId: str = Field(description="消息的唯一标识符")
    role: Literal["assistant"] = Field(
        default="assistant",
        description="消息角色，固定为 'assistant'"
    )
    name: str = Field(description="消息名称")
    description: Optional[str] = Field(default=None, description="可选的消息描述")
    delta: str = Field(description="新增的文本内容片段")


class InterventionEnd(Event):
    """人工介入消息结束事件类，继承自 Event
    {
      "type": "HIL_MESSAGE_END",
      "timestamp": 1703123456890,
      "messageId": "hil_msg_abc123",
      "role": "assistant",
      "name": "Human-in-the-Loop",
      "description": "需要人工干预的消息"
    }

    Human-intervention message end event extending Event; see the example payload above.
    """
    type: Literal['HIL_MESSAGE_END'] = Field(
        default='HIL_MESSAGE_END',
        description="事件类型，固定为 'HIL_MESSAGE_END'"
    )
    messageId: str = Field(description="消息的唯一标识符")
    role: Literal["assistant"] = Field(
        default="assistant",
        description="消息角色，固定为 'assistant'"
    )
    name: str = Field(description="消息名称")
    description: Optional[str] = Field(default=None, description="可选的消息描述")
