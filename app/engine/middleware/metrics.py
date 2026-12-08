# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""自定义中间件模块

Deep Agents 使用模块化中间件架构，每个核心能力都作为可组合的中间件实现。

Custom middleware module.

Deep Agents uses modular middleware, with each core capability implemented as composable middleware.
"""

import time
from typing import Any, Dict

from langchain.agents.middleware import AgentMiddleware


class MetricsMiddleware(AgentMiddleware):
    """指标收集中间件

    记录每次 Agent 调用的耗时、Token 消耗等信息。

    Metrics collection middleware.

    Record elapsed time, token usage and other metrics for each Agent invocation.
    """

    def __init__(self):
        self.call_count = 0
        self.total_duration = 0.0

    async def before_agent(self, state: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
        """Agent 调用前执行

        Run before Agent invocation.
        """
        state["_start_time"] = time.time()
        self.call_count += 1
        return state

    async def after_agent(self, state: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
        """Agent 调用后执行

        Run after Agent invocation.
        """
        start_time = state.pop("_start_time", None)
        if start_time:
            duration = time.time() - start_time
            self.total_duration += duration
            print(f"[Metrics] Call #{self.call_count} took {duration:.2f}s")
        return state

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息

        Get statistics.
        """
        return {
            "call_count": self.call_count,
            "total_duration": self.total_duration,
            "avg_duration": self.total_duration / self.call_count if self.call_count > 0 else 0
        }
