# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from enum import Enum
from typing import Optional, Dict, Any

from pydantic import BaseModel, Field


class EventType(Enum):
    """事件类型枚举，定义了系统中所有可能的事件类型

    Enumeration of all possible event types in the system.
    """
    # 生命周期类
    # Lifecycle events.
    # 运行开始
    # Run started.
    RUN_STARTED = 'RUN_STARTED'
    # 运行完成
    # Run finished.
    RUN_FINISHED = 'RUN_FINISHED'
    # 运行错误
    # Run error.
    RUN_ERROR = 'RUN_ERROR'
    # 步骤开始
    # Step started.
    STEP_STARTED = 'STEP_STARTED'
    # 步骤完成
    # Step finished.
    STEP_FINISHED = 'STEP_FINISHED'

    # 文本消息变更类
    # Text message change events.
    # 文本消息开始
    # Text message start.
    TEXT_MESSAGE_START = 'TEXT_MESSAGE_START'
    # 文本消息内容
    # Text message content.
    TEXT_MESSAGE_CONTENT = 'TEXT_MESSAGE_CONTENT'
    # 文本消息结束
    # Text message end.
    TEXT_MESSAGE_END = 'TEXT_MESSAGE_END'

    # 推理思考事件
    # Reasoning events.
    # 推理思考开始
    # Reasoning start.
    REASONING_MESSAGE_START = 'REASONING_MESSAGE_START'
    # 推理思考内容
    # Reasoning content.
    REASONING_MESSAGE_CONTENT = 'REASONING_MESSAGE_CONTENT'
    # 推理思考结束
    # Reasoning end.
    REASONING_MESSAGE_END = 'REASONING_MESSAGE_END'

    # HIL（Human-in-the-Loop 事件）
    # Human-in-the-loop (HIL) events.
    # HIL消息开始
    # HIL message start.
    HIL_MESSAGE_START = 'HIL_MESSAGE_START'
    # HIL消息内容
    # HIL message content.
    HIL_MESSAGE_CONTENT = 'HIL_MESSAGE_CONTENT'
    # HIL消息结束
    # HIL message end.
    HIL_MESSAGE_END = 'HIL_MESSAGE_END'

    # 文件事件类
    # File events.
    # 产物开始
    # Artifact start.
    ARTIFACT_START = 'ARTIFACT_START'
    # 产物内容
    # Artifact content.
    ARTIFACT_CONTENT = 'ARTIFACT_CONTENT'
    # 产物结束
    # Artifact end.
    ARTIFACT_END = 'ARTIFACT_END'

    # 工具调用类
    # Tool call events.
    # 工具调用开始
    # Tool call start.
    TOOL_CALL_START = 'TOOL_CALL_START'
    # 工具调用参数
    # Tool call arguments.
    TOOL_CALL_ARGS = 'TOOL_CALL_ARGS'
    # 工具调用结果
    # Tool call result.
    TOOL_CALL_RESULT = 'TOOL_CALL_RESULT'
    # 工具调用结束
    # Tool call end.
    TOOL_CALL_END = 'TOOL_CALL_END'

    # 状态事件类
    # State events.
    # 状态快照
    # State snapshot.
    STATE_SNAPSHOT = 'STATE_SNAPSHOT'

    # 自定义类
    # Custom events.
    # 自定义事件
    # Custom event.
    CUSTOM = 'CUSTOM'


class MessageRole(Enum):
    """消息角色枚举，定义了消息发送者的角色类型

    Message role enumeration defining sender roles.
    """
    # 用户
    # User.
    USER = 'user'
    # 助手
    # Assistant.
    ASSISTANT = 'assistant'
    # 系统
    # System.
    SYSTEM = 'system'
    # 工具
    # Tool.
    TOOL = 'tool'
    # 自定义
    # Custom.
    CUSTOM = 'custom'


class MessageStatus(Enum):
    """消息状态枚举，定义了消息的处理状态

    Message status enumeration defining processing states.
    """
    # 加载中
    # Loading.
    Loading = 'Loading'
    # 已开始
    # Started.
    Started = 'Started'
    # 已完成
    # Finished.
    Finished = 'Finished'
    # 错误
    # Error.
    Error = 'Error'


class StepStatus(Enum):
    """步骤状态枚举，定义了步骤的执行状态

    Step status enumeration defining execution states.
    """
    # 处理中
    # Processing.
    Processing = 'Processing'
    # 成功
    # Success.
    Success = 'Success'
    # 错误
    # Error.
    Error = 'Error'


class Event(BaseModel):
    """基础事件类，包含所有事件的通用字段

    Base event containing fields shared by all events.
    """
    type: str = Field(description="事件类型，使用 EventType 枚举值")
    threadId: str = Field(description="线程ID 会话线程的唯一标识符，用于区分不同的对话会话")
    runId: str = Field(description="运行ID 当前执行任务的唯一标识符")
    timestamp: int = Field(description="事件发生的时间戳（毫秒）")
    stepId: Optional[str] = Field(default=None, description="步骤ID（可选）")
    external: Optional[Dict[str, Any]] = Field(default=None, description="可选的扩展字段，用于存储额外的自定义数据")
