# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import copy
import logging
from typing import Any, TypedDict

from langgraph.graph import MessagesState

from app.engine.schema import Message

logger = logging.getLogger(__name__)

class UserMessage(TypedDict, total=False):
    user_input: str
    user_attitude: str
    user_intent: dict

# 每一个User turn包含多个agent turn，用户问一次，agent其实循环了多次，这里记录原始的轮次
# Each user turn includes multiple agent turns; record the original user turn even when the agent
# loops repeatedly.
class RawSubTurnMessage(TypedDict, total=False):
    role: str
    content: str
    tool_calls: list[dict]
    # 下面两个是tool call的字段
    # The following two fields belong to tool calls.
    tool_call_id: str
    name: str

class AssistantMessage(TypedDict, total=False):
    event_contents: Any
    deep_reasoning: str
    raw_msgs: list[RawSubTurnMessage]
    response_content: str

class Conversation(TypedDict, total=False):
    role: str
    content: UserMessage | AssistantMessage
    message_id: str
    message_index: int
    is_like: bool | None

class SessionMemoryState(MessagesState):
    user_id: str
    session_id: str | None
    current_input: str
    current_user_attitude: str
    current_output: str
    message_id: str
    received_msg_id: str | None
    # 格式: [{"role": "user", "content": "..."}, ...]
    # Format: [{"role": "user", "content": "..."}, ...].
    conversation_history: list[Conversation]
    # 检索到的记忆
    # Retrieved memories.
    retrieved_memories: list[dict[str, Any]]
    # 额外的元数据
    # Additional metadata.
    metadata: dict[str, Any]
    online_search_enabled: bool
    verbose: bool = True
    need_session_memory: bool = True
    # 如果有前置的agent，可能不需要处理input的存储，因为别的已经存过了
    # A preceding agent may have already saved the input, so storing it again may be unnecessary.
    need_handle_input: bool = True

class SessionUtils:
    # 对于assistant的回答精简一下
    # Condense assistant responses.
    @staticmethod
    def simplify_conversation(state: SessionMemoryState, limit: int = 6) -> list[Conversation]:
        latest_n: list[Conversation] = copy.deepcopy(state["conversation_history"][-limit:])
        for conversation in latest_n:
            conversation.pop("message_id", None)
            if conversation.get("role") == "assistant":
                conversation["content"].pop("event_contents", None)
                conversation["content"].pop("deep_reasoning", None)
                conversation["content"].pop("raw_msgs", None)
                if not conversation["content"].get("response_content") or len(conversation["content"]["response_content"]) <= 600:
                    continue
                conversation["content"]["response_content"] = (conversation["content"]["response_content"][:300] + "..." +
                                                               conversation["content"]["response_content"][-300:])
            elif conversation.get("role") == "user":
                conversation["content"].pop("user_attitude", None)
                conversation["content"].pop("user_intent", None)
                if not conversation["content"].get("user_input") or len(conversation["content"]["user_input"]) <= 600:
                    continue
                conversation["content"]["user_input"] = (conversation["content"]["user_input"][:300] + "..." +
                                                         conversation["content"]["user_input"][-300:])

        return latest_n

    @staticmethod
    async def fill_memories(state: SessionMemoryState, memory_manager=None):
        try:
            if memory_manager:
                memories = await memory_manager.retrieve_memories(
                    state.get("user_id"), state.get("current_input", ""))
                state["retrieved_memories"] = memories or []
        except Exception as e:
            logger.exception("Failed to get memories: %s", e)
            return []

    @staticmethod
    def conversation_to_message(conversation: Conversation) -> Message | None:
        if not conversation:
            return None
        if conversation["role"] == "user":
            return Message(role="user", content=conversation["content"].get("user_input", ""))
        elif conversation["role"] == "assistant":
            return Message(role="assistant", content=conversation["content"].get("response_content", ""))
        else:
            return None

    @staticmethod
    def conversation_to_raw_messages(conversations: list[Conversation],
                                     message_limit: int = 6, single_message_length: int = 8000) -> list[Message] | None:
        result = []
        if not conversations:
            return result
        for conversation in conversations[-message_limit:]:
            if conversation["role"] == "user":
                result.append(Message(role="user", content=conversation["content"].get("user_input", "")))
                continue
            if conversation["role"] != "assistant":
                continue
            if not conversation["content"].get("raw_msgs"):
                result.append(Message(role="assistant", content=conversation["content"].get("response_content", "")))
                continue
            for msg in conversation["content"]["raw_msgs"]:
                if msg["role"] == "assistant":
                    result.append(Message(
                        role=msg.get("role"),
                        content=msg.get("content"),
                        tool_calls=msg.get("tool_calls"),
                    ))
                elif msg["role"] == "tool":
                    content = msg.get("content")
                    if len(content) > single_message_length:
                        content = content[:single_message_length] + "...(truncated cause content too long)"
                    result.append(Message(
                        role=msg.get("role"),
                        content=content,
                        tool_call_id=msg.get("tool_call_id"),
                        name=msg.get("name"),
                    ))
        return result

    @staticmethod
    async def async_start_select_memory(state: SessionMemoryState, memory_manager=None):
        await SessionUtils.fill_memories(state, memory_manager)
