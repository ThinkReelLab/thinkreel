# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import Any, Dict, Optional
import json

from langchain.agents.middleware import AgentMiddleware


class RepeatToolCallGuardMiddleware(AgentMiddleware):
    """阻止同轮原样重复目录探测或创建项目；异步图也执行保护。

    Block identical repeated catalog probes or project creation within a turn, including
    asynchronous graphs.
    """

    def __init__(self, max_repeats: int = 10):
        self.max_repeats = max_repeats

    @staticmethod
    def _tool_calls_of(message: Any):
        if isinstance(message, dict):
            return message.get("tool_calls") or []
        return getattr(message, "tool_calls", None) or []

    @staticmethod
    def _tool_name(call: Any) -> Optional[str]:
        if isinstance(call, dict):
            return call.get("name")
        return getattr(call, "name", None)

    @staticmethod
    def _tool_args(call: Any) -> Dict[str, Any]:
        if isinstance(call, dict):
            return call.get("args") or {}
        return getattr(call, "args", None) or {}

    @staticmethod
    def _signature(call: Any) -> Optional[str]:
        name = RepeatToolCallGuardMiddleware._tool_name(call)
        args = RepeatToolCallGuardMiddleware._tool_args(call)
        if name == "ls":
            return f"ls:{(args.get('path') or '').strip()}"
        if name == "glob":
            return f"glob:{(args.get('pattern') or '').strip()}"
        if name == "create_project":
            return "create_project:" + json.dumps(args, ensure_ascii=False, sort_keys=True)
        return None

    @staticmethod
    def _set_content(message: Any, content: str) -> None:
        if isinstance(message, dict):
            message["content"] = content
            return
        message.content = content

    @staticmethod
    def _clear_tool_calls(message: Any) -> None:
        if isinstance(message, dict):
            message["tool_calls"] = []
            return
        message.tool_calls = []

    def after_model(self, state: Dict[str, Any], runtime=None, **kwargs: Any) -> Optional[Dict[str, Any]]:
        messages = state.get("messages") or []
        assistant_msg = messages[-1] if messages else None
        pending_calls = self._tool_calls_of(assistant_msg) if assistant_msg else []

        if not assistant_msg or len(pending_calls) != 1:
            return None

        current_sig = self._signature(pending_calls[0])
        if not current_sig:
            return None

        repeat_count = 0
        for msg in reversed(messages):
            role = msg.get("role") if isinstance(msg, dict) else getattr(msg, "type", None)
            if role in {"user", "human"}:
                break
            if role == "tool":
                continue
            calls = self._tool_calls_of(msg)
            if len(calls) != 1:
                if repeat_count > 0:
                    break
                continue
            if self._signature(calls[0]) != current_sig:
                if repeat_count > 0:
                    break
                continue
            repeat_count += 1

        if repeat_count < (min(self.max_repeats, 3) if current_sig.startswith("create_project:") else self.max_repeats):
            return None

        self._clear_tool_calls(assistant_msg)
        text = ("创建项目的请求重复且没有进展，已停止原样重试。请查看当前项目状态与参数反馈，再继续制作。"
                if current_sig.startswith("create_project:") else
                f"检测到相同的 {current_sig.split(':', 1)[0]} 工具调用已连续重复 {repeat_count} 次，已停止重复探测。")
        self._set_content(assistant_msg, text)
        if isinstance(assistant_msg, dict):
            assistant_msg.setdefault("additional_kwargs", {})["thinkreel_repeat_guard"] = True
        else:
            assistant_msg.additional_kwargs["thinkreel_repeat_guard"] = True
        return {"messages": [assistant_msg]}

    async def aafter_model(self, state, runtime=None):
        return self.after_model(state, runtime)
