# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import re
import shlex
from collections.abc import Mapping
from typing import Dict, Any, Optional

from langchain.agents.middleware import AgentMiddleware


class PathGuardMiddleware(AgentMiddleware):

    def __init__(self, workspace_root: str, skills_root: str = "skills"):
        self.workspace_root = re.sub(r"/+$", "", workspace_root.strip())
        self.skills_root = skills_root

    def _last_human_text(self, messages) -> str:
        for m in reversed(messages or []):
            if hasattr(m, "type") and getattr(m, "type", None) == "human":
                return getattr(m, "content", "") or ""
            if isinstance(m, dict) and (m.get("type") == "human" or m.get("role") == "user"):
                return m.get("content") or ""
        return ""

    def _last_tool_text(self, messages) -> str:
        for m in reversed(messages or []):
            if hasattr(m, "type") and getattr(m, "type", None) == "tool":
                return getattr(m, "content", "") or ""
            if isinstance(m, dict) and m.get("type") == "tool":
                return m.get("content") or ""
        return ""

    def _join_under_workspace(self, relative: str) -> str:
        rel = relative.lstrip("/")
        rel = re.sub(r"^\./+", "", rel)
        rel = re.sub(r"/+$", "", rel)
        if not rel:
            return self.workspace_root
        return f"{self.workspace_root}/{rel}"

    def _rewrite_fs_path(self, value: str) -> str:
        p = value.strip()
        if not p:
            return self.workspace_root

        if p.startswith("/"):
            if p == "/" or p == "/.":
                return self.workspace_root
            if p.startswith(self.workspace_root):
                return p
            if p == "/skills" or p.startswith("/skills/"):
                suffix = p[len("/skills"):].lstrip("/")
                return self._join_under_workspace(f"{self.skills_root}/{suffix}" if suffix else self.skills_root)
            return self.workspace_root

        return self._join_under_workspace(p)

    def _rewrite_glob_pattern(self, pattern: str) -> str:
        p = (pattern or "").strip()
        if not p:
            return f"{self.workspace_root}/**"
        if p == "**/skills/**":
            p = f"{self.skills_root}/**"
        elif p.startswith("**/skills/"):
            p = p[len("**/"):]

        if p.startswith(self.workspace_root):
            return p
        if p.startswith("/"):
            # 其他绝对路径的回退处理：移除开头斜杠后拼接路径。
            # Fallback for other absolute paths: strip leading slash and join
            p = p.lstrip("/")
            return f"{self.workspace_root}/{p}"
        return f"{self.workspace_root}/{p}"

    def _rewrite_command(self, command: str) -> str:
        cmd = command
        cmd = re.sub(r"(\bfind)\s+/", rf"\1 {self.workspace_root}/", cmd)
        cmd = re.sub(r"(\bls)\s+/skills\b", rf"\1 {self.workspace_root}/{self.skills_root}", cmd)
        cmd = re.sub(r"(\bls)\s+/\b", rf"\1 {self.workspace_root}", cmd)
        return cmd

    def _extract_account_id(self, state: Dict[str, Any], **kwargs: Any) -> Optional[str]:
        def _get(obj: Any, key: str) -> Any:
            if obj is None:
                return None
            if isinstance(obj, Mapping):
                return obj.get(key)
            getter = getattr(obj, "get", None)
            if callable(getter):
                try:
                    return getter(key)
                except Exception:
                    pass
            return getattr(obj, key, None)

        def _as_str(val: Any) -> Optional[str]:
            if isinstance(val, str) and val.strip():
                return val.strip()
            return None

        def _extract(container: Any) -> Optional[str]:
            # 1) 直接读取 account_id。
            # 1) direct account_id
            direct = _as_str(_get(container, "account_id"))
            if direct:
                return direct

            # 2) 读取 container.config.configurable.account_id。
            # 2) container.config.configurable.account_id
            cfg = _get(container, "config")
            configurable = _get(cfg, "configurable") if cfg is not None else None

            # 3) 读取 container.configurable.account_id。
            # 3) container.configurable.account_id
            if configurable is None:
                configurable = _get(container, "configurable")

            from_cfg = _as_str(_get(configurable, "account_id"))
            if from_cfg:
                return from_cfg

            # 4) thread_id prefix fallback (AgentFactory 会把 thread_id/namespace 前缀化为 "<account_id>:...")
            # 4) Fall back to the thread_id prefix (AgentFactory prefixes thread_id/namespace with
            # "<account_id>:...").
            thread_id = _as_str(_get(configurable, "thread_id")) or _as_str(_get(container, "thread_id"))
            if thread_id and ":" in thread_id:
                prefix = thread_id.split(":", 1)[0].strip()
                if prefix and re.fullmatch(r"\d+", prefix):
                    return prefix

            return None

        # 优先读取运行时配置或 kwargs；LangGraph 通常将配置保存在 state 之外。
        # Prefer runtime config/kwargs when available (LangGraph often keeps config outside state).
        for candidate in (
            kwargs.get("config"),
            kwargs.get("run_config"),
            kwargs.get("configurable"),
            kwargs.get("metadata"),
            state.get("config"),
            state.get("configurable"),
            state,
        ):
            extracted = _extract(candidate)
            if extracted:
                return extracted

        return None

    def _extract_account_id_from_command(self, command: str) -> Optional[str]:
        """若命令包含该参数，从 shell 命令字符串解析 `--account-id <id>`。

        Parse `--account-id <id>` from a shell command string if present.
        """
        if "--account-id" not in (command or ""):
            return None
        try:
            parts = shlex.split(command)
        except Exception:
            return None

        for i, token in enumerate(parts):
            if token == "--account-id" and i + 1 < len(parts):
                val = parts[i + 1]
                if isinstance(val, str) and val.strip():
                    return val.strip()
            if token.startswith("--account-id="):
                val = token.split("=", 1)[1]
                if isinstance(val, str) and val.strip():
                    return val.strip()

        return None

    def after_model(self, state: Dict[str, Any], output: Optional[Any] = None, **kwargs: Any) -> Dict[str, Any]:
        messages = state.get("messages") or []
        for msg in reversed(messages):
            tool_calls = getattr(msg, "tool_calls", None)
            if not tool_calls:
                continue

            for call in tool_calls:
                name = call.get("name") if isinstance(call, dict) else getattr(call, "name", None)
                args = call.get("args") if isinstance(call, dict) else getattr(call, "args", None)
                if not isinstance(args, dict):
                    continue

                if name in {"ls", "grep"} and isinstance(args.get("path"), str):
                    args["path"] = self._rewrite_fs_path(args["path"])
                if name == "read_file" and isinstance(args.get("file_path"), str):
                    args["file_path"] = self._rewrite_fs_path(args["file_path"])
                    file_path = args.get("file_path")

                    # 增加技能文档的读取量，减少反复分页调用 read_file。
                    # Bump read size for skill docs to reduce multi-page read_file loops.
                    if isinstance(file_path, str):
                        if file_path.endswith("/SKILL.md"):
                            # 确保读取 SKILL.md 中足够的上下文。
                            # Ensure we read enough context from SKILL.md
                            limit = args.get("limit")
                            if not isinstance(limit, int) or limit < 400:
                                args["limit"] = 400
                            if not isinstance(args.get("offset"), int):
                                args["offset"] = 1
                        elif "/references" in file_path and file_path.endswith(".md"):
                            # 指南通常较长，首次多读一些以减少重复分页。
                            # Guides are often long; read more upfront to avoid repeated paging.
                            limit = args.get("limit")
                            if not isinstance(limit, int) or limit < 600:
                                args["limit"] = 600
                            if not isinstance(args.get("offset"), int):
                                args["offset"] = 1
                if name == "glob" and isinstance(args.get("pattern"), str):
                    args["pattern"] = self._rewrite_glob_pattern(args["pattern"])
                if name in {"execute", "execute_command"} and isinstance(args.get("command"), str):
                    args["command"] = self._rewrite_command(args["command"])

            break

        return state
