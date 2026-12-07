# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import Optional, Literal, Any

from pydantic import Field

from app.protocol.event import Event


class Custom(Event):
    """自定义事件类，继承自 Event
    {"threadId":"th_1","runId":"run_1","timestamp":1749575567815,"type":"CUSTOM", delta: {type: "form", content: {Form格式的表单内容}}}

    Custom event extending Event. The example carries a form payload in delta.content.
    """
    type: Literal['CUSTOM'] = Field(
        default='CUSTOM',
        description="事件类型，固定为 'CUSTOM'"
    )
    id: str = Field(description="自定义事件的唯一标识符")
    messageId: str = Field(description="消息的唯一标识符")
    name: str = Field(description="自定义事件的名称")
    delta: Any = Field(description="自定义事件的数据内容（可以是任意类型）")
    description: Optional[str] = Field(default=None, description="可选的事件描述")
