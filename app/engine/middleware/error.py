# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""工具异常先转换为固定反馈，避免模型引用 SDK 或供应商原始报错。

Convert tool exceptions to fixed public feedback before the model can quote raw SDK or provider
errors.
"""
import json
import logging

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage

from app.utils.public_errors import log_failure, public_error

logger = logging.getLogger(__name__)


class PublicToolErrorMiddleware(AgentMiddleware):
    @staticmethod
    def failure(request, error):
        identifier = log_failure(logger, error, tool=request.tool_call["name"])
        return ToolMessage(content=json.dumps({
            "message": public_error(error), "error_id": identifier}, ensure_ascii=False),
            tool_call_id=request.tool_call["id"], status="error")

    async def awrap_tool_call(self, request, handler):
        try:
            return await handler(request)
        except Exception as error:
            return self.failure(request, error)

    def wrap_tool_call(self, request, handler):
        try:
            return handler(request)
        except Exception as error:
            return self.failure(request, error)
