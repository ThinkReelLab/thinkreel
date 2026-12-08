# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import TypedDict

from langchain_core.messages import ToolCall


class Message(TypedDict, total=False):
    role: str
    content: str
    reasoning_content: str
    current_content_chunk: str
    current_reasoning_chunk: str
    tool_calls: list[ToolCall]
    # 下面两个是tool call的字段
    # The following two fields belong to tool calls.
    tool_call_id: str
    name: str


class MessageState(Message, total=False):
    total_tokens: int
