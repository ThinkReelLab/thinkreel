# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Scoped storyboard and execution prompt revisions used by chat and the panel."""
import hashlib
import json

from pydantic import Field

from app.domain import Schema, Shot, Stage, uid
from app.domain.narration import estimate_narration, voice_window
from app.prompt import production as prompts
from app.domain.asset_visuals import VISUAL_REVISION_RULE, asset_prompt_context
from app.server.service.async_io import run_io
from app.storage.errors import Conflict
from app.utils.time import now


PLAN_FIELDS = {"beat", "visual", "camera", "start_state", "end_state", "continuity",
               "narration", "narration_start", "speech_plan", "speech_beats", "subtitle_cues",
               "audio_source", "sound", "asset_ids", "asset_variants"}
PRIVATE_FIELDS = {"video_prompt", "request", "remote", "clip", "voice", "preflight", "dialogue_check"}
AUDIO_FIELDS = {"narration", "narration_start", "speech_plan", "speech_beats", "audio_source"}


class ShotRevision(Schema):
    shot_id: str
    changes: dict


class ShotRevisions(Schema):
    shots: list[ShotRevision] = Field(min_length=1, max_length=12)


class ProductionRevisionOperations:
    @staticmethod
    def revision_fingerprint(shots):
        return hashlib.sha256(
            json.dumps([s.model_dump(mode="json") for s in shots], ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()

    @staticmethod
    def revision_shots(episode, orders):
        if orders and (len(set(orders)) != len(orders) or not set(orders) <= {s.order for s in episode.shots}):
            raise ValueError("指定的镜头编号不存在或重复")
        targets = [s for s in episode.shots if not orders or s.order in orders]
        if not targets:
            raise ValueError("当前分集还没有分镜")
        if any(s.remote or s.clip for s in targets):
            raise Conflict("目标镜头已有视频或待核实的任务；请先恢复原任务，或保留原片并重做视频新版本")
        return targets

    def submit_shot_revision(self, id, number, orders, feedback, key, *, prompt_only=False):
        feedback = feedback.strip()
        if not feedback or len(feedback) > 4000:
            raise ValueError("请填写不超过 4000 字的镜头修改要求")
        if not key or len(key) > 150:
            raise ValueError("请提供有效 Idempotency-Key")
        stage = Stage.PROMPTS if prompt_only else Stage.STORYBOARD
        payload = {"shot_revision": "prompt" if prompt_only else "storyboard", "feedback": feedback,
                   "episode_number": number, "shot_orders": sorted(orders)}
        for previous in self.jobs(id):
            if previous["key"] == key:
                if {k: v for k, v in previous["payload"].items() if k != "original_fingerprint"} != payload:
                    raise Conflict("同一幂等键不能提交不同任务")
                return previous
        project = self.project(id)
        self.editable(project)
        episode = self.episode(project, number)
        self.require_storyboard_text_recovery(project, [number])
        targets = self.revision_shots(episode, orders)
        self.validate_plan(project, episode.shots, count=len(episode.shots))
        if prompt_only and not episode.storyboard_approved:
            raise Conflict("请先确认分镜，再单独修改视频提示词")
        timestamp = now()
        job = {"id": uid(), "revision": 0, "project_id": id, "key": key, "stage": stage.value,
               "episode_numbers": [number], "status": "queued", "created_at": timestamp,
               "updated_at": timestamp, "cancel_requested": False, "error": "", "events": [],
               "payload": {**payload, "original_fingerprint": self.revision_fingerprint(targets)}}
        self.save(project, [("jobs", job, None)])
        return job

    async def execute_shot_revision(self, project, job):
        payload = job["payload"]
        episode = self.episode(project, payload["episode_number"])
        if any(item["job_id"] == job["id"] for item in episode.storyboard_revisions):
            return
        targets = self.revision_shots(episode, payload["shot_orders"])
        if self.revision_fingerprint(targets) != payload["original_fingerprint"]:
            raise Conflict("镜头已改变，请按当前版本重新提出修改")
        prompt_only = payload["shot_revision"] == "prompt"
        allowed = {"video_prompt"} if prompt_only else PLAN_FIELDS
        changed = {}
        for index in range(0, len(targets), 12):
            batch = targets[index:index + 12]
            numbers = {s.order for s in batch}
            context = {"job": job["id"], "feedback": payload["feedback"], "allowed_fields": sorted(allowed),
                       "project": prompts.context(project), "episode": episode.script.model_dump(),
                       "assets": [{**asset_prompt_context(a, fields=("id", "name", "description", "approved")),
                                   "variants": len(a.variants)} for a in project.assets],
                       "shots": [s.model_dump(include=PLAN_FIELDS | {"id", "order", "duration", "video_prompt"})
                                 for s in batch],
                       "neighbor_context": [s.model_dump(include={"order", "beat", "start_state", "end_state"})
                                            for s in episode.shots if s.order not in numbers and
                                            (s.order - 1 in numbers or s.order + 1 in numbers)]}
            task = (
                "按 feedback 修改已有镜头，每个目标 ID 返回一条 changes，仅列出需要改变的 allowed_fields，"
                "没有变化用空对象。不能改镜头 ID、时长、顺序和未指定镜头。按项目语言写，保留未要求改动的内容。"
                "尊重上下镜连续性和已登记素材。若改声音，音画相关字段保持一致；speech_beats 变更须与朗读文本同步。"
                "仅修改视频提示词时只写可执行画面、动作、机位与时序，禁止另写旁白或改变已确定的声音计划。"
                "用户明确给出需要逐字使用的文本时原样写入相应字段。\n"
                + (VISUAL_REVISION_RULE + "\n" if any(a.get("appearance_revision") for a in context["assets"]) else "")
                + json.dumps(context, ensure_ascii=False))
            await run_io(self.checkpoint, job, f"第 {episode.script.number} 集：按要求修改镜头 "
                                               + "、".join(str(s.order) for s in batch), job["stage"])
            field = "video_prompt" if prompt_only else "visual"
            mock = {"shots": [{"shot_id": s.id, "changes": {field: (getattr(s, field) or s.visual)
                     + "\n" + payload["feedback"]}} for s in batch]}
            result = await self.text(project, task, ShotRevisions, mock)
            edits = {s.shot_id: s.changes for s in result.shots}
            if set(edits) != {s.id for s in batch} or len(edits) != len(result.shots):
                raise ValueError("镜头修改结果与指定范围不符，原稿已保留")
            for shot in batch:
                changes = {k: v for k, v in edits[shot.id].items() if getattr(shot, k, None) != v}
                if set(edits[shot.id]) - allowed:
                    raise ValueError("镜头修改包含未授权字段，原稿已保留")
                if not changes:
                    continue
                if set(changes) & AUDIO_FIELDS and shot.voice:
                    raise Conflict("目标镜头已有配音，请使用旁白或声音编辑保留既有产物")
                copy = Shot.model_validate({**shot.model_dump(), **changes})
                if not prompt_only:
                    copy.video_prompt = ""
                    if set(changes) & {"asset_ids", "asset_variants"}:
                        copy.reference_overrides, copy.reference_optimization = {}, {}
                    if set(changes) & AUDIO_FIELDS:
                        if "speech_beats" not in changes:
                            copy.speech_beats = []
                        copy.narration_timing = estimate_narration(copy.narration, voice_window(copy))
                copy.request, copy.preflight = {}, {}
                changed[shot.id] = copy
        if not changed:
            raise ValueError("没有可保存的镜头修改，原稿已保留")
        updated = [changed.get(s.id, s) for s in episode.shots]
        self.validate_plan(project, updated, count=len(updated))
        self.validate_storyboard_capabilities(project, list(changed.values()))
        self.validate_storyboard_speech(project, episode, list(changed.values()))
        if prompt_only:
            for shot in changed.values():
                if not shot.video_prompt.strip():
                    raise ValueError("视频提示词不能为空")
                model_id, _ = self.choose_shot_video_model(project, shot)
                shot.request = {**await self.build_shot_video(project, shot, model_id=model_id),
                                "_model_id": model_id}
        await run_io(self.checkpoint, job, "镜头修改完成，上一版已保留", job["stage"])
        episode.storyboard_revisions.append({"job_id": job["id"], "kind": payload["shot_revision"],
            "feedback": payload["feedback"], "created_at": now(), "previous": [
                s.model_dump(exclude=PRIVATE_FIELDS - {"video_prompt"}) for s in targets if s.id in changed]})
        episode.shots = updated
        if not prompt_only:
            episode.storyboard_approved = False
            episode.storyboard_draft = {}
        await run_io(self.save, project)
