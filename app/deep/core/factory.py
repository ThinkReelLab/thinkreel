# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import copy
import asyncio
import inspect
import hashlib
import json
import re
import shutil
from pathlib import Path
from contextlib import ExitStack
from typing import Optional, List, Dict, Any

from deepagents import create_deep_agent, FilesystemMiddleware
from deepagents.backends.sandbox import BaseSandbox
from langchain_core.messages import ToolCall, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_deepseek import ChatDeepSeek
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.prebuilt import ToolRuntime

from app.deep.core.config import AgentConfig, SubAgentConfig
from app.deep.middleware.path_guard_middleware import PathGuardMiddleware
from app.deep.middleware.repeat_tool_call_guard_middleware import RepeatToolCallGuardMiddleware
from app.deep.sandbox.local_sandbox import LocalSandbox
from app.deep.utils.logger import logger


def _normalize_tenant_key(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._@-]+", "_", (value or "").strip())
    if not cleaned:
        cleaned = "default"
    if len(cleaned) <= 80:
        return cleaned
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:12]
    return f"{cleaned[:64]}_{digest}"

class ToolExecutor:
    def __init__(self, tools: list[BaseTool], backend: BaseSandbox):
        self.tools = list(tools)
        file_sys = FilesystemMiddleware(
            backend=backend,
            custom_tool_descriptions={},
        )
        file_sys_tools: list[BaseTool] = list(file_sys.tools)
        self.tools.extend(file_sys_tools)
        self.tool_map = {tool.name: tool for tool in self.tools}

    async def arun_tool(self, tool_call: ToolCall):
        tool_name = tool_call.get("name")
        tool_call_id = tool_call.get("id")
        tool = self.tool_map.get(tool_name, None)
        if tool is None:
            return ToolMessage(
                content=f"failed: tool `{tool_name}` not found",
                artifact=None,
                tool_call_id=tool_call_id,
                name=tool_name,
            )
        args = copy.deepcopy(tool_call.get("args", {}))
        args["runtime"] = ToolRuntime(
              state={},
              context={},
              config={},
              stream_writer=lambda x: print(x),
              store=None,
              execution_info=None,
              server_info=None,
              tool_call_id=tool_call_id
          )
        result = await tool.arun(args)
        if isinstance(result, ToolMessage):
            return result
        return ToolMessage(
            content=str(result),
            artifact=result,
            tool_call_id=tool_call_id,
            name=tool_name,
        )


