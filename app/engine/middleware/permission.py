# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""通用工具权限钩子；授权策略由业务服务注入，不依赖 EMR IAM。

Generic tool permission hooks; business services inject authorization policy without EMR IAM
dependencies.
"""
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage


class PermissionMiddleware(AgentMiddleware):
    def __init__(self, authorize):
        super().__init__()
        self.authorize = authorize

    async def awrap_tool_call(self, request, handler):
        if not await self.authorize(request.tool_call, request.runtime):
            return ToolMessage(content="该工具操作尚未获得授权", tool_call_id=request.tool_call["id"],
                               name=request.tool_call["name"], status="error")
        return await handler(request)
