# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Targeted reference regeneration with durable receipts and optional single-shot continuation."""
import json
import hashlib
import asyncio

from app.domain import Stage
from app.domain.errors import Pending, TextSubmissionUnconfirmed
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.server.service.image_recovery_service import ImagePromptRepair
from app.storage.errors import Conflict
from app.utils.time import now
from app.model.provenance import portrait_image_model, account_signature
from app.model.providers.image_error import confirmed_image_rejection


class ReferenceOperations:
    QUALITY_REFERENCE_LIMIT = 2
    REFERENCE_REPAIR_EXHAUSTED = "参考图自动修复已停止：当前输入没有可用的新替代图，请在镜头处理面板更换参考图；已完成内容保留。"

    def reference_needs_optimization(self, shot, reference):
        replacement = shot.reference_overrides.get(reference["key"])
        return not replacement or self.reference_fingerprint(replacement) == reference.get("fingerprint")

    def reference_repair_targets(self, shot):
        error = shot.remote.get("error") or {}
        if shot.clip or not isinstance(error, dict) or error.get("kind") != "input_image_rejected":
            raise ValueError("此镜头没有需要自动优化的被拒绝参考图")
        references = error.get("references") or ([error["reference"]] if error.get("reference") else
                                                 shot.remote.get("reference_inputs", []))
        return [ref for ref in references if isinstance(ref, dict) and ref.get("asset_id") and ref.get("key")]

    def located_quality_reference(self, project, shot, video, reference):
        """Spend on a slot only when the rejection identifies its input."""
        def matches(ref):
            return ref.get("fingerprint") == reference["fingerprint"]

        error = shot.remote.get("error") or {}
        explicit = error.get("references") or ([error["reference"]] if error.get("reference") else [])
        if any(matches(ref) for ref in explicit):
            return True
        return any((item.get("provider"), item.get("model")) == (video.provider, video.model)
                   and item.get("localized", len(item.get("inputs", [])) == 1)
                   and any(matches(ref) for ref in item.get("inputs", []))
                   for item in project.video_reference_rejections)

    async def repair_quality_reference_slot(self, project, shot, reference, video, job):
        """Authorize at most one automatic repair per slot and video model across clicks."""
        key = reference["key"]
        owner = shot.reference_optimization
        attempts = owner.setdefault("quality_attempts", {})
        identity = f"{video.provider}:{video.model}:{key}"
        slot = attempts.get(identity)
        image_id, image = self.settings.choose("image", project.brief)
        text_id, text = self.settings.choose("text", project.brief)
        if (self.settings.mode == "real" and video.provider == "seedance"
                and (not portrait_image_model(image) or not account_signature(image)
                     or account_signature(image) != account_signature(video))):
            raise ValueError("写实人像优化需要同账号的 Seedream 5.0 Flash 或 Pro 文生图模型或可用人像资产")
        if slot is None:
            if sum(attempt.get("operation_job_id") == job["id"]
                   for episode in project.episodes for target in episode.shots
                   for attempt in target.reference_optimization.get("quality_attempts", {}).values()
                   ) >= self.QUALITY_REFERENCE_LIMIT:
                raise ValueError(self.REFERENCE_REPAIR_EXHAUSTED)
            slot = {"reference": reference, "image": {}, "operation_job_id": job["id"],
                    "image_model": image_id, "image_version": image.model,
                    "text_model": text_id, "text_version": text.model}
            attempts[identity] = slot
            await run_io(self.save, project)
        elif (slot["reference"]["fingerprint"] != reference["fingerprint"] or slot.get("status") == "ready"
              or slot.get("unusable")
              or slot.get("status") == "blocked" and not slot["image"].get("url")):
            if slot["image"].get("status") == "submitting" and not slot["image"].get("url"):
                raise TextSubmissionUnconfirmed("参考图请求结果待核实；核实前不会再次提交")
            raise ValueError(self.REFERENCE_REPAIR_EXHAUSTED)
        state = {"slots": {key: slot}}
        payload = {k: slot[k] for k in ("image_model", "image_version", "text_model", "text_version")}
        try:
            await self.repair_reference_images(project, job, shot, {
                **payload, "references": [reference], "quality_repair": True}, state)
        except Exception:
            prompt = slot.get("text_prompt")
            text_key = hashlib.sha256((prompt + ImagePromptRepair.__name__).encode()).hexdigest() if prompt else None
            if (slot["image"].get("status") == "submitting" and not slot["image"].get("url")
                    or project.text_cache.get(text_key, {}).get("status") == "submitting"):
                raise TextSubmissionUnconfirmed("参考图请求结果待核实；核实前不会再次提交") from None
            raise
        owner.setdefault("slots", {})[key] = slot
        owner["prompt_version"] = 2
        await run_io(self.save, project)

    async def repair_quality_video_inputs(self, project, job, numbers, *, shot_ids=None):
        """Fix the actual rejected inputs before allowing a fresh video submission."""
        if not self.has_video_reference_rejections(project):
            return False, []
        # Resolve existing uncertain video requests before buying any replacements.
        if any(s.remote.get("status") == "submitting" and not s.clip
               for n in numbers for s in self.episode(project, n).shots):
            return False, []
        changed, errors = False, []
        paid = job.get("payload", {}).get("repair_rejected_references") is True
        for number in numbers:
            episode = self.episode(project, number)
            for shot in episode.shots:
                confirmed = self.confirmed_reference_rejection(shot)
                if (shot_ids and shot.id not in shot_ids) or shot.clip or (shot.remote and not confirmed):
                    continue
                affected = bool(confirmed or shot.preflight.get("reference_block"))
                try:
                    model_id, video = self.choose_shot_video_model(project, shot)
                    rejected = self.rejected_video_references(project, shot, model_id)
                    if not rejected and not confirmed:
                        continue
                    affected = True
                    if await self.reuse_accepted_video_references(project, shot, model_id, rejected):
                        shot.preflight = {}
                        await run_io(self.save, project)
                        await run_io(self.checkpoint, job, f"第 {number} 集镜头 {shot.order}："
                                     "已复用通过视频生成的替代参考图，无需重新生图")
                        changed = True
                    if paid and not any(isinstance(error, TextSubmissionUnconfirmed) for error in errors):
                        for ref in self.rejected_video_references(project, shot, model_id):
                            if ref.get("asset_id") and self.located_quality_reference(project, shot, video, ref):
                                await self.repair_quality_reference_slot(project, shot, ref, video, job)
                                changed = True
                    await self.check_preflight_references(project, episode, [shot], job)
                    if not paid or not confirmed or shot.preflight.get("reference_block"):
                        continue
                    # Never reissue unchanged rejected bytes, even after a model change.
                    rejected_receipt = self.reference_repair_targets(shot)
                    current = {self.reference_fingerprint(record)
                               for _, record in self.video_reference_records(project, shot, model_id)}
                    if not rejected_receipt or any(ref.get("fingerprint") in current for ref in rejected_receipt):
                        continue
                    await self.prepare_video_retry(project, episode, shot, job)
                    previous = dict(shot.remote)
                    shot.remote = {}
                    await run_io(self.video_retry_notice, job, "reference_repaired",
                                 f"第 {number} 集镜头 {shot.order}：被拒参考图已更换并通过预检，继续制作",
                                 project=project, previous=previous)
                    changed = True
                except InterruptedError:
                    raise
                except (Pending, TextSubmissionUnconfirmed) as error:
                    errors.append(error)
                except Exception as error:
                    if affected:
                        errors.append(error)
        return changed, errors

    def optimize_video_reference(self, id, number, shot_id, request, key):
        if not request.allow_paid_retry:
            raise ValueError("请确认自动优化参考图和继续制作可能产生模型费用")
        if not key or len(key) > 150:
            raise ValueError("请提供 1–150 字符的 Idempotency-Key")
        previous_jobs = self.jobs(id)
        for previous in previous_jobs:
            if previous["key"] == key:
                original = previous["payload"]
                if (original.get("video_operation") != "optimize_reference"
                        or original.get("shot_ids") != [shot_id]
                        or previous["episode_numbers"] != [number]
                        or original.get("requested_reference_key") != request.reference_key
                        or original.get("restore_style", False) != request.restore_style
                        or original.get("resume_video") != request.resume_video):
                    raise Conflict("同一幂等键不能提交不同任务")
                return previous
        project = self.project(id)
        _, shot = self.recovery_shot(project, number, shot_id)
        model_id, video = self.choose_shot_video_model(project, shot)
        local_rejection = not shot.remote and not shot.clip and shot.preflight.get("reference_block")
        if local_rejection:
            references = self.rejected_video_references(project, shot, model_id)
            if any(not ref.get("asset_id") or not self.located_quality_reference(project, shot, video, ref)
                   for ref in references):
                raise ValueError("供应商未能定位可自动更换的参考图，请在镜头面板选择合适的替代图")
        else:
            references = self.reference_repair_targets(shot)
        if request.reference_key:
            all_references = references
            references = [ref for ref in references if ref["key"] == request.reference_key]
            if request.resume_video and any(
                    ref["key"] != request.reference_key and self.reference_needs_optimization(shot, ref)
                    for ref in all_references):
                raise ValueError("自动继续制作前需要优化本镜头全部被拒参考图")
        elif not request.restore_style:
            references = [ref for ref in references if self.reference_needs_optimization(shot, ref)]
        image_id, image = self.settings.choose("image", project.brief)
        text_id, text = self.settings.choose("text", project.brief)
        privacy = "PrivacyInformation" in shot.remote.get("error", {}).get("code", "")
        if (self.settings.mode == "real" and (privacy or local_rejection) and video.provider == "seedance"
                and (not portrait_image_model(image) or not account_signature(image)
                     or account_signature(image) != account_signature(video))):
            raise ValueError("写实人像优化需要同账号的 Seedream 5.0 Flash 或 Pro 文生图模型或可用人像资产")
        content = {"references": references, "image_model": image_id, "image_version": image.model,
                   "text_model": text_id, "text_version": text.model,
                   "restore_style": request.restore_style, "prompt_version": 2,
                   "requested_reference_key": request.reference_key,
                   "resume_video": request.resume_video, "allow_paid_retry": True,
                   "previous_remote": dict(shot.remote)}
        if local_rejection:
            self.validate_stage(project, Stage.VIDEO, [number])
            content.update(local_rejection=True, quality_repair=True)
        payload = {"stage": Stage.VIDEO.value, "episode_numbers": [number], "shot_ids": [shot.id],
                   "video_operation": "optimize_reference", **content}
        for previous in reversed(previous_jobs):
            comparable = {k: v for k, v in previous["payload"].items() if k != "retry_started"}
            # A new authorized click must not silently return a finished failure.
            # Exact-key replays above remain idempotent; saved provider receipts
            # still protect execution from submitting unknown paid requests again.
            if (comparable == payload and previous["status"] in {"queued", "running"}
                    and not previous.get("cancel_requested")):
                return previous
        if not references:
            raise ValueError("被拒绝的参考图已替换，请重新提交此镜头")
        for ref in references:
            self.asset(project, ref["asset_id"])
        return self.queue_video_operation(project, number, shot, "optimize_reference", key, **content)

    async def execute_reference_optimization(self, project, job):
        payload = job["payload"]
        episode, shot = self.recovery_shot(project, job["episode_numbers"][0], payload["shot_ids"][0])
        state = shot.reference_optimization
        if state.get("job_id") == job["id"] and state.get("status") == "completed":
            return
        if payload.get("prompt_version", 1) < 2:
            raise ValueError("旧参考图优化方案已停用；已保存图片保留，请按项目风格重新优化")
        if state.get("job_id") != job["id"]:
            if shot.remote != payload["previous_remote"] or shot.clip:
                raise Conflict("镜头任务已更新，请查看最新进度")
            if payload.get("local_rejection"):
                model_id, _ = self.choose_shot_video_model(project, shot)
                current = {(ref["key"], ref["fingerprint"])
                           for ref in self.rejected_video_references(project, shot, model_id)}
                if any((ref["key"], ref["fingerprint"]) not in current for ref in payload["references"]):
                    raise Conflict("镜头参考图已更新，请查看最新进度")
            state = {"job_id": job["id"], "status": "optimizing", "slots": {}, "started_at": now(),
                     "quality_attempts": state.get("quality_attempts", {}),
                     "prompt_version": payload.get("prompt_version", 1)}
            shot.reference_optimization = state
            await run_io(self.save, project)
        if (payload.get("local_rejection") and not payload.get("restore_style")
                and not shot.remote and not shot.clip and not state["slots"]):
            model_id, _ = self.choose_shot_video_model(project, shot)
            current = {(ref["key"], ref["fingerprint"]) for ref in payload["references"]}
            rejected = [ref for ref in self.rejected_video_references(project, shot, model_id)
                        if (ref["key"], ref["fingerprint"]) in current]
            if await self.reuse_accepted_video_references(project, shot, model_id, rejected):
                shot.preflight = {}
                await run_io(self.save, project)
                await run_io(self.checkpoint, job, "已复用通过视频生成的替代参考图，无需重新生图")
        await self.repair_reference_images(project, job, shot, payload, state)
        if payload["resume_video"]:
            if not state.get("continuation_notified"):
                state["continuation_notified"] = True
                await run_io(self.save, project)
                await run_io(self.checkpoint, job, "参考图已保存，正在预检并继续制作此镜头")
            if payload.get("local_rejection"):
                await self.execute({**job, "payload": {**payload, "video_operation": "generate"}})
                project = await run_io(self.project, project.id)
                episode, shot = self.recovery_shot(project, job["episode_numbers"][0], payload["shot_ids"][0])
                state = shot.reference_optimization
            else:
                await self.execute_video_retry(project, shot, job)
            if not shot.clip:
                raise Pending("此镜头视频结果仍在确认，已保存优化后的参考图")
            if all(s.clip for s in episode.shots):
                # Reuse the regular export stage, including saved audio/subtitles and output history.
                self.mark_export_pending(episode)
                await run_io(self.save, project)
                export_job = {**job, "stage": Stage.EDIT.value,
                              "payload": {**payload, "video_operation": "reference_export"}}
                await self.execute(export_job)
                project = await run_io(self.project, project.id)
                _, shot = self.recovery_shot(project, episode.script.number, shot.id)
                state = shot.reference_optimization
        state["status"] = "completed"
        await run_io(self.save, project)
        await run_io(self.checkpoint, job, "此镜头参考图已自动优化；其他镜头与已完成产物保留")

    async def repair_reference_images(self, project, job, shot, payload, state):
        """Prepare replacements with durable slot receipts; never submit video here."""
        # Completed slots and generated URLs survive worker restarts; no new request for saved results.
        errors = []
        prepared = []
        selected = set()
        # Check every old receipt before buying text or images for any slot.
        for reference in payload["references"]:
            slot = state["slots"].get(reference["key"], {})
            record = slot.get("image", {})
            prompt = slot.get("text_prompt")
            text_key = hashlib.sha256((prompt + ImagePromptRepair.__name__).encode()).hexdigest() if prompt else None
            if (record.get("status") == "submitting" and not record.get("url")
                    and not confirmed_image_rejection(record)
                    or project.text_cache.get(text_key, {}).get("status") == "submitting"):
                raise TextSubmissionUnconfirmed("参考图请求结果待核实；核实前不会再次提交")
        for reference in payload["references"]:
            key = reference["key"]
            if key in selected:
                continue
            selected.add(key)
            slot = state["slots"].setdefault(key, {"reference": reference, "image": {},
                                                  "previous_image": dict(shot.reference_overrides.get(key, {}))})
            if slot.get("status") == "ready":
                continue
            if not payload.get("restore_style") and not self.reference_needs_optimization(shot, reference):
                slot.update(status="ready", image=dict(shot.reference_overrides[key]))
                await run_io(self.save, project)
                continue
            asset = self.asset(project, reference["asset_id"])
            record = slot["image"]
            await run_io(self.checkpoint, job, f"{asset.name}：正在自动优化被拒绝的参考图，原图保留")
            try:
                current_image, image_spec = self.settings.choose("image", project.brief)
                if current_image != payload["image_model"] or image_spec.model != payload["image_version"]:
                    raise ValueError("模型配置已变更，请恢复原配置后续跑")
                if "prompt" not in slot:
                    text_spec = self.settings.models[payload["text_model"]]
                    if text_spec.model != payload["text_version"]:
                        raise ValueError("模型配置已变更，请恢复原配置后续跑")
                    index = reference.get("variant_index")
                    original = shot.reference_overrides.get(key) or (asset.reference if index is None else asset.variants[index])
                    context = {"asset": asset.model_dump(include={"id", "kind", "name", "description",
                                                                 "visual_prompt", "invariants"}),
                               "shot": shot.model_dump(include={"visual", "camera", "start_state", "end_state"}),
                               "original_prompt": original.get("prompt") or asset.visual_prompt,
                               "rejection_code": shot.remote.get("error", {}).get("code"),
                               "max_prompt_chars": self.settings.models[payload["image_model"]].max_prompt_chars}
                    from app.server.service.reference_prompt_service import frame_anchor_candidates, frame_sources
                    context["sources"] = frame_sources(project, asset, shot.visual)
                    context["anchor_candidates"] = frame_anchor_candidates(project)
                    if payload.get("quality_repair") and asset.kind == "scene":
                        context["reference_role"] = (
                            "只生成场景环境参考，保留已确认的地点、布景、主要道具和项目风格；"
                            "角色形象由独立人物素材提供，场景图不出现人物、人脸、倒影或人物照片。")
                    prompt = slot.get("text_prompt")
                    if not prompt:
                        prompt = prompts.render("production/reference_repair.md", request=prompts.context(project),
                                                content=json.dumps(context, ensure_ascii=False))
                        slot["text_prompt"] = prompt
                        await run_io(self.save, project)
                    revised, contract = await self.prepare_image_repair(
                        project, asset, slot, prompt, image_spec.max_prompt_chars,
                        model_code=payload["text_model"], script=shot.visual)
                    if revised == context["original_prompt"].strip():
                        slot["unusable"] = True
                        raise ValueError("参考图片自动适配未产生有效修改，请调整素材描述或导入参考图")
                    slot["prompt"] = revised
                    record["reference_contract"] = contract
                    # This generation is adaptation round one; at most one further image repair is allowed.
                    record["auto_repair"] = {"round": 1, "prompt": revised,
                                            "original_prompt": context["original_prompt"], "attempts": []}
                    await run_io(self.save, project)
                prepared.append((reference, slot, asset))
            except Exception as error:
                slot.update(status="blocked", message=self.failure_message(project, error, shot_id=shot.id))
                state["status"] = "blocked"
                await run_io(self.save, project)
                if record.get("status") == "submitting" or not record or isinstance(error, TextSubmissionUnconfirmed):
                    raise
                errors.append(error)

        # Prepare text serially before parallel writes; all image receipts and fees share one lock.
        work = iter(prepared)
        state_lock = asyncio.Lock()
        stopped = asyncio.Event()

        async def generate(reference, slot, asset):
            key, record = reference["key"], slot["image"]
            try:
                await self.image_with_recovery(project, job, asset, record, slot["prompt"],
                                               f"reference_optimization:{slot.get('operation_job_id', job['id'])}:{key}",
                                               repair_model_code=payload["text_model"], state_lock=state_lock)
                async with state_lock:
                    await publish(reference, slot, asset)
            except Exception as error:
                # Signal before waiting for the archive lock so a finishing sibling cannot claim more work.
                if record.get("status") == "submitting" or not record or isinstance(error, TextSubmissionUnconfirmed):
                    stopped.set()
                async with state_lock:
                    slot.update(status="blocked", message=self.failure_message(project, error, shot_id=shot.id))
                    state["status"] = "blocked"
                    await run_io(self.save, project)
                errors.append(error)

        async def publish(reference, slot, asset):
            key, record = reference["key"], slot["image"]
            if self.settings.mode == "real" and not record.get("file"):
                raise ValueError("参考图片自动适配未完成，请导入参考图后继续")
            if self.reference_fingerprint(record) == reference.get("fingerprint"):
                slot["unusable"] = True
                raise ValueError("参考图仍是已拒绝版本；自动优化没有产生新的图片")
            if payload.get("quality_repair"):
                # A new file is insufficient if its exact bytes have already been rejected.
                video_id, _ = self.choose_shot_video_model(project, shot)
                probe = shot.model_copy(update={"reference_overrides": {**shot.reference_overrides, key: record}})
                if any(ref["key"] == key for ref in self.rejected_video_references(project, probe, video_id)):
                    slot["unusable"] = True
                    raise ValueError("参考图仍是已拒绝版本；自动优化没有产生可用的新图片")
            shot.reference_overrides[key] = {**record, "reference_fingerprint": self.reference_fingerprint(record)}
            shot.preflight = {}
            slot["status"] = "ready"
            await run_io(self.save, project)
            await run_io(self.checkpoint, job, f"{asset.name}：新参考图已保存，仅替换此镜头")

        async def worker():
            while not stopped.is_set():
                item = next(work, None)
                if item is None:
                    return
                await generate(*item)

        workers = [asyncio.create_task(worker())
                   for _ in range(min(len(prepared), self.settings.max_inflight_images))]
        if workers:
            try:
                await asyncio.wait(workers)
            except BaseException:
                for task in workers:
                    task.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
                raise
            for task in workers:
                task.result()
        if errors:
            raise errors[0]
        if state.get("status") != "ready":
            state["status"] = "ready"
            await run_io(self.save, project)