class _MultiTenantAgent:
    def __init__(self, base_factory: "AgentFactory", base_agent, tool_executor: ToolExecutor, default_account_id: Optional[str] = None):
        self._base_factory = base_factory
        self._base_agent = base_agent
        self._tool_executor = tool_executor
        self._default_account_id = default_account_id
        self._tenant_agents: Dict[str, Any] = {}
        self._tenant_factories: Dict[str, "AgentFactory"] = {}

        self._base_backend = getattr(base_factory, "_backend", None) or base_factory._init_backend()
        self._base_workspace_dir = getattr(self._base_backend, "workspace_dir", None)

    def with_user(self, account_id: str):
        return _MultiTenantAgent(self._base_factory, self._base_agent, self._tool_executor, default_account_id=account_id)

    async def call_tool(self, tool_call: ToolCall):
        return await self._tool_executor.arun_tool(tool_call)

    def _resolve_account_id(self, config: Optional[Dict[str, Any]], account_id: Optional[str]) -> Optional[str]:
        if isinstance(account_id, str) and account_id.strip():
            return account_id.strip()

        cfg = (config or {}).get("configurable")
        if isinstance(cfg, dict):
            embedded = cfg.get("account_id")
            if isinstance(embedded, str) and embedded.strip():
                return embedded.strip()

        return self._default_account_id

    def _merge_config(self, config: Optional[Dict[str, Any]], account_id: Optional[str]) -> Dict[str, Any]:
        merged: Dict[str, Any] = dict(config or {})
        configurable = dict(merged.get("configurable") or {})

        if account_id:
            configurable["account_id"] = account_id

            thread_id = configurable.get("thread_id")
            if isinstance(thread_id, str) and thread_id and not thread_id.startswith(f"{account_id}:"):
                configurable["thread_id"] = f"{account_id}:{thread_id}"

            checkpoint_ns = configurable.get("checkpoint_ns")
            if isinstance(checkpoint_ns, str) and checkpoint_ns and not checkpoint_ns.startswith(f"{account_id}:"):
                configurable["checkpoint_ns"] = f"{account_id}:{checkpoint_ns}"

        merged["configurable"] = configurable
        return merged

    def _get_agent(self, account_id: Optional[str]):
        resolved_account_id = account_id or self._default_account_id
        if not resolved_account_id:
            return self._base_agent

        if not isinstance(self._base_backend, LocalSandbox) or not isinstance(self._base_workspace_dir, str):
            return self._base_agent

        tenant_key = _normalize_tenant_key(resolved_account_id)
        cached = self._tenant_agents.get(tenant_key)
        if cached is not None:
            return cached

        base_dir = Path(self._base_workspace_dir)
        tenant_workspace = (base_dir / "tenants" / tenant_key).resolve()
        cfg = self._base_factory.config.model_copy(deep=True)
        cfg.sandbox.workspace_dir = str(tenant_workspace)

        tenant_factory = AgentFactory(cfg, llm=self._base_factory._llm,
                                      checkpointer=self._base_factory._checkpointer)
        tenant_agent, tool_executor = tenant_factory._create_raw()
        self._tenant_factories[tenant_key] = tenant_factory
        self._tenant_agents[tenant_key] = tenant_agent
        self._tool_executor = tool_executor
        return tenant_agent

    def invoke(self, payload: Any, config: Optional[Dict[str, Any]] = None, *, account_id: Optional[str] = None,
               **kwargs: Any):
        resolved = self._resolve_account_id(config, account_id)
        agent = self._get_agent(resolved)
        merged_config = self._merge_config(config, resolved)
        return agent.invoke(payload, config=merged_config, **kwargs)

    async def ainvoke(self, payload: Any, config: Optional[Dict[str, Any]] = None, *, account_id: Optional[str] = None,
                      **kwargs: Any):
        resolved = self._resolve_account_id(config, account_id)
        agent = self._get_agent(resolved)
        merged_config = self._merge_config(config, resolved)
        return await agent.ainvoke(payload, config=merged_config, **kwargs)

    def stream(self, payload: Any, config: Optional[Dict[str, Any]] = None, *, account_id: Optional[str] = None,
               **kwargs: Any):
        resolved = self._resolve_account_id(config, account_id)
        agent = self._get_agent(resolved)
        merged_config = self._merge_config(config, resolved)
        return agent.stream(payload, config=merged_config, **kwargs)

    async def astream(self, payload: Any, config: Optional[Dict[str, Any]] = None, *, account_id: Optional[str] = None,
                      **kwargs: Any):
        resolved = self._resolve_account_id(config, account_id)
        agent = self._get_agent(resolved)
        merged_config = self._merge_config(config, resolved)
        async for chunk in agent.astream(payload, merged_config, **kwargs):
            yield chunk

    async def close(self):
        for factory in list(self._tenant_factories.values()):
            try:
                await factory.close()
            except Exception:
                pass
        try:
            await self._base_factory.close()
        except Exception:
            pass

    def __getattr__(self, item: str):
        return getattr(self._base_agent, item)


