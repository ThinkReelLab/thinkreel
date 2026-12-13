# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Create immutable-source video versions and resume only their selected shots."""
import hashlib

from app.domain import Stage, uid
from app.domain.asset_visuals import variant_master_source
from app.domain.commands import Submit
from app.domain.errors import Pending
from app.media.montage import montage_frames
from app.storage.errors import Conflict
from app.server.service.async_io import run_io
from app.server.service.continuous_motion import (
    MotionDurationMismatch, inspect_motion, motion_target, motion_target_instruction, wants_continuous_motion,
)
from app.server.service.montage_service import (
    MontageOperations, explicit_montage_count, montage_stage_counts, remake_montage, validate_montage,
)
from app.server.service.shot_director_service import direct_shot, planned_montage
from app.server.service.speech_beat_service import canonical_video_prompt, shot_remake_direction
from app.utils.time import now


class VideoRemakeOperations(MontageOperations):
    @staticmethod
    def unadopted_shot_revision(project, number):
        remake = project.video_remake
        return bool((remake.get("comparison_clip") or remake.get("comparison_clips")) and not remake.get("adopted_at")
                    and number in remake.get("episode_numbers", ()))

    def adopt_shot_revision(self, id, shot_id, key):
        project = self.project(id)
        remake = project.video_remake
        selected_ids = remake.get("shot_ids", [])
        batch = bool(remake.get("comparison_clips"))
        expected = remake.get("job_id") if batch else selected_ids[0] if len(selected_ids) == 1 else None
        if not expected or shot_id != expected or not (batch or remake.get("comparison_clip")):
            raise ValueError("当前作品没有可采用的镜头候选")
        if remake.get("adopted_at"):
            return project, (self.storage.get("jobs", remake["adoption_job_id"])
                             if remake.get("adoption_job_id") else None)
        self.editable(project)
        number = remake["episode_numbers"][0]
        episode = self.episode(project, number)
        ready = {s.id for s in episode.shots if s.clip.get("file")}
        if not selected_ids or not set(selected_ids) <= ready:
            raise ValueError("请等候选片段生成完成后再采用")
        for shot in episode.shots:
            if shot.id not in remake.get("continuous_shots", ()):
                continue
            motion = shot.clip.get("motion_review", {})
            if motion.get("status") not in {"sampled", "pending", "offline"}:
                raise ValueError(f"镜头 {shot.order} 的连续动作复核未通过：{motion.get('reason', '正在复核')}")
            if motion.get("terminal_id") and (
                    (target := motion_target(project, shot)) is None or target.id != motion["terminal_id"]
                    or variant_master_source(target.reference) != motion.get("terminal_reference")):
                raise ValueError(f"镜头 {shot.order} 的终态参考图已改变，旧视频需重新复核")
        remake["adopted_at"] = now()
        job = None
        if all(s.clip.get("file") for s in episode.shots):
            self.validate_stage(project, Stage.EDIT, [number])
            job = self.new_job(project, Submit(stage=Stage.EDIT, episode_numbers=[number], reexport=True),
                               key, [number])
            remake["adoption_job_id"] = job["id"]
        self.save(project, [("jobs", job, None)] if job else ())
        return project, job

    def remake_video(self, id, numbers, shot_id, model_id, resolution, key, session=None,
                     *, ambient_audio=None, visual_direction="", shot_ids=(), shot_notes=None,
                     shot_plan=None, montage=(), auto_direction=False, deferred_job=None):
        if not key or len(key) > 150:
            raise ValueError("请提供有效的幂等键")
        signature = {"source_project_id": id, "episode_numbers": numbers, "shot_id": shot_id,
                     "model_id": model_id, "resolution": resolution}
        if ambient_audio is not None:
            signature["ambient_audio"] = ambient_audio
        visual_direction = visual_direction.strip()
        if len(visual_direction) > 4000:
            raise ValueError("视频画面修改要求不能超过 4000 字")
        requested = set(shot_ids)
        if auto_direction:
            if not shot_id or len(numbers) != 1 or shot_ids or montage or shot_plan is not None or ambient_audio is not None:
                raise ValueError("自动重做只接受一个已保存的镜头和可选的画面要求")
            signature["auto_direction"] = True
        directed = bool(visual_direction or auto_direction)
        if shot_ids and (shot_id or len(numbers) != 1 or len(requested) != len(shot_ids)
                         or not 2 <= len(requested) <= 100 or not visual_direction):
            raise ValueError("批量修改须选择同一集至少两个不同的镜头并填写共用拍法")
        if visual_direction and not (shot_id or requested):
            raise ValueError("请先选择要修改拍法的镜头")
        if montage:
            if not shot_id or not visual_direction or shot_plan is not None or ambient_audio is not None:
                raise ValueError("分段蒙太奇只处理一个已保存的镜头，并沿用原片声音")
            signature["montage"] = validate_montage(montage)
            required = explicit_montage_count(visual_direction)
            if required is not None and len(montage) != required:
                raise ValueError(f"形态时间表须完整填写 {required} 个中间阶段")
        if shot_plan is not None:
            if (not shot_id or not visual_direction or set(shot_plan) != {"beat", "visual", "camera"}
                    or any(not isinstance(value, str) or not value.strip() or len(value) > 4000
                           for value in shot_plan.values())):
                raise ValueError("候选分镜须指定一个已生成镜头，并提供完整的节拍、画面和运镜")
            signature["shot_plan"] = dict(shot_plan)
        shot_notes = {k: note.strip() for k, note in (shot_notes or {}).items()}
        if shot_notes.keys() - requested or any(len(note) > 1000 for note in shot_notes.values()):
            raise ValueError("单镜补充只能用于选中的镜头，且每镜不得超过 1000 字")
        shot_notes = {k: note for k, note in shot_notes.items() if note}
        continuous = wants_continuous_motion(visual_direction) or any(
            wants_continuous_motion(note) for note in shot_notes.values())
        if montage and continuous:
            raise ValueError("当前要求连续变化，不能使用静图分段蒙太奇；请改用动态视频重做")
        if requested:
            signature.update(shot_ids=sorted(requested), shot_notes=shot_notes)
        if visual_direction:
            signature["visual_direction"] = visual_direction
        # Versions use a deterministic identity so a lost response cannot create another paid job.
        version_id = hashlib.sha256(f"video-remake:{id}:{key}".encode()).hexdigest()[:32]
        try:
            existing = self.project(version_id)
        except KeyError:
            existing = None
        if existing:
            if existing.video_remake.get("selection") != signature:
                raise Conflict("同一幂等键不能提交不同重做任务")
            return existing, self.storage.get("jobs", existing.video_remake["job_id"])
        source = self.project(id)
        queueable = auto_direction or bool(requested)
        jobs = self.jobs(id) if queueable else []
        deferred_operation = "remake_deferred"
        if queueable and not deferred_job:
            existing_queue = next((j for j in jobs if j["key"] == key), None)
            if existing_queue:
                if (existing_queue["payload"].get("video_operation") != deferred_operation
                        or existing_queue["payload"].get("selection") != signature):
                    raise Conflict("同一幂等键不能提交不同重做任务")
                return source, existing_queue
            duplicate = next((j for j in jobs if j["status"] in {"queued", "running"}
                              and not j["cancel_requested"]
                              and j["payload"].get("video_operation") == deferred_operation
                              and j["payload"].get("selection") == signature
                              and j["payload"].get("session_id") == (session["id"] if session else None)), None)
            if duplicate:
                return source, duplicate
        if not queueable:
            self.editable(source)
        previous = source.video_remake
        refining = (directed and not requested and previous.get("comparison_clip")
                    and previous.get("shot_ids") == [shot_id] and previous.get("episode_numbers") == numbers)
        if not (refining or continuous) and any(self.unadopted_shot_revision(source, e.script.number) for e in source.episodes):
            raise ValueError("当前版本还有待采用的镜头候选。请先采用，或返回原作品发起新的修改。")
        if source.mode != self.settings.mode:
            raise ValueError("项目运行模式不同，不能混用测试与真实素材")
        if not numbers or len(set(numbers)) != len(numbers) or (shot_id and len(numbers) != 1):
            raise ValueError("请指定不重复的分集；重做单片段须指定一集")
        spec = self.settings.models.get(model_id)
        if not spec or spec.kind != "video":
            raise ValueError("请选择有效的视频模型")
        if ambient_audio is True and not spec.native_audio:
            raise ValueError("所选视频模型不支持生成环境声音，请选择支持声音的视频模型或添加后期音轨")
        if resolution not in spec.resolutions:
            raise ValueError(f"所选模型不支持 {resolution}，可选：{'、'.join(spec.resolutions)}")
        if queueable:
            blockers = [j for j in jobs if j["status"] in {"queued", "running"}
                        and j["payload"].get("video_operation") != deferred_operation]
            if blockers and deferred_job:
                raise Pending("等待已有制作任务保存结果")
            if blockers:
                episode = self.episode(source, numbers[0])
                if requested:
                    by_id = {s.id: s for s in episode.shots}
                    if not requested <= by_id.keys():
                        raise ValueError("所选镜头不属于同一集，请重新选择")
                    originals_ready = all(by_id[target].clip.get("file") for target in requested)
                else:
                    shot = next((s for s in episode.shots if s.id == shot_id), None)
                    originals_ready = shot and (shot.clip.get("file") or any(
                        numbers[0] in (job["episode_numbers"] or numbers)
                        and shot_id in (job["payload"].get("shot_ids") or [shot_id])
                        and job["stage"] in {Stage.VIDEO.value, Stage.AUTO.value} for job in blockers))
                if not episode.storyboard_approved or not originals_ready:
                    raise ValueError("重做适用于已保存的视频片段；未完成镜头请使用生成或重试")
                job = self.new_job(source, Submit(stage=Stage.VIDEO, episode_numbers=numbers), key, numbers)
                job["payload"] = {"video_operation": deferred_operation, "shot_ids": sorted(requested) if requested else [shot_id],
                                  "selection": signature, "session_id": session["id"] if session else None}
                job["events"] = [{"at": now(), "stage": Stage.VIDEO.value, "message": (
                    "已排队，当前制作任务结束后自动生成这批镜头的候选。" if requested
                    else "已排队，当前制作任务结束后自动重做本镜。")}]
                self.storage.commit([("jobs", job, None)])
                return source, job
        isolated_visual_revision = bool(directed and (shot_id or requested))
        # Do not clone remote work or unresolved text requests into a second billing context.
        # A directed candidate replaces only archived clips and starts with completed text results.
        # Leave the source's incomplete reviews and other shots' repairs where they belong.
        if not isolated_visual_revision and any(cache.get("status") in {"submitting", "invalid", "received"}
                                                for cache in source.text_cache.values()):
            raise Conflict("原项目还有待核实的文本结果，请先完成恢复")
        for episode in source.episodes:
            if not isolated_visual_revision:
                unfinished = [s for s in episode.shots if not s.clip]
                self.require_quality_text_results(source, episode, unfinished)
                self.require_narration_text_results(source, episode, unfinished)
            if any(s.remote and not s.clip and (
                    s.remote.get("status") != "failed" or s.remote.get("task_id"))
                   for s in episode.shots):
                raise Conflict("原项目还有未核实的视频请求，请先查看进度或完成恢复")
        targets = []
        comparison_clip = None
        comparison_clips = {}
        for number in numbers:
            episode = self.episode(source, number)
            self.validate_stage(source, Stage.VIDEO, [number])
            selected = [s for s in episode.shots if (s.id in requested if requested
                        else not shot_id or s.id == shot_id)]
            if requested and {s.id for s in selected} != requested:
                raise ValueError("所选镜头不属于同一集，请重新选择")
            if not selected or any(not s.clip.get("file") for s in selected):
                raise ValueError("重做适用于已保存的视频片段；未完成镜头请使用生成或重试")
            if montage:
                rapid = bool(self.verified_montage_plan(source, selected[0], [], selected[0].clip["file"]))
                montage_frames(selected[0].duration, len(montage), rapid=rapid)
                (image_model, _), _ = self.montage_model(source, selected[0])
            if directed and shot_id:
                comparison_clip = {"file": selected[0].clip["file"]}
            if requested:
                comparison_clips = {s.id: {"file": s.clip["file"]} for s in selected}
            targets.extend(s.id for s in selected)
        project = source.model_copy(deep=True)
        project.id, project.revision = version_id, 0
        project.brief.title = source.brief.title[:108] + "（视频新版本）"
        project.brief.model_overrides["video"] = model_id
        project.brief.resolution = resolution
        if ambient_audio is not None:
            project.brief.delivery.ambient_audio = ambient_audio
        self.settings.validate_brief(project.brief)
        project.reserved_cny, project.ledger = 0, []
        # Reuse completed local text results; unresolved requests were rejected above.
        project.text_cache = {k: {field: value for field, value in cache.items() if field != "billing"}
                              for k, cache in source.text_cache.items() if cache.get("status") == "ready"}
        project.script_draft, project.script_revisions = {}, []
        project.video_remake = {"selection": signature, "source_project_id": id,
                               "shot_ids": targets, "episode_numbers": numbers}
        continuous_ids = [target for target in targets if wants_continuous_motion(
            visual_direction + "\n" + shot_notes.get(target, ""))]
        if continuous_ids:
            project.video_remake["continuous_shots"] = continuous_ids
        if montage:
            project.video_remake["montage_image_model"] = image_model
        if (montage or auto_direction) and previous.get("shot_ids") == [shot_id]:
            if remake_montage(previous):
                project.video_remake["montage_source"] = previous.get("montage_source") or previous["comparison_clip"]["file"]
            if auto_direction:
                project.video_remake["previous_direction"] = previous.get("selection", {}).get("visual_direction", "")
                if earlier := previous.get("auto_plan"):
                    project.video_remake["previous_treatment"] = {k: earlier[k] for k in ("method", "reason") if k in earlier}
        if comparison_clip:
            project.video_remake["comparison_clip"] = comparison_clip
            if refining and not previous.get("adopted_at"):
                project.video_remake["compares_previous_candidate"] = True
        if comparison_clips:
            project.video_remake["comparison_clips"] = comparison_clips
        timestamp, job_id = now(), uid()
        for episode in project.episodes:
            episode.storyboard_draft = {}
            if episode.script.number in numbers:
                if episode.output.get("file") and not any(
                        output.get("file") == episode.output["file"] for output in episode.output_history):
                    episode.output_history.append(dict(episode.output))
                episode.output, episode.preflight = {}, {}
            for shot in episode.shots:
                if shot.voice.get("status") == "submitting" or shot.voice.get("remote_audio_url") \
                        and not shot.voice.get("file"):
                    raise Conflict("原项目还有待核实或待归档的配音，请先完成恢复")
                for record in (shot.voice, shot.remote, shot.clip):
                    record.pop("billing", None)
                if episode.script.number in numbers and shot.id in targets:
                    if montage:
                        episode.storyboard_revisions.append({
                            "job_id": job_id, "kind": "storyboard", "feedback": visual_direction, "created_at": timestamp,
                            "previous": [shot.model_dump(include={"id", "order", "visual", "camera", "narration", "sound"})],
                        })
                        shot.beat = f"{len(montage)} 个中间形态的分段蒙太奇"
                        shot.visual = "\n".join(f"{i}. {s['form']} | {s['background']}"
                                                for i, s in enumerate(signature["montage"], 1))
                        shot.camera = "保留原片起幅与收幅；中间阶段逐段硬切，推拉交替。"
                        shot.remote, shot.clip, shot.preflight, shot.dialogue_check = {}, {}, {}, {}
                        shot.video_prompt, shot.request = "", {"_model_id": model_id}
                        continue
                    if shot_plan is not None:
                        episode.storyboard_revisions.append({
                            "job_id": job_id, "kind": "storyboard", "feedback": visual_direction, "created_at": timestamp,
                            "previous": [shot.model_dump(include={"id", "order", "visual", "camera", "narration", "sound"})],
                        })
                        shot.beat, shot.visual, shot.camera = (shot_plan[key] for key in ("beat", "visual", "camera"))
                    shot.remote, shot.clip, shot.preflight, shot.dialogue_check = {}, {}, {}, {}
                    shot.video_prompt = canonical_video_prompt(project, shot)
                    shot.request = {"_model_id": model_id}
                    if auto_direction:
                        continue
                    # Reject incompatible duration/reference/audio contracts before queuing work.
                    self.choose_shot_video_model(project, shot, model_id)
                    self.validate_speech_plan(project, shot, spec)
                    if visual_direction and shot.id not in continuous_ids:
                        self.compile_speech_prompt(project, shot, spec, shot.video_prompt)
        payload = {"video_operation": "remake", "shot_ids": targets}
        job = {"id": job_id, "revision": 0, "project_id": version_id, "key": key,
               "stage": Stage.VIDEO.value, "episode_numbers": numbers, "payload": payload,
               "status": "queued", "created_at": timestamp, "updated_at": timestamp,
               "cancel_requested": False, "error": "", "events": [{
                   "at": timestamp, "stage": "video", "message": ("已排队：系统将选择拍法与运镜"
                    if auto_direction else f"按 {image_model} 准备蒙太奇阶段，原作品保留"
                    if montage else f"按 {model_id} 重做视频，原作品保留")}]}
        project.video_remake.update(job_id=job_id, created_at=timestamp)
        body = project.model_dump()
        from app.server.service.production_service import artifact_changes
        writes = [("projects", body, None), ("jobs", job, None), ("artifacts", {
            "id": f"{version_id}:0", "revision": 0, "project_id": version_id,
            "project_revision": 0, "base_revision": None, "created_at": timestamp,
            "content": artifact_changes({}, body)}, None)]
        if session:
            revision = session["revision"]
            if not deferred_job or session["project_id"] == id:
                updated = {**session, "project_id": version_id, "revision": revision + 1,
                           "updated_at": timestamp, "delivery": project.brief.delivery.model_dump()}
                writes.append(("sessions", updated, revision))
            for project_id in (id, version_id):
                link_id = hashlib.sha256(f"{session['id']}:{project_id}".encode()).hexdigest()
                try:
                    self.storage.get("session_projects", link_id)
                except KeyError:
                    writes.append(("session_projects", {"id": link_id, "revision": 0,
                        "session_id": session["id"], "project_id": project_id,
                        "created_at": timestamp}, None))
        # Assert the source revision too: concurrent edits must not create a stale version.
        expected_reads = [("projects", id, source.revision)]
        if deferred_job:
            expected_reads.append(("jobs", deferred_job["id"], deferred_job["revision"]))
        self.storage.commit(writes, expected_reads=expected_reads)
        return project, job

    def execute_deferred_video_remake(self, project, job):
        latest = self.storage.get("jobs", job["id"])
        if latest["cancel_requested"]:
            raise InterruptedError("用户取消；已完成的镜头已保留")
        selection = latest["payload"]["selection"]
        session_id = latest["payload"].get("session_id")
        try:
            session = self.storage.get("sessions", session_id) if session_id else None
        except KeyError:
            session = None
        try:
            version, _ = self.remake_video(project.id, selection["episode_numbers"], selection["shot_id"],
                                           selection["model_id"], selection["resolution"], f"deferred:{job['id']}",
                                           session, visual_direction=selection.get("visual_direction", ""),
                                           ambient_audio=selection.get("ambient_audio"),
                                           shot_ids=selection.get("shot_ids", ()), shot_notes=selection.get("shot_notes"),
                                           auto_direction=selection.get("auto_direction", False), deferred_job=latest)
        except Conflict:
            # Session switches and cancel requests can race the handoff transaction.
            current = self.storage.get("jobs", job["id"])
            if current["cancel_requested"]:
                raise InterruptedError("用户取消；已完成的镜头已保留") from None
            if session and self.storage.get("sessions", session["id"])["revision"] != session["revision"]:
                raise Pending("会话状态已更新，继续交接镜头重做") from None
            raise
        self.checkpoint(job, "已创建这批镜头的候选任务。" if selection.get("shot_ids")
                        else "已创建镜头候选，开始自动重做。")
        return version.id

    async def prepare_auto_direction(self, project, job):
        remake = project.video_remake
        episode = self.episode(project, remake["episode_numbers"][0])
        shot = next(s for s in episode.shots if s.id == remake["shot_ids"][0])
        await run_io(self.checkpoint, job, f"镜头 {shot.order}：正在设计拍法与运镜")
        try:
            (image_model, _), _ = self.montage_model(project, shot)
            rapid = bool(self.verified_montage_plan(project, shot, [], None))
            allowed = montage_stage_counts(shot.duration, rapid=rapid)
        except ValueError:
            allowed = []
        exact = explicit_montage_count(remake["selection"].get("visual_direction", ""))
        if shot.id in remake.get("continuous_shots", ()):
            allowed = []
        if exact is not None:
            if exact not in allowed:
                raise ValueError(f"本镜当前条件无法执行指定的 {exact} 个中间形态快切")
            allowed = [exact]
        plan = await direct_shot(self, project, episode, shot, allowed,
                                 self.settings.storyboard_video_constraints(project.brief))
        if shot.id in remake.get("continuous_shots", ()) and plan.method != "video":
            raise ValueError("连续动作需要动态视频方案，请继续调整本镜拍法")
        stages = planned_montage(plan, allowed)
        if stages:
            try:
                original = remake.get("montage_source") or remake["comparison_clip"]["file"]
                path = await self.media.path_async(original)
                if not path.is_file() or await self.media.duration(path) + .06 < shot.duration:
                    stages = []
            except (ValueError, OSError, KeyError):
                stages = []
        if exact is not None and not stages:
            raise ValueError(f"拍法未给出可执行的 {exact} 个中间形态；保留原片，请继续调整快切方案")
        await run_io(self.checkpoint, job, f"镜头 {shot.order}：拍摄方案已准备")
        episode.storyboard_revisions.append({
            "job_id": job["id"], "kind": "storyboard",
            "feedback": remake["selection"].get("visual_direction", ""), "created_at": now(),
            "previous": [shot.model_dump(include={"id", "order", "beat", "visual", "camera", "narration", "sound"})],
        })
        if stages:
            remake["montage_image_model"] = image_model
            remake["auto_plan"] = {"method": "montage", "reason": plan.reason, "stages": stages,
                                   "montage_motion": plan.montage_motion}
            motion = {"locked": "固定构图", "push": "缓推", "pull": "缓拉", "drift": "横移", "alternate": "交替推拉"}
            shot.beat = f"{len(stages)} 个中间形态的分段蒙太奇"
            shot.visual = "\n".join(f"{i}. {s['form']} | {s['background']}" for i, s in enumerate(stages, 1))
            shot.camera = "保留原片起幅与收幅；中间阶段逐段硬切，" + motion[plan.montage_motion] + "。"
            shot.video_prompt = ""
        else:
            remake["auto_plan"] = {"method": "video", "reason": plan.reason if plan.method == "video" else ""}
            shot.beat, shot.visual, shot.camera = plan.beat, plan.visual, plan.camera
            shot.video_prompt = canonical_video_prompt(project, shot)
        await run_io(self.save, project)

    async def prepare_continuous_direction(self, project, job, episode, shot):
        remake = project.video_remake
        planned = remake.setdefault("continuous_plans", {})
        if shot.id in planned or shot.clip or shot.remote:
            return
        if not (remake.get("auto_plan") or remake["selection"].get("shot_plan")):
            await run_io(self.checkpoint, job, f"镜头 {shot.order}：设计连续动作和收幅")
            plan = await direct_shot(self, project, episode, shot, [],
                                     self.settings.storyboard_video_constraints(project.brief))
            if plan.method != "video":
                raise ValueError(f"镜头 {shot.order} 需要连续动作，当前方案误用了静图蒙太奇")
            episode.storyboard_revisions.append({
                "job_id": job["id"], "kind": "storyboard", "feedback": shot_remake_direction(project, shot),
                "created_at": now(), "previous": [shot.model_dump(include={"id", "order", "beat", "visual", "camera"})],
            })
            shot.beat, shot.visual, shot.camera = plan.beat, plan.visual, plan.camera
        shot.video_prompt = canonical_video_prompt(project, shot)
        planned[shot.id] = True
        await run_io(self.save, project)

    async def review_continuous_remake(self, project, job, numbers, *, pending=False):
        failures = []
        for number in numbers:
            for shot in self.episode(project, number).shots:
                if shot.id not in project.video_remake.get("continuous_shots", ()) or not shot.clip.get("file"):
                    continue
                if not shot.clip.get("motion_review"):
                    if self.settings.mode == "mock":
                        review = {"status": "offline", "reason": "离线模式未验证画面"}
                    else:
                        target = motion_target(project, shot)
                        identity = ({"terminal_id": target.id, "terminal_reference": variant_master_source(target.reference)}
                                    if target else {})
                        await run_io(self.checkpoint, job, f"镜头 {shot.order}：复核视频里的主体动作")
                        try:
                            evidence = await inspect_motion(self.media, shot.clip, shot.duration)
                        except MotionDurationMismatch as error:
                            evidence = None
                            review = {"status": "review", "reason": str(error)}
                        except (OSError, ValueError) as error:
                            evidence = None
                            review = {"status": "pending", "reason": self.failure_message(
                                project, error, stage="visual_review", shot_id=shot.id)}
                        if evidence and evidence["long_holds"]:
                            review = {"status": "review", "reason": "检测到长时间画面停滞", **evidence}
                        elif evidence:
                            samples = [{"id": f"motion_{i + 1}", "role": "actual", "time": round(shot.duration * f, 2)}
                                       for i, f in enumerate((.04, .15, .27, .39, .52, .66, .78, .89, .97))]
                            if target:
                                samples.insert(0, {"id": "terminal_reference", "role": "master", "time": None})
                            review = await self.review_visual_media(project, shot.clip, samples, {
                                "kind": "continuous_motion",
                                "direction": shot_remake_direction(project, shot),
                                "required_action": shot.visual, "beat": shot.beat,
                                "possible_cuts_seconds": evidence["possible_cuts"],
                                "terminal_design": motion_target_instruction(target) if target else "",
                                "review_focus": ("把图片当作同一真实视频的时间序列比较。指出主体有无可读的中间动作、"
                                                 "是否仅整体缩放或换姿势、环境是否保持空间连续、终态动作是否可见。"
                                                 "若相邻抽帧无法判断动作是否连续，标注 uncertain。"),
                            }, comparison=target.reference if target else None)
                            review = {**review, **evidence}
                            if evidence["possible_cuts"] and review["status"] == "sampled":
                                review.update(status="pending", reason="检测到疑似硬切，请观看对应时间点确认")
                        review.update(identity)
                    shot.clip["motion_review"] = review
                    await run_io(self.save, project)
                if shot.clip["motion_review"]["status"] == "review":
                    failures.append(str(shot.order))
        if failures and not pending:
            raise ValueError("连续动作复核发现问题，候选已保留供对比：镜头 " + "、".join(failures))

    async def execute_video_remake(self, project, job, numbers=None):
        selection = project.video_remake
        if selection.get("phase_plans"):
            await self.execute_planned_montages(project, job)
            return
        if selection.get("selection", {}).get("auto_direction") and not selection.get("auto_plan"):
            await self.prepare_auto_direction(project, job)
        if remake_montage(selection):
            await self.execute_montage(project, job)
            return
        numbers, ids = numbers or selection["episode_numbers"], selection["shot_ids"]
        for number in numbers:
            episode = self.episode(project, number)
            for shot in episode.shots:
                if shot.id in selection.get("continuous_shots", ()):
                    await self.prepare_continuous_direction(project, job, episode, shot)
                if shot.id in ids and not shot.clip and not shot.remote:
                    await self.prepare_shot_video_model(project, shot, job)
        try:
            await self.execute({**job, "stage": Stage.VIDEO.value, "episode_numbers": numbers,
                                "_remake_step": True,
                                "payload": {"video_operation": "generate", "shot_ids": ids}})
        except Pending:
            if selection.get("continuous_shots"):
                project = await run_io(self.project, project.id)
                await self.review_continuous_remake(project, job, numbers, pending=True)
            raise
        project = await run_io(self.project, project.id)
        await self.review_continuous_remake(project, job, numbers)
        if any(not s.clip for e in project.episodes if e.script.number in numbers
               for s in e.shots if s.id in ids):
            raise Pending("重做片段尚未完成")
        if any(self.unadopted_shot_revision(project, n) for n in numbers):
            await run_io(self.checkpoint, job, "候选片段已完成，可对照原片后采用")
            return
        exports = [n for n in numbers if all(s.clip for s in self.episode(project, n).shots)]
        if exports:
            await self.execute({**job, "stage": Stage.EDIT.value, "episode_numbers": exports,
                                "_remake_step": True, "payload": {}})
            project = await run_io(self.project, project.id)
            if any(not self.episode(project, n).output
                   or self.episode(project, n).preflight.get("export_issue") for n in exports):
                raise ValueError("新片段已保存，成片合成尚未完成；请查看合成问题后重新合成")
        else:
            await run_io(self.checkpoint, job, "重做片段已保存；本集其他片段完成后可合成成片")
