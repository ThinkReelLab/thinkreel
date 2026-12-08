# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""记录主代理、子代理和摘要调用的估算费用与用量，不设会话金额上限。

Record estimated cost and usage for main-agent, subagent and summarization calls without a
session spending cap.
"""
import asyncio
import logging
from time import perf_counter

from langchain_core.callbacks import AsyncCallbackHandler

from app.domain import uid
from app.utils.time import now
from app.model.call_logging import log_call, token_usage


class UsageTracker(AsyncCallbackHandler):
    raise_error = True

    def __init__(self, storage, session_id, model_id, spec, mode):
        self.storage, self.session_id, self.model_id = storage, session_id, model_id
        self.spec, self.mode = spec, mode
        self.calls = {}
        self.started = {}

    def log(self, event, run_id, **fields):
        log_call(event, self.spec, call_id=str(run_id), session_id=self.session_id,
                 model_id=self.model_id, mode=self.mode, operation="chat", **fields)

    async def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        # 中文及工具定义保守估算，仅用于后台对账，不用于阻断会话。
        # Conservatively estimate Chinese text and tool definitions for background reconciliation, not
        # blocking sessions.
        chars = sum(len(str(m.content)) for batch in messages for m in batch)
        cost = 0 if self.mode == "mock" else (chars * 2 + self.spec.max_tokens + 32000) * self.spec.unit_price / 1_000_000
        item = dict(id=uid(), revision=0, session_id=self.session_id, model=self.model_id,
                    reserved_cny=cost, status="started", created_at=now())
        self.storage.save("chat_usage", item)
        self.calls[run_id] = item
        self.started[run_id] = perf_counter()
        metadata = kwargs.get("metadata") or {}
        step = metadata.get("langgraph_step")
        self.log("开始", run_id, input_chars=chars,
                 message_count=sum(len(batch) for batch in messages),
                 **({"graph_step": step} if type(step) is int else {}))

    async def on_llm_end(self, response, *, run_id, **kwargs):
        item = self.calls.pop(run_id, None)
        started = self.started.pop(run_id, None)
        if item:
            usage = (response.llm_output or {}).get("token_usage")
            generations = [generation for batch in (response.generations or []) for generation in batch]
            if not usage:
                usage = next((getattr(getattr(g, "message", None), "usage_metadata", None)
                              for g in generations
                              if getattr(getattr(g, "message", None), "usage_metadata", None)), None)
            self.log("返回", run_id, elapsed_ms=round((perf_counter() - started) * 1000),
                     generation_count=len(generations),
                     output_chars=sum(len(str(getattr(getattr(g, "message", None), "content",
                                                          getattr(g, "text", "")))) for g in generations),
                     tool_calls=sum(len(getattr(getattr(g, "message", None), "tool_calls", []) or [])
                                    for g in generations),
                     usage=token_usage(usage))
            item.update(revision=1, status="finished", usage=usage)
            self.storage.save("chat_usage", item, 0)

    async def on_llm_error(self, error, *, run_id, **kwargs):
        item = self.calls.pop(run_id, None)
        started = self.started.pop(run_id, None)
        if item:
            self.log("取消" if isinstance(error, asyncio.CancelledError) else "失败",
                     run_id, level=logging.ERROR, error_type=type(error).__name__,
                     elapsed_ms=round((perf_counter() - started) * 1000))
            item.update(revision=1, status="failed")
            self.storage.save("chat_usage", item, 0)
