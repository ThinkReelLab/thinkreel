# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""视频付费提交前的质量门禁；不修改已确认剧情，不影响原任务查询。

Quality gate before paid video submission; preserve confirmed plots and existing task queries.
"""
import hashlib
import json
import math
import base64
import mimetypes

from app.domain.asset_visuals import shot_asset_image
from app.domain.narration import AUDIO_TOLERANCE_SECONDS, estimate_narration, narration_cue, voice_window, needs_voice
from app.domain.errors import Pending
from app.model.providers.factory import create_provider as Provider
from app.model.providers.video_error import video_rejection_kind
from app.model.provenance import trusted_portrait_output, original_url_available
from app.server.service.async_io import run_io
from app.server.service.continuous_motion import TAKE_ADJUSTMENTS, motion_target
from app.utils.time import now
from app.server.service.speech_beat_service import ensure_speech_beats, canonical_video_prompt
from app.server.service.storyboard_capability_service import ReferenceCapabilityError
from app.server.service.reference_service import StoryboardReferencePending
from app.server.service.video_recovery_service import REFERENCE_REPLACEMENT_REQUIRED


class ProductionPreflightOperations:
    def preflight_fingerprint(self, project, episode, shot):
        spec = self.settings.models[shot.request["_model_id"]]
        speech = self.narration_spec(project.brief, shot)[1] if project.brief.voiceover else None
        fields = {"id", "order", "duration", "visual", "camera", "start_state", "end_state", "continuity", "beat", "narration",
                  "sound", "audio_source", "voice_config", "narration_start", "speech_plan", "speech_beats", "asset_ids", "asset_variants", "video_prompt"}
        # Approval authorizes submission but does not change the checked content.
        # Stage validation enforces approval separately; confirming a prepared
        # storyboard must not invalidate its technical check and buy another review.
        # Keep episode-wide story context, but only a cut's own delivery inputs
        # and the adjacent visual boundaries can affect its local technical check.
        neighbors = [{"order": s.order, "visual": s.visual, "start_state": s.start_state,
                      "end_state": s.end_state, "continuity": s.continuity, "asset_ids": s.asset_ids}
                     for s in episode.shots if abs(s.order - shot.order) == 1]
        assets = set(shot.asset_ids) | {l.speaker for l in shot.speech_plan or ()}
        assets.update(member for a in project.assets if a.id in assets for member in a.cast)
        content = {"version": 4, "brief": project.brief.model_dump(), "mode": self.settings.mode,
                   "script": episode.script.model_dump(),
                   "story_beats": [(s.order, s.beat) for s in episode.shots], "neighbors": neighbors,
                   "content": shot.model_dump(include=fields | {"subtitle_cues"}),
                   "assets": [a.model_dump(exclude={"episode_numbers"}) for a in project.assets if a.id in assets],
                   "model": spec.model_dump(), "speech": speech.model_dump() if speech else None,
                   "shot": shot.id, "voice": shot.voice, "reference_overrides": shot.reference_overrides}
        def canonical(value):
            # Defaults and parsed JSON can represent the same time as 0 or 0.0.
            # A storage roundtrip must not invalidate a completed review.
            if isinstance(value, dict):
                return {key: canonical(item) for key, item in value.items()}
            if isinstance(value, list):
                return [canonical(item) for item in value]
            return int(value) if isinstance(value, float) and value.is_integer() else value
        return hashlib.sha256(json.dumps(canonical(content), sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    async def build_shot_video(self, project, shot, prompt=None, model_id=None, validate_references=True,
                               continuity_frame=False, submission=False, reference_inputs=None, take_hint=None):
        """所有调用阶段采用同一参考顺序，并补充供应商角色标识。

        Use the same reference order at every call stage and add provider character identifiers.
        """
        model_id = model_id or shot.request["_model_id"]
        spec = self.settings.models[model_id]
        if validate_references or submission or spec.provider == "wan":
            # Preparing a draft is local. Let preflight resolve known rejections
            # after the draft exists; every real submission still checks them.
            urls, ids = await self.video_references(project, shot, model_id=model_id, submission=submission,
                                                   check_rejection=submission)
        else:
            references = [shot_asset_image(self.asset(project, aid), shot.asset_variants.get(aid))
                          for aid in shot.asset_ids]
            urls = [url for ref in references if (url := await run_io(self.media.remote_url, ref))]
            if self.settings.mode == "real" and not urls:
                raise ValueError("图生视频模型需要有效参考图片 URL")
        provider = Provider(spec)
        if continuity_frame and shot.continuity == "continue" and spec.reference_mode == "first_frame":
            episode = next(e for e in project.episodes if any(s.id == shot.id for s in e.shots))
            previous = next((s for s in episode.shots if s.order == shot.order - 1), None)
            if not previous:
                raise ValueError("首镜不能延续上一镜尾帧，请将 continuity 设为 cut")
            if not previous.clip.get("file"):
                raise Pending(f"镜头 {shot.order} 等待上一镜完成，以实际尾帧承接动作")
            frame = previous.clip.get("continuity_frame")
            if not frame:
                frame = await self.media.last_frame(previous.clip["file"], previous.duration)
                previous.clip["continuity_frame"] = frame
                await run_io(self.save, project)
            url = await self.video_reference_input(spec, frame, submission=submission)
            if not url:
                raise ValueError("上一镜尾帧尚无可用参考 URL，请恢复媒体云归档后继续")
            urls = [url]
        prompt = shot.video_prompt if prompt is None else prompt
        prompt = self.compile_speech_prompt(project, shot, spec, prompt)
        if ((validate_references or submission) and spec.reference_mode == "reference_images"
                and shot.id in project.video_remake.get("continuous_shots", ())):
            target = motion_target(project, shot)
            if target and target.id in ids:
                prompt = f"参考图{ids.index(target.id) + 1}只约束终态角色造型，不限定背景、机位或定格。\n" + prompt
        if spec.provider == "wan" and spec.reference_mode == "reference_images":
            mapping = "；".join(f"{provider.reference_label(i)}对应{self.asset(project, aid).name}"
                               for i, aid in enumerate(ids, 1))
            prompt = "参考素材对应关系：" + mapping + "。\n" + prompt
        if submission and take_hint and (instruction := TAKE_ADJUSTMENTS.get(take_hint.get("adjustment"))):
            candidate = f"{instruction}\n{prompt}"
            if len(candidate) <= spec.max_prompt_chars:
                prompt = candidate
            else:
                take_hint.clear()  # Do not record an adjustment the provider did not receive.
        request = provider.build_video(prompt, urls, project.brief, shot.duration)
        if reference_inputs is not None:
            records = self.video_reference_records(project, shot, model_id)
            if continuity_frame and shot.continuity == "continue" and spec.reference_mode == "first_frame":
                records = [(None, frame)]
            reference_inputs.extend({**self.reference_snapshot(aid, record, project, shot),
                                     "content_index": index} for index, (aid, record) in enumerate(records, 1))
        if submission and spec.provider == "minimax-video" and len(json.dumps(request).encode()) > 64 * 1024 * 1024:
            raise ValueError("参考图片过大，无法直接传入，请配置媒体云归档后继续")
        if not submission:
            request["_generation_settings"] = {
                "duration": shot.duration, "resolution": project.brief.resolution,
                "ratio": project.brief.ratio, "native_audio": project.brief.native_audio,
                "ambient_audio": project.brief.delivery.ambient_audio}
        return request

    async def video_reference_input(self, spec, record, *, submission=False):
        """MiniMax 提交时传本地图片；二进制不进入项目快照或文本审稿。

        MiniMax submits local images; binaries stay out of project snapshots and text reviews.
        """
        if spec.provider == "seedance" and record.get("asset_uri"):
            return record["asset_uri"]
        if trusted_portrait_output(record, spec):
            # Keep Ark's original URL and bytes; image editing and re-encoding lose source trust.
            if original_url_available(record["url"]):
                return record["url"]
            if record.get("file"):
                path = await self.media.path_async(record["file"])
                if not path.is_file() or hashlib.sha256(await run_io(path.read_bytes)).hexdigest() != record["sha256"]:
                    raise ValueError("参考图片文件校验失败，请恢复已确认的原图")
                archived = await run_io(self.media.remote_url, record)
                if archived and archived != record["url"] and original_url_available(archived):
                    return archived
            raise ValueError("参考图片访问链接已失效，请恢复原始图片的云归档访问")
        if submission and spec.provider == "minimax-video" and record.get("file"):
            path = await self.media.path_async(record["file"])
            if path.is_file():
                mime = mimetypes.guess_type(path.name)[0]
                if mime not in {"image/png", "image/jpeg", "image/webp", "image/heic", "image/heif"}:
                    raise ValueError("参考图片格式不支持直接传入，请使用 PNG、JPEG 或 WebP")
                if path.stat().st_size > 30 * 1024 * 1024:
                    raise ValueError("参考图片过大，无法直接传入，请配置媒体云归档后继续")
                content = await run_io(path.read_bytes)
                if record.get("sha256") and hashlib.sha256(content).hexdigest() != record["sha256"]:
                    raise ValueError("参考图片文件校验失败，请恢复已确认的原图")
                return f"data:{mime};base64," + base64.b64encode(content).decode("ascii")
        return await run_io(self.media.remote_url, record)

    def video_reference_records(self, project, shot, model_id=None):
        """人物主参考优先；容量不足不让供应商静默截掉人物。

        Prioritize main character references; never let providers silently truncate characters when
        capacity is insufficient.
        """
        spec = self.settings.models[model_id or shot.request["_model_id"]]
        assets = [self.asset(project, aid) for aid in shot.asset_ids]
        characters = [a for a in assets if a.kind == "character"]
        capacity = min(1, spec.max_reference_images) if spec.reference_mode == "first_frame" else spec.max_reference_images
        if len(characters) > capacity:
            raise ValueError(f"模型只能接收 {capacity} 张参考，本镜有 {len(characters)} 个人物；"
                             "请用「优化并继续」调整为单人反打拍法，或选择支持全部人物参考的模型")
        records = []
        # 多参考模型保留每个人的已确认主图，再添加已绑定变体和场景。
        # Multi-reference models retain each character's confirmed main image, then add bound variants and
        # scenes.
        if spec.reference_mode == "reference_images":
            records.extend((a.id, a.reference) for a in characters)
        for asset in characters + [a for a in assets if a.kind != "character"]:
            # 万相按素材编号定义主体；同一人物的变体不能占用另一个角色编号。
            # Wan defines subjects by asset number; variants of one character must not occupy another
            # character's number.
            if spec.provider == "wan" and spec.reference_mode == "reference_images" and asset.kind == "character":
                continue
            index = shot.asset_variants.get(asset.id)
            record = shot_asset_image(asset, index)
            if not any(record == saved for _, saved in records):
                records.append((asset.id, record))
        selected = []
        for aid, record in records[:capacity]:
            snapshot = self.reference_snapshot(aid, record, project)
            selected.append((aid, shot.reference_overrides.get(snapshot["key"], record)))
        return selected

    async def video_references(self, project, shot, model_id=None, *, submission=False, check_rejection=True):
        spec = self.settings.models[model_id or shot.request["_model_id"]]
        if check_rejection or submission:
            self.require_reference_replacement(project, shot, model_id or shot.request["_model_id"])
        urls, ids = [], []
        for aid, record in self.video_reference_records(project, shot, model_id):
            if self.settings.mode == "mock":
                url = "https://offline.invalid/reference/" + aid
            else:
                url = await self.video_reference_input(spec, record, submission=submission)
            if not url:
                raise ValueError(f"素材 {self.asset(project, aid).name} 缺少有效参考图，请恢复素材后再生成")
            urls.append(url)
            ids.append(aid)
        if not urls:
            raise ValueError("图生视频需要有效参考图片")
        return urls, ids

    async def prepare_voice_timing(self, project, shot):
        if shot.voice.get("input_fingerprint") and (
                shot.voice["input_fingerprint"] != self.voice_fingerprint(project, shot)):
            raise ValueError("配音台词或音色配置已改变，请重新审阅并生成对应配音")
        await self.voice(project, shot)
        seconds = shot.voice["seconds"]
        window = voice_window(shot)
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("配音时长无效，请检查原音频")
        if seconds > window + AUDIO_TOLERANCE_SECONDS:
            speed = seconds / max(window - 0.05, 0.01)
            if speed > 1.15 or shot.voice.get("original_audio"):
                raise ValueError(f"配音实测 {seconds:.2f} 秒，超过镜头可用的 {window:.2f} 秒；"
                                 "无法在 15% 调速内完整容纳，请缩短本镜旁白或重新审阅镜头安排")
            original = dict(shot.voice)
            path = await self.media.path_async(original["file"])
            output = self.media.new(".wav")
            await self.media.run("-i", path, "-vn", "-af", f"atempo={speed:.8f}", output)
            artifact = await run_io(self.media.artifact, output)
            shot.voice.update(artifact, original_audio=original, speed_adjustment=round(speed, 6))
            await run_io(self.save, project)
            if await self.measure_voice(project, shot):
                raise ValueError("调速后的配音仍超时，请审阅本镜旁白；原音频已保留")
        cue = narration_cue(shot.narration, window, shot.voice["seconds"])
        path = await self.media.path_async(shot.voice["file"])
        start, end = await self.media.speech_span(path, shot.voice["seconds"], mock=shot.voice.get("mock", False))
        cue.update(start=shot.narration_start + start, end=min(shot.narration_start + end, shot.duration))
        shot.narration_timing["cue"] = cue
        ensure_speech_beats(shot)
        await run_io(self.save, project)

    @staticmethod
    def has_video_reference_rejections(project):
        return bool(project.video_reference_rejections) or any(
            isinstance(error := previous.remote.get("error"), dict)
            and (error.get("kind") == "input_image_rejected"
                 or video_rejection_kind(error) == "input_image_rejected")
            for episode in project.episodes for previous in episode.shots)

    async def check_preflight_references(self, project, episode, targets, job):
        """Resolve known rejections before requesting reviews, audio or video."""
        if not self.has_video_reference_rejections(project):
            return []
        blocked = []
        for shot in targets:
            if shot.clip:
                continue
            try:
                model_id, _ = self.choose_shot_video_model(project, shot)
            except ReferenceCapabilityError:
                # Let the capability repair stage rebind the confirmed characters first.
                continue
            rejected = self.rejected_video_references(project, shot, model_id)
            reused = await self.reuse_accepted_video_references(project, shot, model_id, rejected)
            if reused:
                rejected = self.rejected_video_references(project, shot, model_id)
                shot.preflight = {}
                await run_io(self.save, project)
                await run_io(self.checkpoint, job, f"第 {episode.script.number} 集镜头 {shot.order}："
                             "已复用同一原图通过视频生成的替代参考图，无需重新生图")
            if rejected:
                shot.preflight = {"status": "blocked", "reference_block": True,
                                  "issues": [REFERENCE_REPLACEMENT_REQUIRED], "rejected_references": rejected}
                await run_io(self.save, project)
                blocked.append(shot.id)
            elif shot.preflight.get("reference_block"):
                shot.preflight = {}
                await run_io(self.save, project)
        return blocked

    async def production_preflight(self, project, job, selections, strict=True):
        """Check all selected episodes before submission; existing video queries bypass preflight."""
        remake = project.video_remake
        authored = remake.get("selection", {}).get("shot_plan")
        authored_id = remake.get("selection", {}).get("shot_id") if authored else None
        if any(any(getattr(shot, field) != value for field, value in authored.items())
               for _, targets in selections for shot in targets if shot.id == authored_id):
            raise ValueError("指定镜头的候选分镜已改变，请先恢复确认的画面和运镜")
        eligible, errors = [], []
        for episode, targets in selections:
            blocked = set(await self.check_preflight_references(project, episode, targets, job))
            if blocked and strict:
                raise ValueError(REFERENCE_REPLACEMENT_REQUIRED)
            errors.extend(f"第 {episode.script.number} 集镜头 {shot.order}：{REFERENCE_REPLACEMENT_REQUIRED}"
                          for shot in targets if shot.id in blocked)
            eligible.append((episode, [shot for shot in targets if shot.id not in blocked]))
        selections = eligible
        # Check every selected episode before the first paid review or audio call.
        recoverable = []
        for episode, targets in selections:
            self.require_narration_text_results(project, episode, targets)
            await self.recover_reference_quality_patch(project, episode, targets, job)
            try:
                await self.recover_quality_gate(project, episode, targets, job)
            except StoryboardReferencePending as error:
                blocked = [shot for shot in targets if self.storyboard_reference_repairs(project, shot)]
                if strict or not blocked:
                    raise
                errors.extend(f"第 {episode.script.number} 集镜头 {shot.order}：{error}" for shot in blocked)
                blocked_ids = {shot.id for shot in blocked}
                targets = [shot for shot in targets if shot.id not in blocked_ids]
            if not strict and job.get("stage") == "video":
                # Resolve existing recoveries above, then park only unchanged stalled
                # shots. Siblings still need to run their own first preflight.
                stalled = self.quality_stalled_shot_ids(project, episode)
                for shot in targets:
                    if shot.id in stalled and shot.preflight.get("status") == "blocked":
                        shot.preflight["stall_fingerprint"] = self.quality_stall_fingerprint(project, episode, shot)
                errors.extend(f"第 {episode.script.number} 集镜头 {shot.order}："
                              + self.quality_pause_message(episode.storyboard_draft.get("quality_optimization", {}))
                              for shot in targets if shot.id in stalled)
                targets = [shot for shot in targets if shot.id not in stalled]
            self.require_quality_text_results(project, episode, targets,
                                              allow_stalled_shots=bool(job.get("_automatic")))
            recoverable.append((episode, targets))
        selections = recoverable
        if job.get("_automatic"):
            selections = [(episode, [shot for shot in targets if shot.id not in stalled])
                          for episode, targets in selections
                          for stalled in [self.quality_stalled_shot_ids(project, episode)]]
        for episode, targets in selections:
            if not targets:
                continue
            await self.prepare_reference_capabilities(project, episode, targets, job)
            # Validate the confirmed audio contract before purchasing narration. Compression may
            # repair timing, but cannot turn an invalid on-screen voiceover into valid dialogue.
            for shot in targets:
                _, spec = self.choose_shot_video_model(project, shot)
                self.validate_speech_plan(project, shot, spec)
            await self.prepare_narrations(project, episode, targets, job)
            reusable = {s.id for s in targets if s.preflight.get("status") == "passed" and
                        (not job.get("_quality_structural_repair") or
                         s.preflight.get("structural_review_version") == self.QUALITY_STRUCTURAL_REVIEW_VERSION)
                        and s.preflight.get("fingerprint") == self.preflight_fingerprint(project, episode, s)}
            previous_fingerprints = {s.id: s.preflight.get("fingerprint") for s in targets}
            episode.preflight = {"status": "checking", "shot_ids": [s.id for s in targets], "at": now()}
            await run_io(self.save, project)
            for shot in targets:
                await run_io(self.checkpoint, job,
                             f"第 {episode.script.number} 集镜头 {shot.order}：生成前检查配音、字幕与人物参考")
                shot.preflight = {"status": "checking", "issues": [], "warnings": []}
                try:
                    previous_model = shot.request["_model_id"]
                    _, spec = await self.prepare_shot_video_model(project, shot, job)
                    # Request preparation invalidates old preflight state even when
                    # only duration, resolution or provider fields changed.
                    shot.preflight = {"status": "checking", "issues": [], "warnings": []}
                    if shot.request["_model_id"] != previous_model:
                        shot.preflight = {"status": "checking", "issues": [], "warnings": [
                            "人物参考已自动适配同供应商多人模型，单价不增加，人物与素材绑定保留。"]}
                    self.compile_speech_prompt(project, shot, spec, shot.video_prompt)
                    if project.brief.delivery.ambient_audio and not spec.native_audio and shot.sound.strip():
                        shot.preflight["warnings"].append(
                            "当前视频模型不支持按分镜生成环境声。自动合成只为长静音补通用底声；"
                            "特定动作音效仍需在后期添加。")
                    shot.preflight["audio_generation"] = {
                        "environment_requested": project.brief.delivery.ambient_audio,
                        "supported": spec.native_audio,
                        "enabled": bool(shot.request.get("generate_audio"))}
                    if project.brief.native_audio and shot.speech_plan is None and not shot.narration.strip():
                        # 已确认无台词的历史草稿，在新提交前登记静默计划；已完成片段不迁移。
                        # Register silent plans for confirmed dialogue-free legacy drafts before new submissions; do not
                        # migrate completed clips.
                        shot.speech_plan = []
                    _, ids = await self.video_references(project, shot)
                    shot.preflight["reference_asset_ids"] = ids
                    if needs_voice(shot, project.brief):
                        await self.prepare_voice_timing(project, shot)
                        shot.preflight["audio_seconds"] = shot.voice["seconds"]
                        shot.preflight["cue"] = shot.narration_timing["cue"]
                    elif shot.narration.strip():
                        if not project.brief.native_audio:
                            raise ValueError("本镜有台词但未启用配音或原生声音，请确认声音方案")
                        if estimate_narration(shot.narration, shot.duration)["estimate_status"] == "over":
                            raise ValueError("原生对白估算超出镜头时长，请缩短台词或重新审阅镜头安排")
                        shot.preflight["warnings"].append("原生声音仅估算对白时长；实际语音、口型与字幕须生成后复核")
                    if job.get("_quality_structural_repair"):
                        canonical = canonical_video_prompt(project, shot)
                        if shot.video_prompt.split("\n人物固定设定：")[0] != canonical:
                            reusable.discard(shot.id)
                        shot.video_prompt = canonical
                        self.compile_speech_prompt(project, shot, spec, canonical)
                    if any(self.asset(project, aid).kind == "character" for aid in shot.asset_ids):
                        shot.preflight["warnings"].append("已检查人物参考覆盖与固定设定；实际面容、服装及口型须生成后复核")
                        spec = self.settings.models[shot.request["_model_id"]]
                        if spec.reference_mode == "first_frame" and shot.asset_variants:
                            shot.preflight["warnings"].append("单首帧模式使用绑定变体；变体与人物主图的视觉一致性需要审阅")
                    if shot.continuity == "continue":
                        previous = next((s for s in episode.shots if s.order == shot.order - 1), None)
                        if not previous or not shot.start_state or shot.start_state != previous.end_state \
                                or set(shot.asset_ids) != set(previous.asset_ids):
                            raise ValueError("连续动作起始状态或素材与上一镜不一致，请修订分镜后再生成")
                        if self.settings.models[shot.request["_model_id"]].reference_mode != "first_frame":
                            shot.preflight["warnings"].append("当前模型使用多参考模式，动作承接依赖提示词；首帧模型可使用上一镜实际尾帧")
                    missing = [self.asset(project, aid).name for aid in shot.asset_ids if aid not in ids]
                    if missing:
                        shot.preflight["warnings"].append("模型参考容量有限，未传入：" + "、".join(missing))
                except ValueError as error:
                    shot.preflight["issues"].append(str(error))
                if shot.voice.get("seconds") is not None:
                    shot.preflight["audio_seconds"] = shot.voice["seconds"]
                if project.brief.voiceover and shot.narration.strip() and shot.voice.get("file") \
                        and not shot.voice.get("input_fingerprint"):
                    shot.preflight["warnings"].append("历史配音缺少台词与音色记录；已实测时长，请试听确认内容")
                await run_io(self.save, project)
            # 硬约束不合格时不浪费额外文本审稿费用。
            # Do not spend extra text-review fees when hard constraints already fail.
            ready = [s for s in targets if not s.preflight["issues"]]
            if ready:
                # An exact authored candidate keeps its chosen editing rhythm.
                # Model limits, references, audio and continuity still run above.
                reviewable = [s for s in ready if s.id != authored_id and
                              (s.id not in reusable or previous_fingerprints[s.id] !=
                               self.preflight_fingerprint(project, episode, s))]
                issues = [] if not reviewable else await self.video_preflight(
                    project, episode, job, reviewable)
                if issues:
                    for shot in ready:
                        applicable = [issue for issue in issues if shot.id in self.quality_issue_shot_ids(
                            episode, issue, {s.id for s in ready})]
                        shot.preflight["technical_issues"] = applicable
                        shot.preflight["issues"].extend(
                            f"{i['location']}：{i['evidence']}；优化建议：{i.get('fix', '修改对应镜头后重新检查')}" for i in applicable)
                for shot in ready:
                    if not shot.preflight["issues"]:
                        try:
                            # 在字符限制内加统一人物锚点；不能容纳时明确阻断。
                            # Add shared character anchors within character limits; block explicitly when they cannot fit.
                            anchors = "；".join(f"{self.asset(project, aid).name}：{self.asset(project, aid).invariants}"
                                               for aid in shot.asset_ids if self.asset(project, aid).kind == "character")
                            marker = "\n人物固定设定："
                            base = shot.video_prompt.split(marker)[0]
                            prompt = base + marker + anchors if anchors else base
                            request = await self.build_shot_video(project, shot, prompt)
                            shot.video_prompt = prompt
                            shot.request = {**request, "_model_id": shot.request["_model_id"]}
                        except ValueError as error:
                            shot.preflight["issues"].append(str(error))
            for shot in targets:
                shot.preflight["status"] = "blocked" if shot.preflight["issues"] else "passed"
                if shot.preflight["issues"]:
                    shot.preflight["remedies"] = [
                        {"action": "optimize", "label": "优化并继续",
                         "description": "自动修复未提交分镜的衔接与动作时长，处理超时旁白并复查后继续"},
                        {"action": "edit", "label": "修改镜头",
                         "description": "调整旁白，或提交具体分镜/素材修改意见；不重新生成已完成片段"}]
                shot.preflight["at"] = now()
                errors.extend(f"第 {episode.script.number} 集镜头 {shot.order}：{i}" for i in shot.preflight["issues"])
            episode.preflight.update(status="blocked" if any(s.preflight["issues"] for s in targets) else "passed")
            await run_io(self.save, project)
        # 最后记录稳定指纹；前一个镜头不能因本批后续优化而提前失效。
        # Record stable fingerprints last; later optimization in the batch must not prematurely invalidate
        # earlier shots.
        for episode, targets in selections:
            for shot in targets:
                shot.preflight["checked_fingerprint"] = self.preflight_fingerprint(project, episode, shot)
                shot.preflight["structural_review"] = bool(job.get("_quality_structural_repair"))
                if shot.preflight["structural_review"]:
                    shot.preflight["structural_review_version"] = self.QUALITY_STRUCTURAL_REVIEW_VERSION
                if shot.preflight["status"] == "passed" and (not strict or not errors):
                    shot.preflight["fingerprint"] = shot.preflight["checked_fingerprint"]
            optimization = episode.storyboard_draft.get("quality_optimization", {})
            if (optimization.get("status") == "reference_recheck"
                    and job.get("_quality_structural_repair") and targets):
                optimization.update(status="repairing" if any(s.preflight["issues"] for s in targets) else "passed")
            if (optimization.get("status") in {"paused", "needs_edit"}
                    and optimization.get("fingerprint") == self.quality_optimization_fingerprint(project, episode)):
                message = self.quality_pause_message(optimization)
                for shot in targets:
                    if shot.preflight["status"] == "blocked":
                        shot.preflight["optimization"] = {
                            "status": optimization["status"], "message": message}
                        shot.preflight["remedies"] = [
                            {"action": "edit" if optimization["status"] == "needs_edit" else "optimize",
                             "label": "修改镜头" if optimization["status"] == "needs_edit" else "继续自动优化",
                             "description": message}]
            await run_io(self.save, project)
        if errors:
            if strict:
                raise ValueError("生成前检查未通过，可优化后继续：" + "；".join(errors[:8]))
            await run_io(self.checkpoint, job,
                         ("生成前检查发现问题，继续处理未提交镜头：" if job.get("_quality_structural_repair")
                          else "部分镜头待优化，检查通过的镜头继续制作：") + "；".join(errors[:8]))
            return
        await run_io(self.checkpoint, job, "生成前检查通过，"
                     + ("分镜已具备制作条件，尚未提交视频" if job.get("_quality_structural_repair")
                        else "开始生成视频；实际画面与口型仍须生成后复核"))

    def require_video_preflight(self, project, shot):
        episode = next(e for e in project.episodes if any(s.id == shot.id for s in e.shots))
        if shot.preflight.get("status") != "passed" or (
                shot.preflight.get("fingerprint") != self.preflight_fingerprint(project, episode, shot)):
            raise ValueError("生成前检查缺失或内容已改变，请重新执行视频制作检查")
