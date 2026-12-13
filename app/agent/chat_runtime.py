# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""聊天 → 原 DeepAgents 工厂 → 制作服务；沿用会话、记忆与 SSE 事件协议。

Chat → original DeepAgents factory → production service; reuse session, memory and SSE
protocols.
"""
import asyncio
import json
import logging
import os
import re
import time
from contextlib import AsyncExitStack
from pathlib import Path

from deepagents.backends import FilesystemBackend
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.engine.config import AgentConfig, SkillConfig, SubagentConfig
from app.engine.runtime import AgentRuntime
from app.engine.offline import OfflineModel
from app.engine.usage import UsageTracker
from app.engine.subagent.registry import subagent_registry
from app.engine.cache import AgentCache
from app.domain import Decision, Submit, Stage, ScriptRevision
from app.server.service.cast_reference import cast_confirmation_key, cast_reference_state
from app.server.service.production_estimate_service import production_estimate
from app.protocol.event import Event
from app.protocol.lifecycle import RunStarted, RunFinished, RunError
from app.protocol.text import TextContent
from app.protocol.tool import ToolStart, ToolResult
from app.context.memory_manager import MemoryManager
from app.context.session_manager import SessionManager
from app.context.session_memory_state import SessionUtils
from app.storage.local_store import Conflict
from app.artifact.artifact_store import ArtifactStore
from app.engine.middleware.artifact import ArtifactMiddleware
from app.engine.middleware.budget import ChatStepBudgetMiddleware
from app.engine.middleware.error import PublicToolErrorMiddleware
from app.domain.chat_commands import ChatRequest, SessionCreate, ChatAction
from app.prompt.loader import load
from app.storage.repository import create_repository
from app.agent.production_tools import production_tools
from app.agent.presentation import public_text, error_message
from app.utils.public_errors import log_failure, public_error, public_event, public_payload
from app.server.service.stream_processor import StreamProcessor, StreamSubscription
from app.server.service.conversation_service import ConversationService
from app.server.service.session_project_service import SessionProjectService
from app.utils.time import now
from app.utils.web_search import TavilyWebSearch
from app.utils.chat_messages import current_chat_event
from app.agent.project_scope import project_scope

__all__ = ["ChatRuntime", "ChatRequest", "SessionCreate", "ChatAction"]

logger = logging.getLogger(__name__)
SKILLS = Path(__file__).resolve().parents[1] / "engine/skill/library"
PROMPT = load("agentic/video_agent.md")


class ChatRuntime:
    def __init__(self, service, repository=None):
        self.service = service
        self.settings = service.settings
        self.repository = repository or create_repository(self.settings, service.storage)
        self.sessions = SessionManager(self.repository)
        self.streams = StreamProcessor(self.sessions)
        self.conversations = ConversationService(self.sessions)
        self.session_projects = SessionProjectService(self.sessions, service)
        self.memories = MemoryManager(self.repository)
        self.agents = AgentCache()
        self.resources = AsyncExitStack()
        self.locks = {}
        self.prepare_locks = {}
        self.project_locks = {}
        self.tasks = set()
        self.preparations = set()
        self.checkpointer = None
        self.web_search = TavilyWebSearch(offline=self.settings.mode == "mock")

    async def start(self):
        await self.repository.initialize()
        self.checkpointer = await self.resources.enter_async_context(
            AsyncSqliteSaver.from_conn_string(self.settings.persistence.checkpoint_path or
                                             str(self.settings.data_dir / "checkpoints.sqlite3")))
        # adelete_thread 不触发惰性建表；尚未聊过的工作室也必须能删除会话。
        # adelete_thread does not lazily create tables; sessions must be deletable even before the studio
        # has chatted.
        await self.checkpointer.setup()
        # 进程退出时未完成的回合有不确定副作用，不静默重放。
        # Unfinished turns may have uncertain side effects at shutdown; do not replay them silently.
        for turn in await self.repository.query("chat_turns", filters={"status": "running"}):
            if turn["status"] == "running":
                event = self.event(RunError, turn["session_id"], turn["request"]["request_id"],
                                   message="上次运行被中断。请查看项目状态后发送新消息继续。")
                await self.streams.append(turn, event)
                await self.streams.finish(turn, "interrupted")

    async def close(self):
        if self.preparations:
            await asyncio.gather(*self.preparations, return_exceptions=True)
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.agents.close()
        self.web_search.close()
        await self.resources.aclose()
        await self.repository.close()

    def event(self, cls, session_id, run_id, **kwargs):
        return cls(threadId=session_id, runId=run_id, timestamp=int(time.time() * 1000),
                   **kwargs).model_dump(mode="json", exclude_none=True)

    def select_model(self, id):
        choices = [(k, m) for k, m in self.settings.models.items() if m.kind == "text"]
        if id != "auto":
            choices = [x for x in choices if x[0] == id]
        if self.settings.mode == "real":
            choices = [x for x in choices if os.getenv(x[1].key_env) and x[1].unit_price > 0]
        if not choices:
            raise ValueError("聊天模型不可用：请配置 API 密钥和正数单价")
        return self.settings.preferred_choice(choices)

    def skills(self):
        return [{"id": p.parent.name, "name": p.parent.name,
                 "description": p.read_text().split("description: ", 1)[1].splitlines()[0]}
                for p in sorted(SKILLS.glob("*/SKILL.md"))]

    async def snapshot(self, session_id):
        projects = await self.session_projects.list(session_id)
        session = await self.sessions.get_session(session_id)
        project = self.service.project(session["project_id"]) if session["project_id"] else None
        if project:
            session = {**session, **self.session_projects.project_options(project)}
        return public_payload({"session": session, "projects": projects,
                "project": project.model_dump(exclude={"script_alternates"}) if project else None,
                "production_estimate": production_estimate(project, self.service.settings) if project else None,
                "text_recoveries": self.service.text_recoveries(project) if project else [],
                "cast_reference_states": {a.id: cast_reference_state(project, a) for a in project.assets if a.cast}
                                         if project else {},
                "cast_confirmation_keys": {a.id: key for a in project.assets
                                           if (key := cast_confirmation_key(project, a))} if project else {},
                "storyboard_reference_repairs": {
                    shot.id: repairs
                    for episode in project.episodes for shot in episode.shots
                    if (repairs := self.service.storyboard_reference_repair_cards(project, shot))
                } if project else {},
                "storyboard_checks": {str(e.script.number): self.service.storyboard_readiness(project, e)
                                      for e in project.episodes if e.shots and not e.storyboard_approved}
                                     if project else {},
                "jobs": self.service.storyboard_job_history(project, self.service.jobs(project.id)) if project else [],
                "episode_next": {str(e.script.number): self.service.next_action(project, [e.script.number])
                                 for e in project.episodes} if project and len(project.episodes) > 1 else {},
                "next": self.service.next_action(project) if project else None})

    async def switch_project(self, session_id, project_id):
        async with self.prepare_locks.setdefault(session_id, asyncio.Lock()):
            lock = self.locks.setdefault(session_id, asyncio.Lock())
            if lock.locked():
                raise Conflict("该对话正在响应，请等待回答完成后再切换项目")
            async with lock, self.project_locks.setdefault(session_id, asyncio.Lock()):
                await self.session_projects.ensure_idle(session_id)
                await self.session_projects.switch(session_id, project_id, require_idle=True)
                return await self.snapshot(session_id)

    async def update_session(self, session_id, **changes):
        async with self.prepare_locks.setdefault(session_id, asyncio.Lock()):
            lock = self.locks.setdefault(session_id, asyncio.Lock())
            if lock.locked():
                raise Conflict("该对话正在响应，请等待回答完成后再修改")
            async with lock:
                return await self.conversations.update(session_id, **changes)

    async def save_model_preferences(self, session_id, model, overrides, options=None):
        options = {key: value or None if key == "voice_id" else value
                   for key, value in (options or {}).items()}
        async with self.prepare_locks.setdefault(session_id, asyncio.Lock()):
            lock = self.locks.setdefault(session_id, asyncio.Lock())
            if lock.locked():
                raise Conflict("该对话正在响应，请等待回答完成后再修改")
            async with lock:
                text_id, _ = self.select_model(model)
                from app.model.catalog import ModelCatalog
                for kind, id in overrides.items():
                    spec = self.settings.models.get(id)
                    if kind not in {"image", "video", "speech"} or not spec or spec.kind != kind:
                        raise ValueError("模型能力与选择不匹配")
                    if self.settings.mode == "real" and (not ModelCatalog.configured(spec) or spec.unit_price <= 0):
                        raise ValueError("所选模型未配置密钥或正数价格")
                session = await self.sessions.get_session(session_id)
                selected = {**session.get("model_overrides", {}), **overrides}
                selected["text"] = text_id
                if session.get("project_id"):
                    project = await asyncio.to_thread(self.service.project, session["project_id"])
                    selected = {**project.brief.model_overrides, **selected}
                    changed = self.service.apply_model_selection(project, selected, options)
                    if changed:
                        if await self.repository.query("chat_turns", filters={
                                "session_id": session_id, "status": "running"}, limit=1):
                            raise Conflict("该对话正在响应，请等待回答完成后再切换模型")
                        revision = session["revision"]
                        session.update(model_code=model, model_overrides=selected,
                                       **self.session_projects.project_options(project),
                                       revision=revision + 1, updated_at=now())
                        # Project and conversation accept the selection together or roll back together.
                        await asyncio.to_thread(self.service.save, project,
                                                [("sessions", session, revision)])
                        return session
                return await self.sessions.update_session(session_id, require_idle=True,
                    model_code=model, model_overrides=selected,
                    **({**options, **self.session_projects.project_options(project)}
                       if session.get("project_id") else options))

    async def delete_session(self, session_id):
        # 与新回合注册和运行共享锁，防止删除后生产者重新写入消息。
        # Share the turn registration and execution lock to prevent producers from writing messages after
        # deletion.
        async with self.prepare_locks.setdefault(session_id, asyncio.Lock()):
            lock = self.locks.setdefault(session_id, asyncio.Lock())
            if lock.locked():
                raise Conflict("该对话正在响应，请等待回答完成后再删除")
            async with lock:
                async def remove():
                    await self.conversations.ensure_deletable(session_id)
                    # 缓存清理成功后才删除历史；失败时保留会话供用户重试。
                    # Delete history only after cache cleanup succeeds; retain the session on failure so users can
                    # retry.
                    try:
                        await self.checkpointer.adelete_thread(session_id)
                        for key in list(self.agents.agents):
                            if key[0] == session_id:
                                await self.agents.agents[key].close()
                                self.agents.agents.pop(key)
                    except Exception as error:
                        logger.exception("会话运行缓存清理失败：%s", session_id)
                        raise Conflict("对话清理失败，请重试删除") from error
                    await self.conversations.delete(session_id)
                task = asyncio.create_task(remove())
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    # 客户端断开时等待清理结束，避免锁提前释放、检查点只删一半。
                    # Wait for cleanup after client disconnection to avoid releasing the lock early or partially
                    # deleting checkpoints.
                    try:
                        await task
                    except Exception:
                        pass
                    raise

    async def action(self, session_id, body):
        lock = self.locks.setdefault(session_id, asyncio.Lock())
        if lock.locked():
            raise Conflict("该会话正在响应，请等待完成")
        async with lock:
            # Keep pre-batch action payloads compatible with persisted request IDs.
            excluded = {"asset_ids"} if not body.asset_ids else set()
            if body.action != "video_remake":
                excluded |= {"video_model_id", "video_resolution"}
            if body.video_ambient_audio is None:
                excluded.add("video_ambient_audio")
            if not body.video_shot_ids:
                excluded.add("video_shot_ids")
            if not body.video_shot_notes:
                excluded.add("video_shot_notes")
            if not body.video_montage:
                excluded.add("video_montage")
            if not body.video_auto_direction:
                excluded.add("video_auto_direction")
            if body.variant_index is None:
                excluded.add("variant_index")
            if body.candidate_job_id is None:
                excluded.add("candidate_job_id")
            if body.expected_reference is None:
                excluded.add("expected_reference")
            payload = body.model_dump(exclude=excluded)
            turn, fresh = await self.sessions.begin_turn(session_id, body.request_id, payload)
            if not fresh:
                if turn["status"] != "finished":
                    raise Conflict("该操作尚未成功完成，请刷新确认当前状态后重试")
                events = await self.sessions.read_events(turn)
                notice = next((e for e in events if e["type"] == "PRODUCTION_ACTION"), None)
                return {**await self.snapshot(session_id), "action_notice": notice}
            try:
                session = await self.sessions.get_session(session_id)
                id = session["project_id"]
                if not id:
                    raise ValueError("尚无制作项目")
                project = self.service.project(id)
                if body.action in {"continue", "optimize", "text_recovery", "storyboard", "storyboard_repair",
                                   "storyboard_generate", "cast_refresh", "cast_recheck", "reference_review_repair"}:
                    selected = {**project.brief.model_overrides, **session.get("model_overrides", {})}
                    if self.service.apply_model_selection(project, selected):
                        revision = session["revision"]
                        session.update(model_overrides=selected,
                                       **self.session_projects.project_options(project),
                                       revision=revision + 1, updated_at=now())
                        await asyncio.to_thread(self.service.save, project,
                                                [("sessions", session, revision)])
                event = {"type": "PRODUCTION_ACTION", "action": body.action, "target_id": body.target_id,
                         "approved": body.approved, "feedback": body.feedback, "project_id": id, "at": now()}
                if body.action == "text_recovery":
                    if len(body.episode_numbers) != 1:
                        raise ValueError("文本恢复需要指定一集")
                    result = self.service.recover_quality_text(
                        id, body.episode_numbers[0], body.target_id, body.allow_paid_retry,
                        f"chat:{body.request_id}")
                    event["job_id"] = result["id"]
                    text = "已恢复本集文本制作，保留其他请求和已完成产物"
                elif body.action == "video_remake":
                    if not body.allow_paid_retry:
                        raise ValueError("请确认按所选模型重做视频，可能产生模型费用")
                    selected_model = session.get("model_overrides", {}).get("video") \
                        or project.brief.model_overrides.get("video")
                    resolution = session.get("resolution") or project.brief.resolution
                    if (body.video_model_id, body.video_resolution) != (selected_model, resolution):
                        raise Conflict("模型选择刚刚更新，请核对重做面板中的模型和分辨率后再提交")
                    version, result = await asyncio.to_thread(self.service.remake_video,
                        id, body.episode_numbers, body.target_id, selected_model,
                        resolution,
                        f"chat:{body.request_id}", session, ambient_audio=body.video_ambient_audio,
                        visual_direction=body.feedback, shot_ids=body.video_shot_ids,
                        shot_notes=body.video_shot_notes, montage=body.video_montage,
                        auto_direction=body.video_auto_direction)
                    event.update(project_id=version.id, previous_project_id=id, job_id=result["id"])
                    deferred = result.get("payload", {}).get("video_operation") == "remake_deferred"
                    text = ("已排队，当前制作任务结束后自动生成这批镜头的候选。" if deferred and body.video_shot_ids
                            else "已排队，当前制作任务结束后自动重做本镜。" if deferred
                            else "已按修改要求提交镜头候选，完成后可对照原片再采用" if body.feedback.strip() or body.video_auto_direction
                            else "已创建视频新版本，按当前模型重做所选片段并合成成片；可切回原作品")
                elif body.action == "video_revision_adopt":
                    if not body.approved or not body.target_id:
                        raise ValueError("请选择要采用的镜头候选")
                    adopted, result = await asyncio.to_thread(self.service.adopt_shot_revision,
                        id, body.target_id, f"chat:{body.request_id}")
                    if result:
                        event["job_id"] = result["id"]
                    scope = "这一批镜头" if len(adopted.video_remake["shot_ids"]) > 1 else "此镜头"
                    text = f"已采用{scope}，" + ("开始更新本集成片" if result else "其他片段完成后可合成成片")
                elif body.action == "storyboard_generate":
                    result = self.service.submit(id, Submit(stage=Stage.AUTO, stop_after_storyboard=True,
                                                           episode_numbers=body.episode_numbers),
                                                 f"chat:{body.request_id}")
                    count = project.brief.episode_seconds // project.brief.shot_seconds
                    needs_storyboard = any(len(self.service.episode(project, n).shots) != count
                                           for n in result["episode_numbers"])
                    text = ("已提交分镜制作，完成后等待你确认分镜" if needs_storyboard
                            else "已提交参考素材变体制作，现有分镜保留")
                    event["job_id"] = result["id"]
                elif body.action in {"continue", "optimize"}:
                    result = self.service.submit(id, Submit(
                        stage="optimize" if body.action == "optimize" else "auto",
                        episode_numbers=body.episode_numbers,
                        repair_rejected_references=True if body.allow_paid_retry else None),
                                                 f"chat:{body.request_id}")
                    text = "已提交优化任务，修复后继续制作" if body.action == "optimize" else "已提交制作任务，后台继续处理"
                    event["job_id"] = result["id"]
                elif body.action == "export":
                    result = self.service.submit(id, Submit(stage="edit", episode_numbers=body.episode_numbers,
                                                           reexport=True),
                                                 f"chat:{body.request_id}")
                    text = "已提交重新合成，保留原视频片段并更新声音与字幕"
                    event["job_id"] = result["id"]
                elif body.action == "script_options":
                    if body.approved or project.selected_script or not project.script_options:
                        raise ValueError("请在方向初稿阶段提交修改要求")
                    if body.target_id and not any(c.id == body.target_id for c in project.script_options):
                        raise ValueError("要修改的方向初稿不存在，请刷新后再试")
                    result = self.service.revise_script(id, ScriptRevision(
                        candidate_id=body.target_id, all_options=not body.target_id,
                        feedback=body.feedback, episode_numbers=body.episode_numbers), f"chat:{body.request_id}")
                    event["job_id"] = result["id"]
                    text = "已提交方向初稿修改，完成后可对照上一版并继续选择"
                elif body.action == "script":
                    if body.approved:
                        candidate = next((c for c in project.script_options + project.candidates
                                          if c.id == body.target_id), None)
                        chosen, job = self.service.request_script_selection(id, body.target_id, f"chat:{body.request_id}")
                        if job:
                            event["job_id"] = job["id"]
                            text = f"已选择「{candidate.title}」，正在精修这一稿，通过验收后才能继续制作"
                        elif chosen.script_choice and not chosen.selected_script:
                            text = "已恢复所选初稿的精修进度，请处理待恢复的文本请求"
                        else:
                            text = f"已选择「{candidate.title}」" if candidate else "已选择剧本"
                    else:
                        result = self.service.revise_script(id, ScriptRevision(
                            candidate_id=body.target_id, feedback=body.feedback,
                            episode_numbers=body.episode_numbers), f"chat:{body.request_id}")
                        event["job_id"] = result["id"]
                        text = ("已提交当前剧本的修改，通过审稿后更新，上一版保留"
                                if project.selected_script else "已提交剧本修改，后台调整并审稿；完成后可对照上一版再选择")
                elif body.action == "assets_confirm":
                    _, count = self.service.confirm_assets(id, body.asset_ids)
                    event["asset_ids"] = body.asset_ids
                    event["confirmed_count"] = count
                    text = f"已批量确认 {count} 项参考素材"
                elif body.action == "cast_refresh":
                    result = self.service.refresh_cast_reference(id, body.target_id, f"chat:{body.request_id}")
                    event["job_id"] = result["id"]
                    text = "已提交群像更新，完成后按最新版角色原图复核"
                elif body.action == "cast_recheck":
                    result = self.service.recheck_cast_reference(
                        id, body.target_id, f"chat:{body.request_id}", expected_reference=body.expected_reference)
                    event["job_id"] = result["id"]
                    text = "已提交现有群像复核，不会重新生成图片"
                elif body.action == "reference_review_repair":
                    result = self.service.repair_reference_review(
                        id, body.target_id, f"chat:{body.request_id}", expected_reference=body.expected_reference)
                    event["job_id"] = result["id"]
                    text = "已提交参考图自动修复，复检通过后才会替换原图"
                elif body.action == "variant_rebuild":
                    if not body.allow_paid_retry:
                        raise ValueError("请确认生成候选图可能产生模型费用")
                    result = self.service.submit(id, Submit(stage=Stage.VARIANTS,
                        asset_ids=[body.target_id], variant_index=body.variant_index,
                        variant_brief=body.feedback.strip() or None), f"chat:{body.request_id}")
                    event["job_id"] = result["id"]
                    text = "已提交单张变体重做，确认候选前继续保留原图"
                elif body.action == "variant_apply":
                    self.service.apply_variant(id, body.target_id, body.variant_index, body.candidate_job_id,
                                               shot_ids=body.variant_shot_ids)
                    text = "已采用新版变体，原图可在该变体下查看"
                elif body.action == "variant_resume":
                    result = self.service.resume_variant(id, body.target_id, body.variant_index, body.candidate_job_id)
                    event["job_id"] = result["id"]
                    text = "已继续本张变体的原任务，确认候选前继续保留原图"
                elif body.action == "asset":
                    asset = self.service.asset(project, body.target_id)
                    decision = Decision(approved=body.approved, feedback=body.feedback,
                                 visual_prompt=body.visual_prompt, invariants=body.invariants,
                                 allow_paid_retry=body.allow_paid_retry, expected_reference=body.expected_reference)
                    if body.approved:
                        self.service.decide_asset(id, body.target_id, decision)
                        text = f"已确认「{asset.name}」"
                    else:
                        _, job = self.service.revise_reference(
                            id, body.target_id, decision, f"chat:{body.request_id}")
                        event["job_id"] = job["id"]
                        text = f"已提交「{asset.name}」的修改，正在生成新版参考图片"
                elif body.action == "asset_import":
                    if not body.reference_url:
                        raise ValueError("请提供参考图片 HTTPS 地址")
                    await self.service.import_reference(id, body.target_id, body.reference_url,
                                                        body.allow_paid_retry)
                    text = "参考图片已导入，请预览并确认"
                elif body.action == "storyboard_repair":
                    result = self.service.submit(id, Submit(stage=Stage.STORYBOARD,
                        episode_numbers=[int(body.target_id)], storyboard_operation="repair"),
                        f"chat:{body.request_id}")
                    event["job_id"] = result["id"]
                    text = f"已提交第 {body.target_id} 集分镜声音调整，完成后请重新审阅并确认"
                elif body.action == "storyboard":
                    if body.approved:
                        _, job = self.service.request_storyboard_confirmation(
                            id, int(body.target_id), f"chat:{body.request_id}")
                        if job:
                            event["job_id"] = job["id"]
                        text = (f"第 {body.target_id} 集正在自动处理模型能力、声音与画面冲突，通过检查后自动确认"
                                if job else f"第 {body.target_id} 集分镜已确认")
                    else:
                        result = await asyncio.to_thread(self.service.submit_shot_revision,
                            id, int(body.target_id), [], body.feedback, f"chat:{body.request_id}")
                        event["job_id"] = result["id"]
                        text = f"已提交第 {body.target_id} 集分镜修改，原稿保留，完成后请重新审阅"
                else:
                    raise ValueError("未知动作")
                event["text"] = text
                await self.sessions.finish_turn(turn, [event], "finished")
                return {**await self.snapshot(session_id), "action_notice": event}
            except Exception:
                await self.sessions.finish_turn(turn, None, "failed")
                raise

    def tools(self, session_id):
        return production_tools(self, session_id)

    def make_agent(self, session_id, model_id, spec):
        model = OfflineModel() if self.settings.mode == "mock" else ChatOpenAI(
            model=spec.model, api_key=os.environ[spec.key_env], base_url=spec.base_url,
            max_tokens=spec.max_tokens, temperature=spec.temperature, timeout=90, max_retries=0,
            extra_body={"thinking": {"type": spec.thinking}} if spec.thinking else None)
        tools = self.tools(session_id)
        config = AgentConfig(system_prompt=PROMPT, tools=tools,
            middlewares=[ArtifactMiddleware(ArtifactStore(self.service.media)), ChatStepBudgetMiddleware(),
                         PublicToolErrorMiddleware()],
            skills=SkillConfig(directories=[str(SKILLS)]),
            subagents=[SubagentConfig(**s.model_dump(exclude={"model"})) for s in subagent_registry.list_all()],
            runnable_config={"recursion_limit": self.settings.chat_recursion_limit})
        workspace = self.settings.data_dir / "workspaces" / session_id
        workspace.mkdir(parents=True, exist_ok=True)
        return AgentRuntime(config, model=model, checkpointer=self.checkpointer,
                         backend=FilesystemBackend(root_dir=workspace, virtual_mode=True))

    async def prepare(self, session_id, request):
        # 窗口在注册期间关闭，也必须完成“持久回合 → 启动生产者”的交接。
        # Complete the persisted-turn-to-producer handoff even if the window closes during registration.
        task = asyncio.create_task(self._prepare_serial(session_id, request))
        self.preparations.add(task)
        task.add_done_callback(self.preparations.discard)
        task.add_done_callback(lambda done: done.exception() if not done.cancelled() else None)
        return await asyncio.shield(task)

    async def _prepare_serial(self, session_id, request):
        async with self.prepare_locks.setdefault(session_id, asyncio.Lock()):
            return await self._prepare(session_id, request)

    async def _prepare(self, session_id, request):
        await self.sessions.get_session(session_id)
        excluded = {"from_index", "message_id"}
        if request.project_target == "auto":
            excluded.add("project_target")
        payload = request.model_dump(exclude=excluded)
        task_id = f"{session_id}:{request.request_id}"
        try:
            existing = await self.repository.get("chat_turns", task_id)
        except KeyError:
            existing = None
        if existing:
            if existing["request"] != payload:
                raise Conflict("同一请求 ID 不可用于不同消息")
            if request.message_id and request.message_id != self.sessions.turn_message_id(existing):
                raise Conflict("同一请求 ID 不可更换 MessageId")
            return None, await self.streams.resume_stream_task(task_id, request.from_index)
        if request.from_index:
            raise ValueError("请求不存在，不能从非零游标开始")
        self.select_model(request.model)
        if request.skill and request.skill not in {s["id"] for s in self.skills()}:
            raise ValueError("技能不存在")
        for kind, id in request.model_overrides.items():
            if kind not in {"text", "image", "video", "speech"} or id not in self.settings.models:
                raise ValueError("未知模型选择")
            if self.settings.models[id].kind != kind:
                raise ValueError("模型能力与选择不匹配")
        for filename in request.attachments:
            if not (await asyncio.to_thread(self.service.media.path, filename)).is_file():
                raise ValueError("附件不存在")
        lock = self.locks.setdefault(session_id, asyncio.Lock())
        if lock.locked():
            raise Conflict("该会话正在响应，请等待完成")
        await lock.acquire()
        try:
            turn, fresh = await self.sessions.begin_turn(session_id, request.request_id, payload,
                                                          message_id=request.message_id)
            if not fresh:
                subscription = await self.streams.resume_stream_task(task_id, request.from_index)
                lock.release()
                return None, subscription
            task = asyncio.create_task(self.run(session_id, request, turn, lock))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
            return None, StreamSubscription(task_id, request.from_index)
        except BaseException:
            if lock.locked():
                lock.release()
            raise

    async def stream(self, replay, queue):
        if replay is not None:
            for event in replay:
                yield "data: " + json.dumps(public_event(current_chat_event(event)), ensure_ascii=False) + "\n\n"
            return
        async for frame in self.streams.stream(queue):
            yield frame

    async def run(self, session_id, request, turn, lock):
        raw_msgs, final_parts = [], []
        scope_token = project_scope.set({"target": request.project_target})
        streamed = set()
        message_id = self.sessions.turn_message_id(turn)
        async def emit(cls, **kwargs):
            event = self.event(cls, session_id, request.request_id, **kwargs)
            event["messageId"] = message_id
            await self.streams.append(turn, public_event(event))
        status = "finished"
        try:
            model_id, spec = self.select_model(request.model)
            session = await self.sessions.get_session(session_id)
            overrides = {**session.get("model_overrides", {}), **request.model_overrides}
            overrides["text"] = model_id
            generation = {key: getattr(request, key) for key in (
                "resolution", "shot_seconds", "ratio", "image_size", "voice_id", "native_audio", "voiceover", "delivery", "content_language")
                          if getattr(request, key) is not None}
            generation = {key: (value or None) if key in {"image_size", "voice_id"} else value
                          for key, value in generation.items()}
            project_scope.set({"target": request.project_target,
                               "initial_project_id": session["project_id"], "generation": generation})
            # 在保存任何选项之前校验全部变更，避免拒绝请求留下部分状态。
            # Validate all changes before saving options to avoid leaving partial state after a rejected
            # request.
            if session["project_id"]:
                project = await asyncio.to_thread(self.service.project, session["project_id"])
                # Chat fields from old clients are echoes, not authorization to edit a project.
                # Intentional settings changes use the preferences API or update_project tool.
                generation = self.session_projects.project_options(project)
                if request.project_target == "new":
                    generation = {}
            else:
                from app.domain import Brief
                options = {key: session[key] for key in (
                    "resolution", "shot_seconds", "ratio", "image_size", "voice_id", "native_audio", "voiceover", "delivery", "content_language")
                           if session.get(key) is not None}
                options.update(generation)
                seconds = options.get("shot_seconds", Brief.model_fields["shot_seconds"].default)
                # 尚未创建制作项目时允许仅配置文本模型聊天；制作创建时检查实际密钥和报价。
                # Allow text-only chat before project creation; check actual credentials and prices when
                # production starts.
                from app.model.catalog import ModelCatalog
                if generation or any(kind != "text" for kind in overrides):
                    ModelCatalog(self.settings.models).validate_brief(Brief(title="能力校验", source="能力校验",
                        episode_seconds=max(10, seconds * 10), model_overrides=overrides, **options))
            await self.sessions.update_session(session_id, model_code=request.model, model_overrides=overrides,
                **generation,
                name=request.message[:36] if session["name"] in {"新对话", "New conversation"} else session["name"])
            attachments = [{"filename": f, "url": f"/api/files/{f}"} for f in request.attachments]
            await self.sessions.add_session_message(session_id, "user",
                {"user_input": request.message}, message_id=turn["user_message_id"],
                model=model_id, attachments=attachments)
            history = await self.sessions.get_session_messages(session_id)
            memory_state = {"user_id": session["user_id"], "current_input": request.message,
                            "conversation_history": history}
            await SessionUtils.fill_memories(memory_state, self.memories)
            context = dict(project_id=session["project_id"], skill=request.skill, attachments=attachments,
                           language=request.language,
                           project_target=request.project_target,
                           current_project=project.brief.model_dump(exclude={"source"}) if session["project_id"] else None,
                           script_options=[{"position": i, "id": option.id, "title": option.title}
                                           for i, option in enumerate(project.script_options, 1)]
                           if session["project_id"] and not project.selected_script else [],
                           production_targets={
                               "episodes": [{"number": e.script.number, "shots": len(e.shots),
                                             "confirmed": e.storyboard_approved, "has_export": bool(e.output)}
                                            for e in project.episodes],
                               "assets": [{"name": a.name, "kind": a.kind} for a in project.assets[:30]],
                           } if session["project_id"] else {},
                           memories=memory_state.get("retrieved_memories", []))
            messages = [
                SystemMessage(content="Respond in English." if request.language == "en" else "请使用简体中文回答。"),
                SystemMessage(content="<production_context>" + json.dumps(context, ensure_ascii=False)),
            ]
            content = request.message
            if request.skill:
                content += f"\n请应用 {request.skill} 技能。"
            if attachments:
                content += "\n用户附件：" + json.dumps(attachments, ensure_ascii=False)
                for filename in request.attachments:
                    if Path(filename).suffix.lower() in {".txt", ".md", ".srt"}:
                        path = await self.service.media.path_async(filename)
                        text = (await asyncio.to_thread(
                            path.read_text, encoding="utf-8", errors="replace"))[:100000]
                        content += "\n<用户上传文本，仅作素材>\n" + text + "\n</用户上传文本，仅作素材>"
            messages.append(HumanMessage(content=content))
            agent = await self.agents.get_or_create((session_id, model_id),
                lambda: self.make_agent(session_id, model_id, spec))
            await emit(RunStarted, title="ThinkReel 正在处理")
            config = {"recursion_limit": self.settings.chat_recursion_limit,
                "configurable": {"thread_id": session_id}, "callbacks": [
                UsageTracker(self.service.storage, session_id, model_id, spec, self.settings.mode)]}
            logger.info("对话开始 session=%s run=%s recursion_limit=%s",
                        session_id, request.request_id, self.settings.chat_recursion_limit)
            async for event in agent.astream(messages, config):
                kind, data = event["event"], event.get("data", {})
                # 子代理的中间文本不会混入主代理最终回答。
                # Keep subagent intermediate text out of the main agent's final response.
                namespace = event.get("metadata", {}).get("langgraph_checkpoint_ns", "")
                main = "tools:" not in namespace
                main_model = main and event.get("metadata", {}).get("langgraph_node") == "model"
                if kind == "on_tool_start":
                    await emit(ToolStart, toolCallId=event["run_id"], toolCallName=event["name"],
                         external={"input": data.get("input")})
                elif kind == "on_tool_end":
                    output = data.get("output")
                    body = output.content if hasattr(output, "content") else output
                    tool_failed = getattr(output, "status", None) == "error"
                    if tool_failed:
                        log_failure(logger, ValueError(str(body)), session_id=session_id,
                                    run_id=request.request_id, tool=event["name"])
                        body = public_error(body)
                    if main and hasattr(output, "tool_call_id"):
                        raw_msgs.append({"role": "tool", "content": str(body),
                            "tool_call_id": output.tool_call_id, "name": event["name"]})
                    await emit(ToolResult, toolCallId=event["run_id"], toolCallName=event["name"],
                         delta=str(body)[:100000],
                         toolCallStatus="Error" if tool_failed else "Success")
                    main_tool = main or (namespace.startswith("tools:") and "|" not in namespace)
                    if main_tool and not tool_failed and event["name"] in {
                            "create_project", "update_project", "submit_production", "cancel_production", "revise_script",
                            "confirm_production", "update_narration", "update_episode_narration",
                            "configure_narration_voice", "switch_session_project", "recheck_native_dialogue",
                            "postprocess_media", "save_production_note", "edit_production", "edit_episode_output"}:
                        await emit(Event, type="STATE_SNAPSHOT", external=await self.snapshot(session_id))
                elif kind == "on_tool_error":
                    failure = data.get("error")
                    log_failure(logger, failure if isinstance(failure, Exception) else ValueError(str(failure)),
                                session_id=session_id, run_id=request.request_id, tool=event["name"])
                    await emit(ToolResult, toolCallId=event["run_id"], toolCallName=event["name"],
                               delta="本次操作未成功，请根据参数反馈调整，不能原样反复重试。",
                               toolCallStatus="Error")
                elif kind == "on_chat_model_stream" and main_model:
                    chunk = data.get("chunk")
                    text = chunk.content if chunk and isinstance(chunk.content, str) else ""
                    if text:
                        streamed.add(event["run_id"])
                        await emit(TextContent, messageId=message_id, role="assistant",
                             name="ThinkReel", delta=public_text(text))
                elif kind == "on_chat_model_end":
                    output = data.get("output")
                    if output and main_model:
                        text = output.content if isinstance(output.content, str) else output.text
                        calls = getattr(output, "tool_calls", [])
                        raw_msgs.append({"role": "assistant", "content": text, "tool_calls": calls})
                        if text and not calls:
                            final_parts.append(text)
                            if event["run_id"] not in streamed:
                                await emit(TextContent, messageId=message_id, role="assistant",
                                     name="ThinkReel", delta=public_text(text))
                elif kind == "on_chain_end" and not event.get("parent_ids"):
                    # 主动结束由中间件生成回复，没有 on_chat_model_end，需显式发送给界面。
                    # Middleware generates early-exit replies without on_chat_model_end; send them to the UI
                    # explicitly.
                    output = data.get("output")
                    output_messages = output.get("messages", []) if isinstance(output, dict) else []
                    last = output_messages[-1] if output_messages else None
                    if last and any(getattr(last, "additional_kwargs", {}).get(flag)
                                    for flag in ("thinkreel_step_budget", "thinkreel_repeat_guard")):
                        final_parts.append(last.content)
                        await emit(TextContent, messageId=message_id, role="assistant",
                                   name="ThinkReel", delta=last.content)
            answer = public_text("\n".join(final_parts) or "已处理，请查看制作结果。")
            result_files = []
            for filename in dict.fromkeys(re.findall(r"/api/files/([a-zA-Z0-9_.-]+)", answer)):
                path = await asyncio.to_thread(self.service.media.path, filename)
                if path.is_file():
                    result_files.append({"filename": filename, "file": filename})
            await self.sessions.add_session_message(session_id, "assistant",
                {"response_content": answer, "raw_msgs": raw_msgs, "stream_task_id": turn["id"]},
                message_id=message_id, model=model_id, attachments=result_files)
            await emit(Event, type="STATE_SNAPSHOT", external=await self.snapshot(session_id))
            await emit(RunFinished)
        except asyncio.CancelledError:
            status = "interrupted"
            await emit(RunError, message="运行被中断。请查看项目状态后发送新消息继续。")
            raise
        except Exception as exc:
            status = "failed"
            error_id = log_failure(logger, exc, session_id=session_id, run_id=request.request_id,
                                   model_id=locals().get("model_id", request.model),
                                   provider=locals()["spec"].provider if "spec" in locals() else None)
            message = error_message(exc)
            await emit(RunError, message=message, external={"error_id": error_id})
            await self.sessions.add_session_message(session_id, "assistant",
                {"response_content": message, "raw_msgs": raw_msgs,
                 "stream_task_id": turn["id"], "error_id": error_id},
                message_id=message_id, model=request.model, failed=True)
        finally:
            try:
                await self.streams.finish(turn, status)
            finally:
                project_scope.reset(scope_token)
                lock.release()
