# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""在下一次模型调用前检查图步骤余量，保留退出所需步骤。

Check remaining graph steps before the next model call, reserving enough steps to exit.
"""
import logging
from typing import Annotated

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain.agents.middleware.types import PrivateStateAttr, hook_config
from langchain_core.messages import AIMessage
from langgraph.managed.is_last_step import RemainingStepsManager


logger = logging.getLogger(__name__)
STEP_BUDGET_MESSAGE = "本轮处理较多，先在这里暂停。请查看项目进度；已提交的后台任务会继续运行，需要进一步操作时请发送新消息。"


class ChatStepState(AgentState):
    # 当前 LangGraph 只识别最后一个元数据中的 ManagedValue；同时排除输入/输出 schema。
    # Current LangGraph recognizes only the last metadata ManagedValue; also exclude input/output
    # schemas.
    remaining_steps: Annotated[int, PrivateStateAttr, RemainingStepsManager]


class ChatStepBudgetMiddleware(AgentMiddleware):
    state_schema = ChatStepState

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime):
        remaining = state["remaining_steps"]
        if remaining > 20:
            return None
        logger.info("对话步骤余量不足，主动结束本轮 remaining_steps=%s", remaining)
        return {"jump_to": "end", "messages": [AIMessage(
            content=STEP_BUDGET_MESSAGE, additional_kwargs={"thinkreel_step_budget": True})]}