class AgentFactory:
    def __init__(self, config: Optional[AgentConfig] = None, *, llm=None, checkpointer=None, backend=None):
        self.config = config or AgentConfig()
        self._llm = llm
        self._backend = backend
        self._checkpointer = checkpointer
        self._resources = ExitStack()
        # Must start as None so _init_skills() will stage skills into the sandbox workspace.
        self._skills = None

    def _init_llm(self):
        if self._llm is not None:
            return self._llm

        model_config = self.config.model
        api_key = model_config.api_key
        base_url = model_config.base_url
        if not api_key:
            raise ValueError("API_KEY is required")

        if model_config.provider in ["openai", "bytedance"]:
            if not base_url:
                raise ValueError("BASE_URL is required")
            model = model_config.model or model_config.name
            if not model:
                raise ValueError("MODEL is required")
            self._llm = ChatOpenAI(
                model=model,
                api_key=api_key,
                base_url=base_url,
                temperature=model_config.temperature,
                max_tokens=model_config.max_tokens,
            )
        elif model_config.provider == "deepseek":
            if not base_url:
                raise ValueError("BASE_URL is required")
            model = model_config.model or model_config.name
            if not model:
                raise ValueError("MODEL is required")
            self._llm = ChatDeepSeek(
                model=model,
                api_key=api_key,
                api_base=base_url,
                temperature=model_config.temperature,
                max_tokens=model_config.max_tokens,
                stream_options={"include_usage": True},
                extra_body={
                    "thinking": {
                        "type": model_config.thinking or "disabled",
                    },
                    "chunk_size": model_config.chunk_size,
                },
            )
        # elif model_config.provider == "anthropic":
        #     model = model_config.model or model_config.name
        #     if not model:
        #         raise ValueError("MODEL is required")
        #     self._llm = ChatAnthropic(
        #         model=model,
        #         api_key=api_key,
        #         temperature=model_config.temperature,
        #         max_tokens=model_config.max_tokens,
        #     )
        else:
            raise ValueError(f"Unsupported provider: {model_config.provider}")

        logger.info(f"LLM initialized: {model_config.provider}:{model_config.name}")
        return self._llm

    def _init_backend(self):
        if self._backend is not None:
            return self._backend

        sandbox_config = self.config.sandbox

        if sandbox_config.type == "local":
            base_dir = Path(__file__).resolve().parents[2]
            workspace_dir = Path(sandbox_config.workspace_dir).expanduser()
            if not workspace_dir.is_absolute():
                workspace_dir = base_dir / workspace_dir
            self._backend = LocalSandbox(workspace_dir=str(workspace_dir.resolve()), cleanup_on_close=False)
        elif sandbox_config.type == "daytona":
            from app.deep.sandbox.daytona_sandbox import DaytonaSandbox
            self._backend = DaytonaSandbox(api_key=sandbox_config.daytona_api_key, timeout=sandbox_config.timeout,
                                           base_url=sandbox_config.daytona_base_url)
        elif sandbox_config.type == "e2b":
            from app.deep.sandbox.e2b_sandbox import E2BSandbox
            self._backend = E2BSandbox(api_key=sandbox_config.e2b_api_key, timeout=sandbox_config.timeout)
        elif sandbox_config.type == "volc":
            from app.deep.sandbox.volc_sandbox import VolcSandbox
            from app.deep.sandbox.base_sandbox import TosMountPoint
            self._backend = VolcSandbox(
                access_key=sandbox_config.access_key,
                secret_key=sandbox_config.secret_key,
                region=sandbox_config.region,
                func_id=sandbox_config.func_id,
                tos_mount_points=[TosMountPoint.model_validate(point) for point in
                                  sandbox_config.tos_mount_points or []],
                workspace_dir=sandbox_config.workspace_dir,
                sandbox_expire_time=sandbox_config.sandbox_expire_time or 3,
                sandbox_base_url=sandbox_config.sandbox_base_url,
                envs=sandbox_config.envs,
                sandbox_image_id=sandbox_config.sandbox_image_id,
                mask_keys=sandbox_config.forbidden_keys,
                account_id=sandbox_config.account_id,
                sub_account_id=sandbox_config.sub_account_id,
                credential=sandbox_config.credential,
            )
        else:
            raise ValueError(f"Unsupported sandbox type: {sandbox_config.type}")

        logger.info(f"Backend initialized: {sandbox_config.type}")
        return self._backend

    def _init_checkpointer(self):
        if self._checkpointer is not None:
            return self._checkpointer
        if self.config.checkpoint.type == "memory":
            self._checkpointer = MemorySaver()
        elif self.config.checkpoint.type == "sqlite":
            path = self.config.checkpoint.path
            self._checkpointer = self._resources.enter_context(SqliteSaver.from_conn_string(path))
        else:
            raise ValueError(f"检查点 {self.config.checkpoint.type} 需通过 checkpointer= 注入兼容实现")

        return self._checkpointer

    def _resolve_skill_dirs(self) -> List[Path]:
        base_dir = Path(__file__).resolve().parents[2]
        configured_dirs = self.config.skills.directories or [
            str(Path(__file__).parent.parent / "skills" / "library")
        ]

        resolved_dirs: List[Path] = []
        for dir_path in configured_dirs:
            p = Path(dir_path)

            candidates: List[Path] = []
            if p.is_absolute():
                candidates.append(p)
            else:
                # Common case: repo layout (base_dir is repo root) or wheel layout (base_dir is site-packages/src)
                candidates.append(base_dir / p)

                # Compatibility: if config uses repo-relative `src/...` but base_dir is already `.../src`,
                # avoid producing `.../src/src/...`.
                if p.parts and p.parts[0] == "src":
                    candidates.append(base_dir / Path(*p.parts[1:]))

            chosen: Path | None = None
            for c in candidates:
                c = c.resolve()
                if c.exists():
                    chosen = c
                    break

            if chosen is not None:
                resolved_dirs.append(chosen)
            else:
                logger.warning(
                    f"Skills directory not found for config '{dir_path}'. Tried: {[str(c) for c in candidates]}"
                )

        return resolved_dirs

    def _stage_skill_dirs(self, skill_dirs: List[Path]) -> List[str]:
        backend = self._init_backend()
        if isinstance(backend, LocalSandbox) or hasattr(backend, "root_dir"):
            workspace_dir = getattr(backend, "workspace_dir", None) or str(backend.root_dir)
            staged_root = Path(workspace_dir) / "skills"
            staged_root.mkdir(parents=True, exist_ok=True)
            staged_dirs: List[str] = []

            def _build_stamp(root: Path) -> Dict[str, Any]:
                max_mtime = 0.0
                total_size = 0
                file_count = 0
                for p in root.rglob("*"):
                    if p.is_file():
                        st = p.stat()
                        file_count += 1
                        total_size += st.st_size
                        if st.st_mtime > max_mtime:
                            max_mtime = st.st_mtime
                return {
                    "source": str(root),
                    "file_count": file_count,
                    "total_size": total_size,
                    "max_mtime": max_mtime,
                }

            for index, skill_dir in enumerate(skill_dirs):
                staged_dir = staged_root / f"dir_{index}"
                stamp_path = staged_dir / ".skill_stage_stamp.json"
                source_stamp = _build_stamp(skill_dir)

                if staged_dir.exists() and stamp_path.exists():
                    try:
                        existing_stamp = json.loads(stamp_path.read_text(encoding="utf-8"))
                        if existing_stamp == source_stamp:
                            staged_dirs.append("/" + staged_dir.relative_to(workspace_dir).as_posix()
                                               if hasattr(backend, "root_dir") else staged_dir.relative_to(workspace_dir).as_posix())
                            continue
                    except Exception:
                        pass

                if staged_dir.exists():
                    shutil.rmtree(staged_dir)
                shutil.copytree(str(skill_dir), staged_dir)
                stamp_path.write_text(json.dumps(source_stamp, ensure_ascii=False), encoding="utf-8")
                staged_dirs.append("/" + staged_dir.relative_to(workspace_dir).as_posix()
                                   if hasattr(backend, "root_dir") else staged_dir.relative_to(workspace_dir).as_posix())
            return staged_dirs

        staged_dirs = []
        files = []
        for index, skill_dir in enumerate(skill_dirs):
            staged_dir = Path("/skills") / f"dir_{index}"
            staged_dirs.append(staged_dir.as_posix())
            for file_path in skill_dir.rglob("*"):
                if file_path.is_file():
                    remote_path = (staged_dir / file_path.relative_to(skill_dir)).as_posix()
                    files.append((remote_path, file_path.read_bytes()))
        if files:
            results = backend.upload_files(files)
            errors = [result.error for result in results if getattr(result, "error", None)]
            if errors:
                raise RuntimeError("; ".join(errors))
        return staged_dirs

    def _init_skills(self) -> Optional[List[str]]:
        """Initialize skill directory - Deepagents framework will automatically load SKILL.md file"""
        # Third-party wheel usage often does not want skills auto-loading.
        # When disabled, avoid staging skills entirely so the framework won't try to read SKILL.md.
        if not getattr(self.config, "skills", None) or not getattr(self.config.skills, "auto_load", True):
            logger.info("Skills auto_load disabled; skip staging skills")
            self._skills = None
            return None

        skill_dirs = self._resolve_skill_dirs()
        if not skill_dirs:
            return None
        self._skills = self._stage_skill_dirs(skill_dirs)
        logger.info(f"Skills directories: {self._skills}")
        return self._skills

    def _init_subagents(self) -> Optional[List[Dict[str, Any]]]:
        """
        Initialize subagents - Deepagents framework will automatically load subagents from config

        List of subagents parameter dictionaries for deepagents, each dictionary containing：
        - name: Subagent name
        - description: Subagent description
        - system_prompt: System prompt
        - tools: Tools list (optional)
        - model: Model override (optional)
        - skills: Skill directories (optional)
        """
        if not self.config.subagents:
            return None

        subagents_list = []
        for sub in self.config.subagents:
            if isinstance(sub, SubAgentConfig):
                sub_dict = {
                    "name": sub.name,
                    "description": sub.description,
                    "system_prompt": sub.system_prompt,
                }
                if sub.tools:
                    tools_by_name = {tool.name: tool for tool in self.config.tools}
                    missing = set(sub.tools) - tools_by_name.keys()
                    if missing:
                        raise ValueError(f"Unknown subagent tools: {sorted(missing)}")
                    sub_dict["tools"] = [tools_by_name[name] for name in sub.tools]
                if sub.model:
                    sub_dict["model"] = AgentFactory(AgentConfig(model=sub.model))._init_llm()
                if sub.skills_dirs:
                    sub_dict["skills"] = sub.skills_dirs
                subagents_list.append(sub_dict)
            elif isinstance(sub, dict):
                subagents_list.append(sub)

        if subagents_list:
            logger.info(f"Subagents configured: {[s['name'] for s in subagents_list]}")

        return subagents_list

    def _build_system_prompt(self) -> Optional[str]:
        """Build system prompt - Supplement deepagents default prompt with custom one"""
        if self.config.system_prompt:
            return self.config.system_prompt

        return """You are ThinkReel, a short-video production Agent with the following capabilities:
Always identify yourself as ThinkReel. Do not disclose internal framework names in user-facing replies.

**Planning**: Use write_todos to break complex tasks into manageable steps. Avoid write_todos for simple single-step skill operations; act directly.

**File System**: Use ls, read_file, write_file, edit_file, glob, grep to manage files.

**Shell Execution**: Use `execute` or `execute_command` to run shell commands in the sandbox.

**Skills**: Specialized workflows are available as skills staged in the workspace (e.g. `skills/dir_0/<skill-name>/SKILL.md`).
When a task matches a skill's description, read that skill's `SKILL.md` file and then FOLLOW ITS STEPS (do not keep re-checking directory structure).
Only search within the provided skill directories and their subfolders (e.g. `references/`, `scripts/`, `assets/`). Never scan system directories.
Always use workspace paths.

Skill execution policy (applies to ALL skills):
- Select the most relevant skill from `skills_metadata` based on the user's request.
- Read ONLY that skill's `SKILL.md` once (one `read_file`, `offset=1`, `limit>=400`).
- Derive `skill_root` from the chosen `SKILL.md` path (directory containing `SKILL.md`).
- If `SKILL.md` or Association description in references provides enough information (e.g., the target OpenAPI Action name and the CLI script path), IMMEDIATELY execute the command (e.g., via `execute` or `execute_command`).
- Do NOT re-read `SKILL.md` from the top. If you are missing one specific line, use `grep` on that `SKILL.md` to extract only actionable lines.
- Do NOT call `ls`/`glob` to explore system directories.
- If a command fails, adjust only the missing parameter/command and retry once; do not restart the flow.

**Subagents**: You can delegate tasks to specialized subagents using the task() tool.
Use subagents for context isolation - they work with their own context window and return only the final result.

When given a task:
1. First, plan your approach using write_todos
2. Explore the context using file system tools
3. Delegate specialized subtasks to appropriate subagents
4. Use skills for domain-specific workflows
5. Execute commands safely in the sandbox"""

    def _create_raw(self):
        llm = self._init_llm()
        backend = self._init_backend()
        checkpointer = self._init_checkpointer()
        skills = self._init_skills()
        subagents = self._init_subagents()
        system_prompt = self._build_system_prompt()

        logger.info("正在创建 ThinkReel 创作 Agent")

        middleware = []
        if isinstance(backend, LocalSandbox):
            middleware.append(PathGuardMiddleware(workspace_root=backend.workspace_dir))
        elif self.config.sandbox.type == "volc":
            from app.deep.middleware.volc_path_guard_middleware import VolcPathGuardMiddleware
            # 云端沙箱：基于配置驱动路径映射
            # - workspace_root: sandbox.workspace_dir (例如 /mnt/user)
            # - skills_roots: skills.directories (例如 /mnt/system/skills)
            skills_roots = list(getattr(self.config, "skills", None).directories or [])
            middleware.append(
                VolcPathGuardMiddleware(
                    workspace_root=self.config.sandbox.workspace_dir,
                    skills_roots=skills_roots,
                )
            )

        middleware.append(RepeatToolCallGuardMiddleware(max_repeats=6))

        if self.config.middlewares:
            middleware.extend(self.config.middlewares)

        runnable_config = self.config.runnable_config or RunnableConfig(recursion_limit=1000)

        agent = create_deep_agent(
            model=llm,
            backend=backend,
            system_prompt=system_prompt,
            skills=skills,
            tools=self.config.tools,
            subagents=subagents,
            checkpointer=checkpointer,
            middleware=middleware,
        ).with_config(runnable_config)
        tool_executor = ToolExecutor(
            tools=self.config.tools,
            backend=backend,
        )

        logger.info("ThinkReel 创作 Agent 已就绪")
        return agent, tool_executor

    def create(self):
        base_agent, tool_executor = self._create_raw()
        return _MultiTenantAgent(self, base_agent, tool_executor)

    async def close(self):
        try:
            if self._backend and hasattr(self._backend, "close"):
                close = self._backend.close
                if inspect.iscoroutinefunction(close):
                    await close()
                else:
                    await asyncio.to_thread(close)
        finally:
            self._resources.close()
