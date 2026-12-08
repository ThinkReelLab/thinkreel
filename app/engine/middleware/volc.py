# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import re
from typing import Any, Dict, Iterable, Optional

from langchain.agents.middleware import AgentMiddleware


class VolcPathGuardMiddleware(AgentMiddleware):
    def __init__(self, workspace_root: str, skills_roots: Optional[Iterable[str]] = None):
        workspace_root = (workspace_root or "").strip()
        self.workspace_root = re.sub(r"/+$", "", workspace_root) or "/mnt/user"

        normalized_skills = []
        for root in skills_roots or []:
            if isinstance(root, str) and root.strip():
                normalized_skills.append(re.sub(r"/+$", "", root.strip()))
        self.skills_roots = normalized_skills

    def _primary_skills_root(self) -> Optional[str]:
        return self.skills_roots[0] if self.skills_roots else None

    def _is_under_allowed_root(self, path: str) -> bool:
        if path == self.workspace_root or path.startswith(f"{self.workspace_root}/"):
            return True
        for root in self.skills_roots:
            if path == root or path.startswith(f"{root}/"):
                return True
        return False

    def _rewrite_fs_path(self, value: str) -> str:
        path = (value or "").strip()
        if not path:
            return self.workspace_root

        primary_skills_root = self._primary_skills_root()

        if path in {"/", "/."}:
            return self.workspace_root

        if primary_skills_root:
            if path in {"/skills", "skills"}:
                return primary_skills_root
            if path.startswith("/skills/"):
                return f"{primary_skills_root}/{path[len('/skills/'):].lstrip('/')}"
            if path.startswith("skills/"):
                return f"{primary_skills_root}/{path[len('skills/'):].lstrip('/')}"

        if path.startswith("/"):
            if self._is_under_allowed_root(path):
                return path
            return self.workspace_root

        return f"{self.workspace_root}/{path.lstrip('./').lstrip('/')}"

    def _rewrite_glob_pattern(self, pattern: str) -> str:
        value = (pattern or "").strip()
        if not value:
            return f"{self.workspace_root}/**"

        primary_skills_root = self._primary_skills_root()
        if primary_skills_root:
            if value in {"**/skills/**", "/skills/**", "skills/**"}:
                return f"{primary_skills_root}/**"
            if value.startswith("**/skills/"):
                return f"{primary_skills_root}/{value[len('**/skills/'):]}"
            if value.startswith("/skills/"):
                return f"{primary_skills_root}/{value[len('/skills/'):]}"
            if value.startswith("skills/"):
                return f"{primary_skills_root}/{value[len('skills/'):]}"
            if value == "/skills":
                return primary_skills_root

        if value.startswith("/"):
            return value if self._is_under_allowed_root(value) else f"{self.workspace_root}/**"

        return f"{self.workspace_root}/{value}"

    def _rewrite_command(self, command: str) -> str:
        rewritten = command or ""
        primary_skills_root = self._primary_skills_root()

        if primary_skills_root:
            rewritten = re.sub(r"(?<!\S)/skills(?=/|\s|$)", primary_skills_root, rewritten)
            rewritten = re.sub(r"(?<!\S)skills(?=/|\s|$)", primary_skills_root, rewritten)

        return rewritten

    @staticmethod
    def _tune_doc_read(args: Dict[str, Any]) -> None:
        file_path = args.get("file_path")
        if not isinstance(file_path, str):
            return

        if file_path.endswith("/SKILL.md"):
            limit = args.get("limit")
            if not isinstance(limit, int) or limit < 400:
                args["limit"] = 400
            if not isinstance(args.get("offset"), int):
                args["offset"] = 1
            return

        if "/references/" in file_path and file_path.endswith(".md"):
            limit = args.get("limit")
            if not isinstance(limit, int) or limit < 600:
                args["limit"] = 600
            if not isinstance(args.get("offset"), int):
                args["offset"] = 1

    def after_model(
        self,
        state: Dict[str, Any],
        output: Optional[Any] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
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
                    self._tune_doc_read(args)

                if name == "glob" and isinstance(args.get("pattern"), str):
                    args["pattern"] = self._rewrite_glob_pattern(args["pattern"])

                if name in {"execute", "execute_command"} and isinstance(args.get("command"), str):
                    args["command"] = self._rewrite_command(args["command"])

            break

        return state
