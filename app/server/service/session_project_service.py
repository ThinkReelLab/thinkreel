"""Session-scoped project history, including recovery from persisted legacy tool/snapshot events."""
import asyncio
import json

from app.storage.errors import Conflict
from app.server.service.async_io import run_io


class SessionProjectService:
    @staticmethod
    def project_options(project):
        brief = project.brief
        return {**{key: getattr(brief, key) for key in (
            "resolution", "shot_seconds", "ratio", "image_size", "voice_id",
            "native_audio", "voiceover", "content_language")},
            "delivery": brief.delivery.model_dump()}

    def __init__(self, sessions, service):
        self.sessions, self.service = sessions, service
        self.recovered = set()
        self.locks = {}

    async def recover(self, session_id):
        async with self.locks.setdefault(session_id, asyncio.Lock()):
            if session_id in self.recovered:
                return
            session = await self.sessions.get_session(session_id)
            ids = {session["project_id"]} - {None}
            turns = await self.sessions.repository.query("chat_turns", filters={"session_id": session_id})
            for turn in turns:
                events = await self.sessions.repository.query("chat_events",
                    filters={"turn_id": turn["id"], "type": "STATE_SNAPSHOT"})
                for row in events:
                    snapshot = row["event"].get("external") or {}
                    if (snapshot.get("session") or {}).get("id") == session_id:
                        id = (snapshot.get("project") or {}).get("id")
                        if isinstance(id, str):
                            ids.add(id)
            messages = await self.sessions.get_session_messages(session_id)
            for message in messages:
                if message["role"] != "assistant" or not isinstance(message.get("content"), dict):
                    continue
                for raw in message["content"].get("raw_msgs") or []:
                    if not isinstance(raw, dict) or raw.get("role") != "tool" or raw.get("name") not in {"create_project", "update_project", "submit_production"}:
                        continue
                    try:
                        result = json.loads(raw["content"])
                    except (ValueError, TypeError, KeyError):
                        continue
                    if not isinstance(result, dict):
                        continue
                    for key in ("project_id", "previous_project_id"):
                        if isinstance(result.get(key), str):
                            ids.add(result[key])
            await self.sessions.remember_projects(session_id, sorted(ids))
            self.recovered.add(session_id)

    async def list(self, session_id):
        await self.recover(session_id)
        session = await self.sessions.get_session(session_id)
        links = await self.sessions.project_links(session_id)
        roots = await self.sessions.repository.get_many("projects", [link["project_id"] for link in links])
        result = [{"id": root["id"], "title": root["title"], "created_at": root["created_at"],
                 "updated_at": root["updated_at"], "current": root["id"] == session["project_id"],
                 "reserved_cny": root["reserved_micro_cny"] / 1_000_000,
                 "budget_cny": root["budget_micro_cny"] / 1_000_000}
                for link in links if (root := roots.get(link["project_id"]))]
        return sorted(result, key=lambda item: (item["created_at"], item["id"]))

    async def switch(self, session_id, project_id, *, require_idle=False):
        projects = await self.list(session_id)
        if project_id not in {project["id"] for project in projects}:
            raise ValueError("只能切换到当前会话中的项目，请先查看项目列表")
        project = await run_io(self.service.project, project_id)
        # Restore project specifications while retaining the conversation's explicit model preferences.
        await self.sessions.update_session(session_id, project_id=project_id,
                                           require_idle=require_idle,
                                           **self.project_options(project))
        return project

    async def ensure_idle(self, session_id):
        turns = await self.sessions.repository.query("chat_turns", filters={"session_id": session_id,
                                                                          "status": "running"})
        if turns:
            raise Conflict("该对话正在响应，请等待回答完成后再切换项目")
