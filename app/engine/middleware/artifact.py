# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import logging
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from app.artifact.artifact_store import ArtifactStore

logger = logging.getLogger(__name__)


class ArtifactMiddleware(AgentMiddleware):
    """为过长的工具返回结果生成预览，并保存完整文本。

    Middleware that stores oversized tool results and returns a preview.
    """

    def __init__(self, artifact_store: ArtifactStore):
        super().__init__()
        self._artifact_store = artifact_store

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Any,
    ) -> ToolMessage | Command[Any]:
        result = await handler(request)

        if not isinstance(result, ToolMessage):
            return result

        content = result.content
        if not isinstance(content, str):
            content = str(content)

        prepared = self._artifact_store.prepare_for_model(content)

        if prepared == content:
            return result

        return ToolMessage(
            content=prepared,
            tool_call_id=result.tool_call_id,
            name=result.name,
        )
