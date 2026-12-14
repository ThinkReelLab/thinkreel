# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Queue local edits, reuse raw footage, and retain every completed export."""
from app.domain import Stage, uid
import json
import math
import base64
import re

from app.domain import Cue
from app.domain.editing import EpisodeEdit, EditGeneration, EditPlan
from app.domain.errors import TextSubmissionUnconfirmed
from app.model.providers.factory import create_provider
from app.server.service.budget_service import settle
from app.storage.local_store import Conflict
from app.server.service.async_io import run_io
from app.utils.time import now


class EditingOperations:
    async def current_edit_settings(self, project, episode):
        if episode.postproduction:
            return dict(episode.postproduction)
        cues = episode.output.get("subtitle_cues")
        if cues is None and episode.output.get("subtitles"):
            path = await self.media.path_async(episode.output["subtitles"])
            text = await run_io(path.read_text, encoding="utf-8-sig")
            cues = []
            for block in re.split(r"\n\s*\n", text.strip()) if text.strip() else []:
                match = re.fullmatch(r"\d+\n(\d+):(\d\d):(\d\d)[,.](\d{3}) --> "
                                     r"(\d+):(\d\d):(\d\d)[,.](\d{3})\n(.+)", block, re.S)
                if not match:
                    raise ValueError("无法读取原字幕时间轴，已保留原成片；请提供有效字幕时间轴")
                def seconds(parts):
                    h, m, s, ms = map(int, parts)
                    return h * 3600 + m * 60 + s + ms / 1000
                cues.append({"start": seconds(match.groups()[:4]), "end": seconds(match.groups()[4:8]),
                             "text": match[9]})
        return {"bilingual": project.brief.delivery.subtitles == "bilingual",
                "subtitles": "custom" if cues or project.brief.delivery.subtitles != "none" else "none",
                "cues": cues or []}

    def edit_generation_spec(self, project, request):
        brief = project.brief.model_copy(deep=True)
        brief.model_overrides["text"] = request.text_model
        self.settings.choose("text", brief)
        if request.target == "subtitles":
            return None
        brief.model_overrides["speech"] = request.speech_model
        brief.voice_id = request.voice_id
        _, spec = self.settings.choose("speech", brief)
        if request.voice_id and request.voice_id not in (spec.voice_ids or [spec.voice_id]):
            raise ValueError("请选择已配置的音色")
        return spec

    def submit_edit_generation(self, id, number, request, key):
        request = EditGeneration.model_validate(request)
        project = self.project(id)
        payload = {"operation": "edit_generation", "episode_number": number,
                   "settings": request.model_dump(mode="json")}
        if not key or len(key) > 150:
            raise ValueError("请提供有效 Idempotency-Key")
        for job in self.jobs(id):
            if job["key"] == key:
                if job["payload"] != payload:
                    raise Conflict("同一幂等键不能提交不同任务")
                return job
        # A new browser or idempotency key must not repay an identical failed/unknown request.
        for job in reversed(self.jobs(id)):
            if job["payload"] == payload and (job["status"] != "cancelled" or job.get("output")):
                return job
        self.editable(project)
        episode = self.episode(project, number)
        if not episode.shots or not all(s.clip.get("file") for s in episode.shots):
            raise ValueError("请先完成本集视频片段")
        self.edit_generation_spec(project, request)
        job = {"id": uid(), "revision": 0, "project_id": id, "key": key, "payload": payload,
               "stage": Stage.POSTPROCESS.value, "episode_numbers": [number], "status": "queued",
               "created_at": now(), "updated_at": now(), "cancel_requested": False, "error": "", "events": []}
        self.save(project, extra_writes=[("jobs", job, None)])
        return job

    async def save_edit_generation(self, project, job, state):
        latest = await run_io(self.storage.get, "jobs", job["id"])
        previous = latest["revision"]
        latest.update(output={"generation": state}, revision=previous + 1, updated_at=now())
        # Commit speech submission markers with billing, before sending the paid request.
        await run_io(self.save, project, [("jobs", latest, previous)])

    async def generate_edit_draft(self, project, job):
        request = EditGeneration.model_validate(job["payload"]["settings"])
        episode = self.episode(project, job["payload"]["episode_number"])
        spec = self.edit_generation_spec(project, request)
        seconds = sum(s.duration for s in episode.shots)
        latest = await run_io(self.storage.get, "jobs", job["id"])
        saved_output = latest.get("output") or {}
        if saved_output.get("target"):
            return saved_output
        state = saved_output.get("generation", {})
        if state.get("output"):
            return state["output"]
        if any(v.get("status") == "submitting" for v in state.get("voices", {}).values()):
            raise TextSubmissionUnconfirmed("配音提交结果待核实；不会自动重复付费生成，原成片已保留")
        context, cursor = [], 0
        for shot in episode.shots:
            context.append({"start": cursor, "end": cursor + shot.duration,
                            "visual": shot.visual, "narration": shot.narration})
            cursor += shot.duration
        prompt = (
            "为已完成视频生成后期配音和字幕草稿，不修改画面。只输出 EditPlan JSON。"
            "segments 按时间排列，不重叠，0<=start<end<=本集时长；最多16段，每段不跨镜头。"
            "根据画面与用户要求编写，不能声称做了语音识别，不编造画面事实。"
            "narration 是实际朗读文本，不含制作备注；caption 是画面字幕。"
            "配音保守控制在中文每秒2字或英文每秒1词，留出停顿。"
            "仅字幕模式 narration 为空；仅配音模式 caption 为空。"
            "双语字幕 caption 必须第一行中文第二行英文，同时显示；旁白只读一种语言。"
            "配音与字幕一起生成时字幕须逐段对应朗读内容，不添加未朗读内容。"
            f"\n模型与要求：{request.model_dump_json()}\n本集时长：{seconds}"
            f"\n剧情：{episode.script.synopsis}\n画面：{json.dumps(context, ensure_ascii=False)}")
        if "plan" not in state:
            mock = {"segments": [{"start": 0, "end": seconds,
                "narration": "新的故事。" if request.target != "subtitles" else "",
                "caption": ("新的故事。\nA new story." if request.bilingual else "新的故事。")
                if request.target != "voice" else ""}]}
            plan = await self.text(project, prompt, EditPlan, mock, model_code=request.text_model)
            state.update(plan=plan.model_dump(), voices={})
            await self.save_edit_generation(project, job, state)
        plan = EditPlan.model_validate(state["plan"])
        previous = 0
        cues = []
        # Validate all windows, captions and speech sizes before the first TTS call.
        for segment in plan.segments:
            if not previous <= segment.start < segment.end <= seconds:
                raise ValueError("生成的时间轴超出本集或存在重叠，原成片已保留")
            previous = segment.end
            if request.target != "voice":
                if not segment.caption.strip():
                    raise ValueError("生成的字幕正文为空")
                cues.append(Cue(start=segment.start, end=segment.end, text=segment.caption))
            if spec and (not segment.narration.strip() or len(segment.narration) > spec.max_speech_chars):
                raise ValueError("生成的旁白为空或超过配音模型长度上限")
        EpisodeEdit(cues=cues, bilingual=request.bilingual if cues else False)
        tracks = []
        for index, segment in enumerate(plan.segments if spec else []):
            await run_io(self.checkpoint, job, f"正在生成第 {index + 1} 段配音")
            shortened = state.get("shortened", {}).get(str(index), False)
            voice_key = f"{index}:short" if shortened else str(index)
            voice = state["voices"].setdefault(voice_key, {})
            if not voice:
                billing = self.reserve(project, request.speech_model, spec,
                                       len(segment.narration) / 1000, f"editing_voice:{job['id']}:{index}")
                voice.update(status="submitting", billing=billing)
                await self.save_edit_generation(project, job, state)
                if self.settings.mode == "mock":
                    voice.update(await self.media.mock_voice(segment.narration), status="generated")
                    settle(project, billing, actual=0)
                else:
                    data, info = await create_provider(spec).speech(segment.narration, request.voice_id)
                    settle(project, billing, info)
                    if info.get("remote_audio_url"):
                        voice.update(remote_audio_url=info["remote_audio_url"], status="generated")
                    else:
                        if not data:
                            raise ValueError("供应商返回空配音")
                        voice.update(audio_data=base64.b64encode(data).decode("ascii"), status="generated")
                await self.save_edit_generation(project, job, state)
            if voice["status"] == "submitting":
                raise TextSubmissionUnconfirmed("配音提交结果待核实；不会自动重复付费生成，原成片已保留")
            if not voice.get("file") and voice.get("audio_data"):
                path = self.media.new("." + spec.audio_setting.format)
                await run_io(path.write_bytes, base64.b64decode(voice["audio_data"], validate=True))
                voice.update(await run_io(self.media.artifact, path))
                voice.pop("audio_data")
                await self.save_edit_generation(project, job, state)
            if not voice.get("file") and voice.get("remote_audio_url"):
                voice.update(await self.media.download(voice["remote_audio_url"], "." + spec.audio_setting.format))
                await self.save_edit_generation(project, job, state)
            duration = await self.media.duration(await self.media.path_async(voice["file"]))
            window = segment.end - segment.start
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("生成配音的实测时长无效，原成片已保留")
            if duration > window:
                speed = duration / max(window - 0.05, 0.01)
                if speed > 1.15:
                    if shortened:
                        raise ValueError(f"第 {index + 1} 段配音缩短后仍超时："
                                         f"实测 {duration:.2f} 秒，可用 {window:.2f} 秒；"
                                         "原配音与成片已保留，请调整要求")
                    repair_prompt = (prompt + "\n只修订以下一段，segments 只返回该段。保持 start/end，"
                                     "保留关键事实，缩短旁白并同步更新字幕，不能返回原文。"
                                     f"实测 {duration:.2f} 秒，目标 {window * 0.8:.2f} 秒。"
                                     f"压缩至原文长度的 {window * 0.8 / duration:.2%} 以内。"
                                     f"\n原段：{segment.model_dump_json()}")
                    repaired = await self.text(project, repair_prompt, EditPlan, {"segments": [{
                        **segment.model_dump(), "narration": "故事。",
                        "caption": "故事。\nStory." if request.bilingual else "故事。"}]},
                        model_code=request.text_model)
                    if len(repaired.segments) != 1:
                        raise ValueError("配音压缩返回了多段，原稿已保留")
                    revised = repaired.segments[0]
                    if (revised.start, revised.end) != (segment.start, segment.end) or (
                            not revised.narration.strip() or len(revised.narration) >= len(segment.narration)):
                        raise ValueError("配音压缩未产生有效变化，已停止重复请求")
                    state["plan"]["segments"][index] = revised.model_dump()
                    state.setdefault("shortened", {})[str(index)] = True
                    await self.save_edit_generation(project, job, state)
                    return await self.generate_edit_draft(project, job)
                # Keep every word: timing correction never silently truncates speech.
                path = self.media.new(".wav")
                await self.media.run("-i", await self.media.path_async(voice["file"]), "-vn",
                                     "-af", f"atempo={speed:.8f}", path)
                voice.update(await run_io(self.media.artifact, path), speed_adjustment=speed)
                await self.save_edit_generation(project, job, state)
                duration = await self.media.duration(path)
            tracks.append({"file": voice["file"], "name": f"生成配音 {index + 1}",
                           "volume": 1, "start": segment.start,
                           "end": min(segment.start + duration, segment.end), "offset": 0, "loop": False, "fade": 0})
            if request.target == "both":
                cues[index].end = tracks[-1]["end"]
        state["output"] = {"tracks": tracks, "cues": [c.model_dump() for c in cues],
                           "target": request.target, "bilingual": request.bilingual,
                           "requirements": request.requirements,
                           "plan": plan.model_dump(), "audio_versions": state["voices"]}
        await self.save_edit_generation(project, job, state)
        return state["output"]

    def submit_episode_edit(self, id, number, request, key):
        project = self.project(id)
        if self.unadopted_shot_revision(project, number):
            raise Conflict("请先对照原片并采用镜头候选，再合成成片")
        payload = {"operation": "episode_edit", "episode_number": number,
                   "settings": request.model_dump(mode="json")}
        if not key or len(key) > 150:
            raise ValueError("请提供有效 Idempotency-Key")
        for job in self.jobs(id):
            if job["key"] == key:
                if job["payload"] != payload:
                    raise Conflict("同一幂等键不能提交不同任务")
                return job
        self.editable(project)
        episode = self.episode(project, number)
        if not episode.shots or not all(s.clip.get("file") for s in episode.shots):
            raise ValueError("请先完成本集视频片段")
        seconds = sum(s.duration for s in episode.shots)
        if any(t.end > seconds for t in request.tracks) or any(c.end > seconds for c in request.cues):
            raise ValueError("音轨或字幕超出本集时长")
        for track in request.tracks:
            self.media.local_path(track.file)
            # Accept registered uploads/media only; never arbitrary files from the data directory.
            self.storage.get("media_files", track.file)
        job = {"id": uid(), "revision": 0, "project_id": id, "key": key, "payload": payload,
               "stage": Stage.POSTPROCESS.value, "episode_numbers": [number], "status": "queued",
               "created_at": now(), "updated_at": now(), "cancel_requested": False, "error": "", "events": []}
        self.save(project, extra_writes=[("jobs", job, None)])
        return job

    async def render_episode_edit(self, project, episode, settings, job):
        request = EpisodeEdit.model_validate(settings)
        track_paths = await self.media.prepare_soundtrack(request, sum(s.duration for s in episode.shots))
        draft = episode.model_copy(deep=True)
        brief = project.brief.model_copy(deep=True)
        brief.delivery.subtitles = "none"
        if request.source_audio != "existing":
            for shot in draft.shots:
                shot.audio_source = "silence"
                if request.source_audio == "original":
                    path = await self.media.path_async(shot.clip["file"])
                    if "Audio:" in await self.media.probe(path):
                        shot.audio_source = "native"
        # No text, video, ASR, or speech calls. Rebuild from original footage so old
        # burned captions and previous music can be removed rather than overlaid.
        base = await self.media.edit(draft, brief, fill_ambience=False)
        result = await self.media.edit_soundtrack(base, request, track_paths=track_paths)
        previous = dict(episode.output)
        if previous.get("file") and not any(v.get("file") == previous["file"] for v in episode.output_history):
            episode.output_history.append(previous)
        result.update(export_job_id=job["id"], edited_at=now(), quality_status="ready",
                      postproduction=request.model_dump(mode="json"),
                      delivery_checks={"subtitle_coverage": "custom" if request.cues else "disabled",
                                       "audio_mix": "authored_tracks", "visual_review": "pending"},
                      visual_review={"status": "pending", "scope": "edited_output",
                                     "reason": "成片已按编辑设置导出，画面、声音与自定义字幕仍需观看确认"})
        episode.output = result
        episode.postproduction = request.model_dump(mode="json")
        episode.preflight.pop("export_issue", None)
        await run_io(self.save, project)
        return result
