# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import json
import logging
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import StateT
from langchain_core.messages import AIMessage, ToolCall, ToolMessage, BaseMessage
from langgraph.runtime import Runtime
from langgraph.typing import ContextT

from app.artifact.artifact_store import ArtifactStore
from app.artifact.artifact_tools import COMPACT_TOOL_NAME, ToolCallResultCompactTool

logger = logging.getLogger(__name__)


class CompactionMiddleware(AgentMiddleware):
    """拦截 tool_call_result_compact 调用并重写消息历史的中间件。

    Middleware that intercepts tool_call_result_compact invocations and rewrites message history.
    """

    def __init__(self, artifact_store: ArtifactStore):
        super().__init__()
        self._artifact_store = artifact_store

    async def aafter_model(
        self, state: StateT, runtime: Runtime[ContextT]
    ) -> StateT:
        last_msg: AIMessage = state["messages"][-1]
        tool_calls: list[ToolCall] = last_msg.tool_calls
        if not tool_calls:
            return state
        for tool_call in tool_calls:
            if tool_call.get("name") != COMPACT_TOOL_NAME:
                continue
            args = tool_call.get("args", {})
            compact_result = await ToolCallResultCompactTool(self._artifact_store).arun(args)
            attachment_id = args.get("attachment_id", "")
            messages = state.get("messages", [])
            i, msg = self.find_msg_with_attachment_id(messages, attachment_id)
            if i == -1:
                continue
            msg.content = json.dumps(compact_result)
            messages[i] = msg
        return state

    def find_msg_with_attachment_id(self, messages: list[BaseMessage], attachment_id: str) -> tuple[int, ToolMessage|None]:
        for i in range(len(messages) - 1, -1, -1):
            msg = messages[i]
            if not isinstance(msg, ToolMessage):
                continue
            msg_content = msg.content
            if not isinstance(msg_content, str):
                continue
            if attachment_id in msg_content:
                return i, msg
        return -1, None

    async def awrap_tool_call(
        self,
        request: Any,
        handler: Any,
    ) -> ToolMessage | Any:
        tool_call = request.tool_call
        tool_name = tool_call.get("name", "")

        if tool_name != COMPACT_TOOL_NAME:
            return await handler(request)

        tool_call_id = tool_call.get("id", "")
        args = tool_call.get("args", {})
        attachment_id = args.get("attachment_id", "")

        messages = request.state.get("messages", [])
        i, msg = self.find_msg_with_attachment_id(messages, attachment_id)
        if i == -1:
            return ToolMessage(
                content=json.dumps({"success": False, "remark": "attachment_id not found in message history"}),
                tool_call_id=tool_call_id,
                name=COMPACT_TOOL_NAME,
            )
        success = json.loads(msg.content).get("compacted", False)

        if success:
            return ToolMessage(
                content=json.dumps({"success": True, "remark": "compaction success"}),
                tool_call_id=tool_call_id,
                name=COMPACT_TOOL_NAME,
            )

        return ToolMessage(
            content=json.dumps({"success": False, "remark": "compaction failed"}),
            tool_call_id=tool_call_id,
            name=COMPACT_TOOL_NAME,
        )
