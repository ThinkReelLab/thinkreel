# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""制作阶段编排；通过制作服务保存项目与任务断点。

Production stage orchestration; save project and task checkpoints through the production
service.
"""
from app.server.service.async_io import run_io
import asyncio
import hashlib
from copy import deepcopy
from app.domain.narration import estimate_narration, needs_voice, voice_window
from app.domain.craft import normalize_generated_asset
from app.prompt import production as prompts
from app.domain.asset_visuals import (
    asset_prompt_context, variant_batch_deferred, variant_has_pending_request, variant_master_rejected,
)
from app.domain import Asset, AssetSpec, Discovery, Episode, EpisodeScript, ScriptCandidate, PostProcess, ScriptResult, Shot, Stage, uid
from app.domain.entities import ScriptOptions
from app.domain.errors import Pending, TextSubmissionUnconfirmed
from app.domain.production_scope import scoped_assets, planning_assets, needed_variant_slots
from app.model.providers.image_error import confirmed_image_rejection
from app.server.service.continuous_motion import first_takes, take_adjustment, take_challenge, motion_target
from app.model.call_logging import diagnostic_context
from app.model.text_tasks import text_task
from app.server.service.reference_prompt_service import (
    ReferencePlanBlocked, contaminated_reference, fresh_record, variant_image_prompt, variant_labels,
)
from app.server.service.reference_visual_repair import repair_visual_reference
from app.server.service.cast_reference import (
    CAST_IMAGE_REQUIRED, CAST_REFRESH_REASON, CAST_VISION_REQUIRED, cast_board, cast_prompt,
    cast_input_groups, cast_reference_state, cast_refresh_block, cast_refresh_targets, cast_snapshot, cast_sources,
)
from app.storage.errors import Conflict
from app.server.service.storyboard_recovery_service import (
    STORYBOARD_REPLAY_CHANGED, storyboard_replay_pending, storyboard_request,
)


class StageOperations:
    async def generate_script_options(self, project, job, pending, localized):
        await run_io(self.checkpoint, job, "编写三个剧本初稿")
        checkpoint = pending[1] if pending else project.script_draft
        context_at = checkpoint.get("context_at") or job["created_at"]
        notes = await run_io(self.creative_notes, project.id, context_at)
        source = await self.source(project, job)
        prompt = prompts.script_options_prompt(project, source, notes)
        if pending:
            # Resume the exact paid task when only a known scope instruction was added.
            prompt = next((value for value in prompts.legacy_prompt_variants(prompt, ScriptOptions)
                           if hashlib.sha256(value.encode()).hexdigest() == checkpoint.get("task_key")), prompt)
        task_key = hashlib.sha256(prompt.encode()).hexdigest()
        if pending and checkpoint.get("task_key") != task_key:
            raise TextSubmissionUnconfirmed("原初稿制作要求已改变，不能用新要求重发原请求")
        result = (await self.cached_text_result(project, pending[0], ScriptOptions) if pending
                  else self.completed_script(project, prompt, ScriptOptions))
        if result is None:
            project.script_draft = {"operation": "options", "job_id": job["id"], "episode_number": 1,
                                    "task_key": task_key, "context_at": context_at}
            await run_io(self.save, project)
            result = await self.text(project, prompt, ScriptOptions, {"candidates": [
                ScriptCandidate(title=f"{project.brief.title} · {label}",
                    rationale=localized("离线流程样例；选中后仅精修此方向", "Offline sample; refine only this direction after selection"),
                    episodes=[EpisodeScript(number=1, title=label, synopsis=source[:200],
                                            script=f"{label}\n{source[:800]}", hook=label)]).model_dump()
                for label in (localized("从人物出发", "Start with the character"),
                              localized("从关键事件出发", "Start with the key event"),
                              localized("从结果出发", "Start with the outcome"))]})
        project.script_options = result.candidates
        project.script_draft = {}
        await run_io(self.save, project)
        await run_io(self.checkpoint, job, "三个初稿已就绪，请选择一个方向")

    async def image_stage(self, project, job, stage):
        assets = [a for a in project.assets if not job.get("payload", {}).get("asset_ids")
                  or a.id in job["payload"]["asset_ids"]]
        cast_assets = [a for a in assets if a.cast and (not job.get("_automatic") or not cast_refresh_block(a))
                       ] if stage == Stage.REFERENCES else []
        assets = [a for a in assets if not a.cast]
        if stage == Stage.VARIANTS:
            affected = [a.id for a in assets if contaminated_reference(project, a)]
            if affected:
                await self.image_stage(project, {
                    **job, "payload": {**job.get("payload", {}), "asset_ids": affected}}, Stage.REFERENCES)
            deferred = [a.name for a in assets if variant_batch_deferred(a)]
            if deferred:
                await run_io(self.checkpoint, job, "主参考图有待修复，暂不生成这些角色的变体：" + "、".join(deferred))
                assets = [a for a in assets if not variant_batch_deferred(a)]
        blocked_plans = await self.prepare_reference_prompts(project, job, assets, variants=stage == Stage.VARIANTS)
        _, image_spec = self.settings.choose("image", project.brief)
        work = []
        for asset in assets:
            if asset.id in blocked_plans:
                continue
            # #region debug-point A:reference-prompt
            import os
            if stage == Stage.REFERENCES and os.getenv("THINKREEL_DEBUG_REFERENCE"):
                base, _ = self.reference_image_prompt(asset, image_spec.max_prompt_chars)
                try:
                    import json
                    import urllib.request
                    urllib.request.urlopen(urllib.request.Request(os.environ["THINKREEL_DEBUG_REFERENCE"], data=json.dumps({"sessionId": "reference-scene-drift", "runId": os.getenv("THINKREEL_DEBUG_RUN", "pre"), "hypothesisId": "A", "location": "image_stage", "msg": "[DEBUG] asset intent versus effective shared prompt", "data": {"asset": asset.id, "kind": asset.kind, "name": asset.name, "visual": asset.visual_prompt, "invariants": asset.invariants, "effective_prompt": base, "stored_prompt": asset.reference.get("prompt"), "status": asset.reference.get("status"), "provenance": asset.reference.get("provenance")}}, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"}), timeout=1).close()
                except Exception:
                    pass
            # #endregion
            if stage == Stage.REFERENCES:
                base, contract = self.reference_image_prompt(asset, image_spec.max_prompt_chars)
                if contract and fresh_record(asset.reference):
                    asset.reference["reference_contract"] = contract
                    if asset.feedback.strip():
                        asset.reference["revision_feedback"] = asset.feedback
                work.append((asset, asset.reference, base, "reference:" + asset.id,
                             "生成素材：" + asset.name))
            else:
                while len(asset.variants) < project.brief.variants_per_asset:
                    asset.variants.append({})
                for index, variant in enumerate(asset.variants):
                    if "_variant_slots" in job and index not in job["_variant_slots"].get(asset.id, ()):
                        continue
                    if variant_master_rejected(asset) and not variant_has_pending_request(variant):
                        continue
                    labels = variant_labels(asset.kind, project.brief.content_language == "en", form=bool(asset.form))
                    if fresh_record(variant):
                        variant["label"] = labels[index]
                        prompt, variant["reference_contract"] = variant_image_prompt(asset, index, image_spec)
                    else:
                        prompt = variant.get("prompt") or ""
                    work.append((asset, variant, prompt,
                                 f"variant:{asset.id}:{index}", f"{asset.name} 变体 {index + 1}"))
        review_work = [(asset, record) for asset, record, *_ in work
                       if record.get("status") != "ready" or (stage == Stage.VARIANTS
                                                               and not record.get("visual_review"))
                       or (stage == Stage.REFERENCES and not record.get("visual_review") and
                           (record.get("visual_review_required") or
                            (record.get("reference_contract", {}).get("frame") or {}).get("revision_focus")))]
        work = iter(work)
        state_lock = asyncio.Lock()
        stopped = asyncio.Event()
        errors = []
        rejected = []

        async def worker():
            while not stopped.is_set():
                item = next(work, None)
                if item is None:
                    return
                asset, record, prompt, purpose, message = item
                try:
                    references = None
                    if stage == Stage.REFERENCES and fresh_record(record):
                        source = await self.prepare_reference_edit(project, job, asset, image_spec,
                                                                   record.get("reference_contract") or {}, state_lock)
                        if source:
                            filename, data, boxes = source
                            prompt, record["reference_contract"] = self.reference_image_prompt(
                                asset, image_spec.max_prompt_chars, local_edit_source=filename, edit_boxes=boxes)
                            references = [data]
                            message = ("遮住旧结构后重建：" if boxes else "按上一版参考图局部重绘：") + asset.name
                    elif (stage == Stage.VARIANTS and not record.get("url")
                          and record.get("status") not in {"ready", "submitting"}):
                        _, spec = self.settings.choose("image", project.brief)
                        # MiniMax 仅支持人物参考；Seedream 可传场景/主题参考。
                        # MiniMax supports character references only; Seedream accepts scene/theme references.
                        contract = record.get("reference_contract", {})
                        if contract.get("variant_framing"):
                            references = await self.variant_reference_input(asset, spec, contract)
                        elif spec.provider == "seedream" or (
                                spec.provider == "minimax-image" and asset.kind == "character"):
                            url = await run_io(self.media.remote_url, asset.reference)
                            references = [url] if url else None
                    async with state_lock:
                        if stopped.is_set():
                            return
                        await run_io(self.checkpoint, job, message)
                    if stopped.is_set():
                        return
                    with diagnostic_context(asset_id=asset.id, image_purpose=purpose):
                        if stage == Stage.REFERENCES and record.get("status") != "ready":
                            record["visual_review_required"] = True
                        await self.image_with_recovery(project, job, asset, record, prompt, purpose,
                                                       references=references, state_lock=state_lock)
                except Exception as error:
                    # A final provider rejection is local. Keep the global stop for unknown
                    # submissions, budget, cancellation, storage and configuration errors.
                    if record.get("status") == "failed" and confirmed_image_rejection(record):
                        rejected.append(error)
                        continue
                    errors.append(error)
                    stopped.set()
                    return

        workers = [asyncio.create_task(worker()) for _ in range(self.settings.max_inflight_images)]
        try:
            await asyncio.wait(workers)
        except BaseException:
            # 取消时等所有子任务的同步存档收尾，再让外层释放项目执行租约。
            # On cancellation, wait for synchronous child-task archiving before the outer scope releases the
            # project execution lease.
            for task in workers:
                task.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            raise
        if errors and stage != Stage.REFERENCES:
            raise errors[0]
        # Review sequentially after all parallel image writes finish.
        for asset, record in review_work:
            if record.get("status") == "ready":
                await self.review_reference_media(project, asset, record, variant=stage == Stage.VARIANTS)
        if stage == Stage.REFERENCES:
            for asset in assets:
                if asset.id not in blocked_plans:
                    await repair_visual_reference(self, project, job, asset, image_spec)
        if errors:
            # A failed sibling must not prevent checks and repairs on already saved images.
            raise errors[0]
        if stage == Stage.REFERENCES:
            for asset in assets:
                if asset.id not in blocked_plans:
                    await self.sync_saved_reference_script(project, job, asset)
            for asset in cast_assets:
                if not rejected or all(self.asset(project, aid).reference.get("status") == "ready" for aid in asset.cast):
                    await self.generate_cast_reference(project, job, asset, image_spec)
        if rejected:
            raise rejected[0]
        if blocked_plans:
            raise ReferencePlanBlocked()

    async def generate_cast_reference(self, project, job, asset, spec):
        record = asset.reference
        state = cast_reference_state(project, asset)
        if state in {"current", "sources"}:
            return
        if state == "stale" and any(not member.approved for member in cast_sources(project, asset).values()):
            # The member image is generated but may still be rejected by the user.
            return
        review_import = state == "stale" and record.get("imported") and record.get("file")
        needs_image = (state == "stale" and not review_import) or fresh_record(record)
        if ((needs_image or review_import or state == "unreviewed") and self.settings.mode != "mock"
                and not self.settings.choose("text", project.brief)[1].supports_vision):
            raise Conflict(CAST_VISION_REQUIRED)
        references, prompt, contract = None, record.get("prompt"), None
        if needs_image:
            if spec.provider != "seedream" or not spec.max_reference_images:
                raise Conflict(CAST_IMAGE_REQUIRED)
            members = cast_sources(project, asset)
            prompt = cast_prompt(asset, members, spec.max_prompt_chars, spec.max_reference_images,
                                 include_feedback=state != "stale")
            if self.settings.mode != "mock":
                references = [await cast_board(self.media, group) for group in
                              cast_input_groups([member.reference for member in members.values()],
                                                spec.max_reference_images)]
            contract = {"cast": cast_snapshot(members),
                        **({"cast_ratio": "16:9"} if len(members) >= 5 else {})}
        if state == "stale":
            self.invalidate_reference_storyboards(project, asset)
            asset.approved = False
            if review_import:
                record.pop("visual_review", None)
                record["reference_contract"] = {"cast": cast_snapshot(cast_sources(project, asset))}
            else:
                asset.preparation.setdefault("reference_history", []).append({
                    "reason": "角色原图更新，旧群像已归档", "reference": deepcopy(record),
                    "variants": deepcopy(asset.variants)})
                asset.reference, asset.variants = {}, []
                record = asset.reference
            asset.preparation["cast_refresh"] = True
            await run_io(self.save, project)
        elif state in {"unreviewed", "unverified"} and asset.approved:
            asset.approved = False
            await run_io(self.save, project)
        if contract:
            record["reference_contract"] = contract
        if record.get("status") != "ready":
            await self.image_with_recovery(project, job, asset, record, prompt or "", f"reference:{asset.id}",
                                           references=references)
        if not record.get("visual_review"):
            await self.review_reference_media(project, asset, record)
        if asset.preparation.pop("cast_refresh", None):
            await run_io(self.save, project)

    async def execute(self, job):
        project = await run_io(self.project, job["project_id"])
        english = project.brief.content_language == "en"
        def localized(zh, en):
            return en if english else zh
        if project.mode != self.settings.mode:
            raise ValueError("项目创建模式与当前运行模式不同；请复制新项目，避免混用测试素材和真实作品")
        stage = Stage(job["stage"])
        if stage == Stage.VARIANTS and job.get("payload", {}).get("variant_index") is not None:
            await self.execute_variant_rebuild(project, job)
            return
        numbers = job["episode_numbers"]
        if stage == Stage.STORYBOARD and not job.get("_storyboard_context"):
            recovery = job.get("payload", {}).get("storyboard_recovery")
            if not recovery:
                await run_io(self.require_storyboard_text_recovery, project, numbers)
            for number in numbers:
                scope = {"episode_number": number, "job_id": job["id"],
                    "context_at": recovery["context_at"] if recovery else job["created_at"],
                    "recovery": recovery}
                if storyboard_replay_pending(project, scope) and (number != recovery["episode_number"] or
                        len(self.episode(project, number).shots) + 1 != recovery["start"]):
                    raise TextSubmissionUnconfirmed(STORYBOARD_REPLAY_CHANGED)
                token = storyboard_request.set(scope)
                try:
                    await self.execute({**job, "_storyboard_context": True, "episode_numbers": [number]})
                finally:
                    storyboard_request.reset(token)
            return
        if stage == Stage.VIDEO and job.get("payload", {}).get("video_operation") == "optimize_reference":
            await self.execute_reference_optimization(project, job)
            return
        if stage == Stage.VIDEO and job.get("payload", {}).get("video_operation") == "remake_deferred":
            await run_io(self.execute_deferred_video_remake, project, job)
            return
        if not job.get("_remake_step") and project.video_remake:
            if job.get("payload", {}).get("video_operation") == "remake":
                await self.execute_video_remake(project, job)
                return
            remake_numbers = project.video_remake["episode_numbers"]
            resume_numbers = [n for n in remake_numbers if not numbers or n in numbers]
            if stage == Stage.AUTO and not job["payload"].get("stop_after_storyboard") and resume_numbers and any(
                    not self.episode(project, n).output for n in resume_numbers):
                await self.execute_video_remake(project, job, resume_numbers)
                project = await run_io(self.project, project.id)
        if job.get("payload", {}).get("shot_revision"):
            await self.execute_shot_revision(project, job)
            return
        if stage == Stage.STORYBOARD and job.get("payload", {}).get("storyboard_operation") == "repair":
            await self.execute_storyboard_repair(project, job)
            return
        if stage == Stage.SCRIPT and job.get("payload", {}).get("script_operation") == "revise":
            await self.execute_script_revision(project, job)
            return
        if stage == Stage.SCRIPT and job.get("payload", {}).get("script_operation") == "revise_options":
            await self.execute_script_option_revision(project, job)
            return
        if (stage in {Stage.SCRIPT, Stage.AUTO} and project.selected_script
                and project.script_choice == project.selected_script
                and (job.get("payload", {}).get("script_choice") == project.selected_script
                     or any("集已选剧本" in e.get("message", "") for e in job.get("events", [])))):
            return
        if stage == Stage.OPTIMIZE:
            await self.optimize_quality(project, job, numbers)
            return
        if stage == Stage.AUTO:
            storyboard_only = job["payload"].get("stop_after_storyboard")
            for _ in range(15):
                project = await run_io(self.project, job["project_id"])
                selected = numbers or [e.script.number for e in project.episodes]
                next_stage, reason = self.next_action(project, selected)
                if not next_stage and len(selected) > 1 and project.selected_script:
                    # A waiting decision belongs to that episode. Retain the job's
                    # original selection for the next pass and dispatch only ready peers.
                    choices = [(n, self.next_action(project, [n])) for n in selected]
                    runnable = [(n, action) for n, action in choices if action[0] and
                                (not storyboard_only or action[0] in {Stage.STORYBOARD, Stage.VARIANTS}
                                 or action[1] == CAST_REFRESH_REASON)]
                    if runnable:
                        next_stage, reason = runnable[0][1]
                        selected = [n for n, action in runnable if action == (next_stage, reason)]
                cast_refresh = next_stage == Stage.REFERENCES and reason == CAST_REFRESH_REASON
                if storyboard_only and not cast_refresh and next_stage not in {Stage.VARIANTS, Stage.STORYBOARD}:
                    return
                await run_io(self.checkpoint, job, reason)
                if next_stage is None:
                    if (all(a.approved for a in scoped_assets(project, selected))
                            and all(self.episode(project, n).storyboard_approved for n in selected)
                            and any(not s.clip and not s.remote and s.request
                                    and s.preflight.get("status") == "blocked"
                                    for n in selected for s in self.episode(project, n).shots)):
                        await self.execute({**job, "stage": Stage.VIDEO.value,
                                            "episode_numbers": selected, "_automatic": True})
                        continue
                    return
                targets = selected
                if next_stage == Stage.STORYBOARD:
                    count = project.brief.episode_seconds // project.brief.shot_seconds
                    targets = [n for n in selected if len(self.episode(project, n).shots) != count]
                elif next_stage == Stage.EDIT:
                    targets = [n for n in selected if not self.unadopted_shot_revision(project, n)
                               and self.export_ready(project, self.episode(project, n))]
                step = {**job, "stage": next_stage.value, "episode_numbers": targets, "_automatic": True}
                if next_stage in {Stage.REFERENCES, Stage.VARIANTS}:
                    assets = scoped_assets(project, selected)
                    if cast_refresh:
                        refresh = {a.id for a in cast_refresh_targets(project)}
                        assets = [a for a in assets if a.id in refresh]
                    elif next_stage == Stage.VARIANTS:
                        assets = self.pending_variant_assets(project, selected)
                        if project.episodes:
                            step["_variant_slots"] = needed_variant_slots(project, selected)
                    else:
                        assets = [a for a in assets if a.reference.get("status") != "ready" or
                                  not a.approved and a.reference.get("visual_review_required")
                                  and not a.reference.get("visual_review")]
                    step["payload"] = {**job["payload"], "asset_ids": [a.id for a in assets]}
                await self.execute(step)
                if next_stage == Stage.SCRIPT and project.script_choice:
                    return
            raise Pending("制作流程继续")
        if stage == Stage.POSTPROCESS:
            await run_io(self.checkpoint, job, "音视频后处理", stage.value)
            if job["payload"].get("operation") == "edit_generation":
                result = await self.generate_edit_draft(project, job)
            elif job["payload"].get("operation") == "episode_edit":
                episode = self.episode(project, job["payload"]["episode_number"])
                if episode.output.get("export_job_id") == job["id"]:
                    result = episode.output
                else:
                    result = await self.render_episode_edit(project, episode, job["payload"]["settings"], job)
            else:
                result = await self.media.process(PostProcess.model_validate(job["payload"]))
            latest = await run_io(self.storage.get, "jobs", job["id"])
            latest["output"] = result
            await run_io(self.save_job, latest)
            return
        if stage == Stage.EDIT and numbers and all(self.episode(project, n).postproduction for n in numbers):
            for number in numbers:
                episode = self.episode(project, number)
                if not episode.output or episode.output.get("reexport_required") or (
                        job.get("payload", {}).get("reexport") and episode.output.get("export_job_id") != job["id"]):
                    await run_io(self.checkpoint, job, f"第 {number} 集：正在合成编辑后的声音与字幕", stage)
                    await self.render_episode_edit(project, episode, episode.postproduction, job)
            return
        payload = job.get("payload", {})
        operation, shot_ids = payload.get("video_operation"), payload.get("shot_ids")
        scoped_video = (stage == Stage.VIDEO and operation in {"generate", "retry", "check"}
                        and shot_ids and len(shot_ids) == 1 and len(numbers) == 1
                        and not job.get("_remake_step"))
        if scoped_video:
            episode, shot = self.recovery_shot(project, numbers[0], shot_ids[0])
            if operation != "check":
                self.validate_single_video(project, episode, shot)
        else:
            if payload.get("asset_ids"):
                self.validate_stage(project, stage, numbers, image_ids=payload["asset_ids"])
            else:
                self.validate_stage(project, stage, numbers)
        await run_io(self.checkpoint, job, "开始 " + stage.value, stage.value)
        notes = (await run_io(self.creative_notes, project.id,
                             (job.get("payload", {}).get("script_context_at", job["created_at"])
                              if stage == Stage.SCRIPT else storyboard_request.get()["context_at"]
                              if stage == Stage.STORYBOARD else None))
                 if stage in {Stage.SCRIPT, Stage.DISCOVER, Stage.STORYBOARD} else [])
        if stage == Stage.SCRIPT:
            option = next((c for c in project.script_options if c.id == project.script_choice), None)
            if project.script_options and not option:
                return
            if project.candidates and all(len(c.episodes) == project.brief.episodes for c in project.candidates):
                return
            pending_script = self.script_text_request(project)
            if pending_script and project.text_cache[pending_script[0]]["status"] == "submitting":
                if not any(n.get("content", {}).get("pending_input_key") == pending_script[0]
                           for n in await run_io(self.notes, project.id) if isinstance(n.get("content"), dict)):
                    await run_io(self.save_note, project.id, "quality", {
                        "scope": f"第 {pending_script[1]['episode_number']} 集剧本",
                        "optimization": "deferred", "passed": False,
                        "pending_input_key": pending_script[0],
                        "revision_note": "审稿结果待确认，最后有效修订已保留；请使用本集文本恢复入口。"})
                raise TextSubmissionUnconfirmed("审稿结果待核实，最后有效草稿已保留；请使用本集文本恢复入口")
            legacy_generation = any(c.get("schema") == "ScriptResult" for c in project.text_cache.values())
            if not option and (project.script_draft.get("operation") == "options" or
                    not (project.candidates or project.script_draft or legacy_generation)):
                await self.generate_script_options(project, job, pending_script, localized)
                return
            if option and job.get("payload", {}).get("script_choice", option.id) != option.id:
                raise ValueError("当前选择的剧本初稿已改变")
            expansion_pending = pending_script if pending_script and pending_script[1].get("operation") == "expand" else None
            if expansion_pending:
                pending_script = None
            if pending_script:
                # Replay receipts from their immutable original seed, never from an older first draft.
                origin_job_id = pending_script[1]["job_id"]
                project.script_draft = pending_script[1]
                seed = project.script_draft.get("review_resume")
                if not seed:
                    raise TextSubmissionUnconfirmed("原审稿起点待核实，响应已保留；请使用本集文本恢复入口")
                seed["job_id"] = job["id"]
                project.script_draft["job_id"] = job["id"]
                try:
                    origin = await run_io(self.storage.get, "jobs", origin_job_id)
                except KeyError:
                    origin = {}
                if origin.get("project_id") == project.id:
                    notes = await run_io(self.creative_notes, project.id, origin["created_at"])
            context_at = ""
            if option:
                checkpoint = (expansion_pending[1] if expansion_pending else project.script_draft)
                context_at = checkpoint.get("context_at") or job["created_at"]
                notes = await run_io(self.creative_notes, project.id, context_at)
            source = await self.source(project, job)
            _, text_spec = self.settings.choose("text", project.brief)
            reasoning = " · 深度推理" if text_spec.script_thinking == "enabled" else ""
            if reasoning and self.settings.mode == "mock":
                reasoning += "（离线模拟）"
            start = len(project.candidates[0].episodes) + 1 if project.candidates else 1
            for n in range(start, project.brief.episodes + 1):
                await run_io(self.checkpoint, job, (f"编写第 {n} 集已选剧本" if option
                                                   else f"编写第 {n} 集的三个剧本方案") + reasoning)
                mock = {"candidates": [
                    ScriptCandidate(id=project.candidates[i].id if project.candidates else uid(),
                        title=f"Rehearsal {i + 1}: {project.brief.title}" if english else f"预演方案 {i + 1}：{project.brief.title}",
                        rationale=localized("离线流程样例；真实创作请切换 real 或导入剧本",
                                            "Offline workflow sample. Use live models or import a script for creative production."),
                        episodes=[EpisodeScript(number=n, title=f"Episode {n}" if english else f"第 {n} 集", synopsis=source[:200],
                            script=source[:1000], hook=project.brief.title,
                            cliffhanger=localized("下一集继续", "To be continued") if n < project.brief.episodes else "")]).model_dump()
                    for i in range(1 if option else 3)]}
                prompt = prompts.script_prompt(project, source, n, notes=notes, option=option)
                if not pending_script and not expansion_pending and project.script_draft.get("job_id") != job["id"]:
                    from app.server.service.brief_service import resolve_brief
                    resolved_brief = resolve_brief(project.brief)
                    if resolved_brief != project.brief:
                        self.settings.validate_brief(resolved_brief)
                        previous_key = hashlib.sha256(prompt.encode()).hexdigest()
                        project.brief = resolved_brief
                        prompt = prompts.script_prompt(project, source, n, notes=notes, option=option)
                        updated_key = hashlib.sha256(prompt.encode()).hexdigest()
                        # Rebind only this exact retained draft. Unknown/received
                        # requests and same-job replay keep their original inputs.
                        if project.script_draft.get("task_key") == previous_key:
                            project.script_draft["task_key"] = updated_key
                            resume_key = project.script_draft.get("review_resume", {})
                            if resume_key.get("task_key") == previous_key:
                                resume_key["task_key"] = updated_key
                        await run_io(self.save, project)
                saved = project.script_draft
                resume = saved.get("review_resume", {})
                task_key = hashlib.sha256(prompt.encode()).hexdigest()
                if pending_script and (saved.get("task_key") or resume.get("task_key", task_key)) != task_key:
                    raise TextSubmissionUnconfirmed("原审稿制作要求已改变，响应已保留；不能用新要求重发原请求")
                retained = (not pending_script and saved.get("candidates")
                            and saved.get("quality_status") == "needs_repair"
                            and saved.get("episode_number") == n and saved.get("operation") != "revise"
                            and saved.get("job_id") != job["id"]
                            and (saved.get("task_key") or resume.get(
                                "task_key", task_key)) == task_key)
                same_polish = (option and saved.get("operation") == "polish" and resume.get("candidates")
                               and saved.get("job_id") == job["id"] and saved.get("task_key") == task_key)
                if pending_script or retained or same_polish:
                    seed = resume if pending_script or same_polish else saved
                    result = ScriptResult.model_validate({"candidates": seed["candidates"]})
                elif option:
                    if expansion_pending and expansion_pending[1].get("task_key") != task_key:
                        raise TextSubmissionUnconfirmed("原剧本制作要求已改变，不能用新要求重发原请求")
                    with text_task("script"):
                        episode = (await self.cached_text_result(project, expansion_pending[0], EpisodeScript)
                                   if expansion_pending else self.completed_script(project, prompt, EpisodeScript))
                        if episode is None:
                            project.script_draft = {"operation": "expand", "job_id": job["id"],
                                "episode_number": n, "candidate_id": option.id, "task_key": task_key,
                                "context_at": context_at}
                            await run_io(self.save, project)
                            episode = await self.text(project, prompt, EpisodeScript, mock["candidates"][0]["episodes"][0])
                    if episode.number != n:
                        raise ValueError(f"扩写结果须对应第 {n} 集")
                    anchor = project.candidates[0] if project.candidates else option
                    result = ScriptResult(candidates=[anchor.model_copy(update={"episodes": [episode]})])
                    expansion_pending = None
                    project.script_draft = {}
                else:
                    result = self.completed_script(project, prompt, ScriptResult)
                    if result is None:
                        result = await self.text(project, prompt, ScriptResult, mock)
                if len(result.candidates) != (1 if option else 3) or any(
                        len(c.episodes) != 1 or c.episodes[0].number != n for c in result.candidates):
                    raise ValueError("剧本分集结果的方案数量或集号不符合本次任务")
                if len({c.id for c in result.candidates}) != len(result.candidates):
                    raise ValueError("剧本方案 id 必须唯一")
                if project.candidates and {c.id for c in result.candidates} != {c.id for c in project.candidates}:
                    raise ValueError("分集剧本改变了既有方案标识")
                async def publish_script_draft(draft, round_number, number=n, key=task_key):
                    project.script_draft = {
                        "job_id": job["id"], "episode_number": number, "round": round_number,
                        "task_key": key,
                        "candidates": [c.model_dump() for c in draft.candidates],
                    }
                    if option:
                        project.script_draft.update(operation="polish", candidate_id=option.id, context_at=context_at)
                    await run_io(self.save, project)
                result = await self.refine_creative(
                    project, job, f"第 {n} 集剧本", prompt, result,
                    {"anchors": prompts.script_anchors(project), "source": source, "strategy": notes,
                     **({"selected_direction": option.model_dump()} if option else {})},
                    on_draft=publish_script_draft, require_acceptance=True)
                if project.candidates:
                    by_id = {c.id: c for c in result.candidates}
                    if set(by_id) != {c.id for c in project.candidates}:
                        raise ValueError("分集剧本改变了既有方案标识")
                    for candidate in project.candidates:
                        candidate.episodes.extend(by_id[candidate.id].episodes)
                else:
                    project.candidates = result.candidates
                project.script_draft = {"context_at": context_at} if option and n < project.brief.episodes else {}
                if option and n == project.brief.episodes:
                    self.validate_scripts(project, project.candidates)
                    project.selected_script = option.id
                    project.episodes = [Episode(script=e) for e in project.candidates[0].episodes]
                pending_script = None
                await run_io(self.save, project)
            if option:
                quality = project.script_quality.get(option.id, {})
                message = ("已选剧本制作约束校验通过，创作意见已保留，可继续制作"
                           if any(q.get("status") == "review" for q in quality.values())
                           else "已选剧本通过验收，可继续制作")
                await run_io(self.checkpoint, job, message)
            self.validate_scripts(project, project.candidates)
            return
        if stage == Stage.DISCOVER:
            if project.assets:
                return
            mock = {"assets": [
                AssetSpec(id="theme", kind="theme", name=localized("主题参考", "Theme reference"), description=project.brief.title,
                          visual_prompt=localized("电影摄影，主体处于画面中心，柔和自然光，", "Cinematic photography, centered subject, soft natural light, ") + project.brief.style,
                          invariants=project.brief.style).model_dump(),
                AssetSpec(id="scene", kind="scene", name=localized("主场景", "Main setting"), description=localized("剧本主场景", "The script's main setting"),
                          visual_prompt=localized("安静的室内，木桌、窗户与侧面自然光，", "Quiet interior, wooden table, window and natural side light, ") + project.brief.style,
                          invariants=localized("固定室内格局、木桌与侧面光", "Consistent room layout, wooden table and side lighting")).model_dump(),
            ]}
            result = await self.text(project, prompts.discover_prompt(project, notes=notes), Discovery, mock)
            if len({a.id for a in result.assets}) != len(result.assets) or not any(a.kind == "theme" for a in result.assets):
                raise ValueError("素材必须有唯一 id 和主题参考")
            project.assets = [normalize_generated_asset(Asset(**a.model_dump()), project.brief)
                              for a in result.assets]
            valid_numbers = {e.script.number for e in project.episodes}
            for asset in project.assets:
                if not set(asset.episode_numbers) <= valid_numbers:
                    asset.episode_numbers = []  # Invalid provenance must not silently remove an asset.
            await run_io(self.save, project)
            return
        if stage in {Stage.REFERENCES, Stage.VARIANTS}:
            await self.image_stage(project, job, stage)
            return
        deferred_preflight_error = None
        reference_errors = []
        reference_recovery = False
        if stage == Stage.VIDEO and job.get("payload", {}).get("video_operation") not in {"retry", "check"}:
            payload = job.get("payload", {})
            ids = payload.get("shot_ids")
            remake_selection = project.video_remake.get("selection", {})
            authored_id = remake_selection.get("shot_id") if remake_selection.get("shot_plan") else None
            reference_recovery = payload.get("repair_rejected_references") is True
            # 全部分镜统一做技术复查；发现结构问题交回同一自动修复链，
            # Technically recheck all storyboards; route structural issues back through the same automatic
            # repair chain,
            # 不再用独立 PromptResult 改写已确认的动作和衔接。
            # without using an independent PromptResult to rewrite confirmed actions and transitions.
            job = {**job, "_quality_structural_repair": True}
            if reference_recovery:
                _, reference_errors = await self.repair_quality_video_inputs(project, job, numbers, shot_ids=ids)
                known_reference_failures = {
                    s.id for n in numbers for s in self.episode(project, n).shots
                    if self.confirmed_reference_rejection(s)}
                known_reference_records = len(project.video_reference_rejections)
            selections = [
                (self.episode(project, number), [
                    s for s in self.episode(project, number).shots
                    if not s.clip and not s.remote and (not ids or s.id in ids)])
                for number in numbers]
            try:
                await self.production_preflight(project, job, selections, strict=False)
                for episode, targets in selections:
                    stalled = self.quality_stalled_shot_ids(project, episode)
                    repairable = [s for s in targets if s.id != authored_id and s.id not in stalled
                                  and not s.preflight.get("reference_block")]
                    if (any(s.preflight.get("status") == "blocked" for s in repairable)
                            and episode.script.number not in job.get("_quality_batch_done", [])):
                        await self.optimize_episode_preflight(project, episode, job, shot_ids=[s.id for s in repairable])
            except ValueError as error:
                # New submissions stop; existing videos still receive GET-only
                # recovery. Unknown paid text results must never be retried.
                deferred_preflight_error = error
        pending = False
        video_errors = []
        stop_new_video = deferred_preflight_error is not None
        for number in numbers:
            episode = self.episode(project, number)
            await run_io(self.checkpoint, job, f"处理第 {number} 集")
            if stage == Stage.STORYBOARD:
                count = project.brief.episode_seconds // project.brief.shot_seconds
                constraints = self.settings.storyboard_video_constraints(project.brief)
                while len(episode.shots) < count:
                    start = len(episode.shots) + 1
                    storyboard_request.get().update(start=start, end=None)
                    assets = planning_assets(project, episode)
                    characters = [a for a in assets if a.kind == "character"]
                    mock_assets = characters[:constraints["max_characters_per_shot"]] + [
                        a for a in assets if a.kind != "character"]
                    def mock_factory(batch_size, episode=episode, mock_assets=mock_assets, start=start):
                        return {"shots": [Shot(order=i, duration=project.brief.shot_seconds,
                            beat=localized("开篇钩子", "Opening hook") if i == 1 else localized("推进与尾钩", "Development and closing hook"),
                            visual=episode.script.synopsis[:120], camera=localized("中景，缓慢推进", "Medium shot, slow push-in"),
                            narration=localized("故事从这里开始", "Our story begins.") if project.brief.voiceover else "",
                            speech_plan=[{"text": localized("故事从这里开始", "Our story begins."), "speaker": "narrator", "start": 0,
                                          "end": project.brief.shot_seconds, "source": "voiceover", "delivery": "narration"}]
                                        if project.brief.voiceover else [],
                            sound=localized("自然环境声", "Natural ambience"), asset_ids=[a.id for a in mock_assets]).model_dump()
                            for i in range(start, start + batch_size)]}
                    result, prompt, batch_size = await self.storyboard_text(
                        project, episode, job, start, count - start + 1, notes, constraints, mock_factory)
                    storyboard_request.get()["end"] = start + batch_size - 1
                    await run_io(self.checkpoint, job, f"第 {number} 集分镜 {start}–{start + batch_size - 1}")
                    result = await self.ensure_storyboard_plan(
                        project, episode, job, result, prompt, start, batch_size)
                    if {s.id for s in result.shots} & {s.id for s in episode.shots}:
                        raise ValueError("新分镜与已有镜头 id 重复")
                    result = await self.ensure_storyboard_capabilities(project, episode, job, result, prompt)
                    result = await self.ensure_storyboard_speech(project, episode, job, result, prompt)
                    async def publish_draft(draft, round_number, target_episode=episode):
                        if storyboard_replay_pending(project, storyboard_request.get()):
                            return
                        # 草稿单独存档，不计入完成数量、不参与确认或视频生成。
                        # Archive drafts separately; exclude them from completion counts, confirmation and video
                        # generation.
                        target_episode.storyboard_draft = {
                            "job_id": job["id"], "round": round_number,
                            "shots": [s.model_dump(include={
                                "id", "order", "duration", "beat", "visual", "camera", "start_state", "end_state", "continuity",
                                "narration", "narration_start", "audio_source", "speech_plan", "subtitle_cues", "sound", "asset_ids", "asset_variants",
                            }) for s in draft.shots],
                        }
                        await run_io(self.save, project)
                    result = await self.refine_creative(
                        project, job, f"第 {number} 集分镜 {start}–{start + batch_size - 1}",
                        prompt, result, {"script": episode.script.model_dump(),
                                        "strategy": notes,
                                        "assets": [asset_prompt_context(a, variants=True) for a in assets],
                                        "history": [s.model_dump(include={"order", "visual", "camera", "beat", "start_state", "end_state", "continuity"})
                                                    for s in episode.shots[-12:]]},
                        on_draft=publish_draft)
                    result = await self.ensure_storyboard_plan(
                        project, episode, job, result, prompt, start, batch_size)
                    if {s.id for s in result.shots} & {s.id for s in episode.shots}:
                        raise ValueError("新分镜与已有镜头 id 重复")
                    result = await self.ensure_storyboard_capabilities(project, episode, job, result, prompt)
                    result = await self.ensure_storyboard_speech(project, episode, job, result, prompt)
                    if storyboard_replay_pending(project, storyboard_request.get()):
                        raise TextSubmissionUnconfirmed(STORYBOARD_REPLAY_CHANGED)
                    for shot in result.shots:
                        shot.video_prompt, shot.request, shot.remote, shot.clip, shot.voice = "", {}, {}, {}, {}
                        shot.reference_overrides = {}
                        shot.dialogue_check = {}
                        shot.narration_timing = estimate_narration(shot.narration, voice_window(shot))
                    episode.shots.extend(result.shots)
                    episode.storyboard_draft = {}
                    await run_io(self.save, project)
                slots = needed_variant_slots(project, [number])
                if slots:
                    await self.image_stage(project, {**job, "_variant_slots": slots,
                        "payload": {**job["payload"], "asset_ids": list(slots)}}, Stage.VARIANTS)
                self.validate_plan(project, episode.shots)
                self.validate_storyboard_capabilities(project, episode.shots)
                await self.prepare_storyboard_quality(project, episode, job)
            elif stage == Stage.PROMPTS:
                try:
                    self.validate_storyboard_capabilities(project, episode.shots)
                except ValueError:
                    await self.prepare_reference_capabilities(
                        project, episode, [s for s in episode.shots if not s.remote and not s.clip], job)
                for shot in episode.shots:
                    if shot.request and not shot.remote and not shot.clip:
                        await self.prepare_shot_video_model(project, shot, job)
                await self.restore_video_requests(project, episode.shots)
                if all(s.request for s in episode.shots):
                    await self.prepare_storyboard_quality(project, episode, job)
                    continue
                model_id, _ = self.settings.choose("video", project.brief)
                # 每次生成至多 20 条，已完成镜头复用文本缓存。
                # Generate at most 20 items per request; reuse text caches for completed shots.
                remaining = [s for s in episode.shots if not s.request]
                batch = episode.model_copy(update={"shots": remaining[:20]})
                await run_io(self.checkpoint, job,
                             f"第 {number} 集视频提示词：处理镜头 "
                             + "、".join(str(s.order) for s in batch.shots))
                mock = {"prompts": [{"shot_id": s.id, "prompt": f"{s.visual}，{s.camera}，{project.brief.style}"}
                                    for s in batch.shots]}
                result = await self.text(project, prompts.execution_prompt(project, batch, episode), prompts.PromptResult, mock)
                if len(result.prompts) != len(batch.shots) or {p.shot_id for p in result.prompts} != {s.id for s in batch.shots}:
                    raise ValueError("视频提示词与分镜不一一对应")
                durations = {s.id: s.duration for s in batch.shots}
                if any(p.duration is not None and p.duration != durations[p.shot_id] for p in result.prompts):
                    raise ValueError("提示词返回的时长与已确认分镜不一致，请修订提示词，保留原分镜")
                by_id = {p.shot_id: p.prompt for p in result.prompts}
                for shot in batch.shots:
                    shot_model_id, _ = self.choose_shot_video_model(project, shot, model_id)
                    if shot_model_id != model_id:
                        await run_io(self.checkpoint, job, f"第 {number} 集镜头 {shot.order}："
                                     f"多人参考自动适配 {model_id} → {shot_model_id}，单价不增加")
                    shot.video_prompt = by_id[shot.id]
                    shot.request = await self.build_shot_video(project, shot, model_id=shot_model_id)
                    shot.request["_model_id"] = shot_model_id
                await run_io(self.save, project)
                if len(remaining) > 20:
                    pending = True
                else:
                    await self.prepare_storyboard_quality(project, episode, job)
            elif stage in {Stage.VIDEO, Stage.VOICE}:
                pilots = (first_takes(project, episode.shots)
                    if stage == Stage.VIDEO and job.get("_automatic") and not project.video_remake
                    and not job.get("payload", {}).get("shot_ids") and not deferred_preflight_error
                    else {})
                pilot_ids = {s.id for s in pilots.values()}
                ordered = [*pilots.values(), *(s for s in episode.shots if s.id not in pilot_ids)]
                for shot in ordered:
                    if stage == Stage.VIDEO and job.get("payload", {}).get("shot_ids") \
                            and shot.id not in job["payload"]["shot_ids"]:
                        continue
                    operation = "生成视频" if stage == Stage.VIDEO else "生成配音"
                    await run_io(self.checkpoint, job, f"第 {number} 集镜头 {shot.order}：{operation}")
                    if stage == Stage.VIDEO:
                        payload = job.get("payload", {})
                        video_operation = payload.get("video_operation")
                        if stop_new_video and not shot.remote and not shot.clip:
                            # A known local failure must not hold already checked shots
                            # hostage. Unknown paid text still stops all new submissions.
                            checked = (shot.request and shot.preflight.get("status") == "passed"
                                       and shot.preflight.get("structural_review")
                                       and shot.preflight.get("structural_review_version")
                                       == self.QUALITY_STRUCTURAL_REVIEW_VERSION
                                       and shot.preflight.get("fingerprint")
                                       == self.preflight_fingerprint(project, episode, shot))
                            if isinstance(deferred_preflight_error, TextSubmissionUnconfirmed) or not checked:
                                continue
                        if video_operation in {None, "generate"} and not shot.clip and not shot.remote \
                                and shot.preflight.get("status") == "blocked":
                            continue
                        if video_operation == "retry":
                            try:
                                await self.execute_video_retry(project, shot, job)
                            except Pending:
                                pending = True
                            continue
                        if video_operation == "check":
                            if not shot.clip and not shot.remote.get("task_id"):
                                if shot.remote.get("status") != "submitting":
                                    raise ValueError("镜头提交状态已改变，请重新查看进度")
                                shot.remote.update(task_id=payload["task_id"], status="submitted")
                                await run_io(self.save, project)
                            try:
                                await self.video(project, shot, check_only=True)
                            except Pending:
                                await run_io(self.checkpoint, job, "镜头仍在生成，稍后可再次查看最新进度")
                            continue
                        if video_operation in {None, "generate"} and shot.remote.get("poll_issue"):
                            continue
                        challenge = take_challenge(project, shot) if pilots else ""
                        pilot = pilots.get(challenge)
                        verify_take = False
                        if (pilot and shot.id != pilot.id and not shot.remote and not shot.clip
                                and pilot.remote.get("status") == "submitted" and not pilot.clip
                                and not pilot.remote.get("poll_issue")):
                            # A submitted pilot is polled through the existing job. Other shot types
                            # and all previously submitted tasks can still run in this pass.
                            pending = True
                            continue
                        # Follow up once on an already planned cut. Never rerender a clip or
                        # edit the script to test the lesson. Ignore stale hints on job replay.
                        hint = None
                        if pilot and shot is not pilot and shot.continuity == "cut" and (
                                adjustment := take_adjustment(pilot, challenge)):
                            source = {"shot_id": pilot.id, "file": pilot.clip["file"], "adjustment": adjustment}
                            checked = next((s for s in ordered if s.remote.get("take_hint") == source
                                            and s.remote.get("status") not in {"failed", "submitting"}
                                            and not s.remote.get("poll_issue")), None)
                            if (checked and checked is not shot and not checked.clip and not shot.remote
                                    and not shot.clip):
                                pending = True
                                continue
                            verify_take = checked is shot or not checked and not shot.remote and not shot.clip
                            if not shot.remote and not shot.clip and (not checked or
                                    checked.clip.get("first_take_review", {}).get("status") == "sampled"):
                                hint = source
                        try:
                            await self.video(project, shot, **({"take_hint": hint} if hint else {}))
                            if (shot is pilot or verify_take and shot.remote.get("take_hint")) and shot.clip.get("file") and "first_take_review" not in shot.clip:
                                target = motion_target(project, shot) if challenge == "motion" else None
                                samples = [{"id": f"take_{i}", "time": round(shot.duration * f, 3)}
                                           for i, f in enumerate((.05, .25, .5, .75, .95))]
                                if target:
                                    samples.insert(0, {"id": "target", "role": "master", "time": None})
                                review = await self.review_visual_media(project, shot.clip, samples, {
                                    "kind": "first_take", "beat": shot.beat, "visual": shot.visual, "camera": shot.camera,
                                    "start_state": shot.start_state, "end_state": shot.end_state,
                                    "adjustment_rule": "仅对实际视频抽帧的明确问题标注可复用调整：关键部位被裁切为 keep_action_visible，"
                                        "形变仅换姿势为 show_intermediate_motion，群像互相遮挡为 separate_figures。"
                                        "其他或无法确认填 none，不改变分镜、台词或人物身份。",
                                    "cast": [self.asset(project, member).name for a in project.assets
                                             if a.id in shot.asset_ids for member in a.cast],
                                    "focus": ("根据时间顺序说明中间动作、结构变化和终态兑现；无法判断则标为 uncertain。"
                                              if challenge == "motion" else "核对同框人数、身份与共同动作。")},
                                    comparison=target.reference if target else None)
                                shot.clip["first_take_review"] = review
                                await run_io(self.save, project)
                                await run_io(self.checkpoint, job, f"第 {number} 集镜头 {shot.order} 试拍："
                                             + review.get("reason", "已保存画面依据"))
                        except Pending:
                            pending = True
                        except Exception as error:
                            if shot.remote.get("status") not in {"failed", "submitting"} \
                                    and not shot.remote.get("poll_issue") \
                                    and "参考图仍是已拒绝版本" not in str(error):
                                raise
                            if not shot.remote:
                                # An earlier shot in this batch can add a rejection
                                # after preflight. Resolve it or record its exact slots.
                                if not await self.check_preflight_references(project, episode, [shot], job):
                                    if shot.preflight.get("status") == "passed":
                                        raise  # No reference changed; do not requeue unchanged input.
                                    pending = True
                                    continue
                            if not (job.get("_automatic") and shot.remote.get("poll_issue")):
                                video_errors.append(error)
                            stop_new_video = stop_new_video or shot.remote.get("status") == "submitting"
                            await run_io(self.checkpoint, job,
                                         f"第 {number} 集镜头 {shot.order} 待处理，继续保存其他镜头："
                                         + self.failure_message(project, error, shot_id=shot.id, stage="video"))
                    elif needs_voice(shot, project.brief):
                        if job.get("_automatic") and not self.voice_actionable(project, shot):
                            continue
                        try:
                            await self.prepare_voice_timing(project, shot)
                        except Exception as error:
                            message = self.failure_message(project, error, shot_id=shot.id, stage="voice")
                            shot.narration_timing["audio_issue"] = {
                                "fingerprint": self.voice_fingerprint(project, shot), "message": message}
                            await run_io(self.save, project)
                            await run_io(self.checkpoint, job,
                                         f"第 {number} 集镜头 {shot.order} 配音待局部优化，继续其他镜头：{message}")
                            continue
                        shot.narration_timing.pop("audio_issue", None)
                        if shot.voice.get("duration_status") == "over":
                            await run_io(self.checkpoint, job,
                                f"镜头 {shot.order} 配音实测 {shot.voice['seconds']:.2f} 秒，"
                                f"超过镜头 {shot.duration} 秒；请缩短旁白或调整镜头安排")
            elif stage == Stage.EDIT:
                if not episode.output or episode.output.get("reexport_required") or (job.get("payload", {}).get("reexport")
                                          and episode.output.get("export_job_id") != job["id"]):
                    await run_io(self.checkpoint, job, f"第 {number} 集：正在合成音视频与导出字幕")
                    issues = []
                    ambience = {}
                    try:
                        if episode.postproduction:
                            await self.render_episode_edit(project, episode, episode.postproduction, job)
                            await run_io(self.checkpoint, job, f"第 {number} 集：编辑后的声音与字幕已导出", stage)
                            continue
                        issues = await self.prepare_export_audio(project, episode)
                        if any(issue["blocking"] for issue in issues):
                            raise ValueError("本集配音待局部优化；其他集继续制作")
                        draft = episode.model_copy(deep=True)
                        for issue in issues:
                            if issue["kind"] == "subtitle":
                                next(s for s in draft.shots if s.id == issue["shot_id"]).clip["subtitle_review"] = True
                        brief = project.brief.model_copy(deep=True)
                        try:
                            texts = await self.subtitle_texts(project, episode)
                        except Exception as error:
                            message = self.failure_message(project, error, episode_number=number, stage="subtitle_translation")
                            issues.append({"kind": "subtitle_translation", "message": message, "blocking": False})
                            # 翻译失败仍合成预览；不把原文伪装成已翻译的字幕。
                            # Compose previews even if translation fails; never present original text as translated subtitles.
                            brief.delivery.subtitles = "none"
                            texts = {}
                        result = await self.media.edit(draft, brief, texts)
                        # Archive the completed export before optional paid review/cancellation.
                        if episode.output.get("file") and not any(
                                v.get("file") == episode.output["file"] for v in episode.output_history):
                            episode.output_history.append(dict(episode.output))
                        episode.output = result
                        episode.output.update(quality_status="review" if issues else "ready", quality_issues=issues)
                        await run_io(self.save, project)
                        issues.extend(await self.review_output_media(project, episode, result))
                        for s in episode.shots:
                            for check in s.clip.get("first_take_review", {}).get("checks", []):
                                if check["status"] == "issue":
                                    issues.append({"kind": "visual", "blocking": False, "shot_id": s.id,
                                                   "order": s.order, "message": check["evidence"]})
                                    break
                        ambience = result.get("ambient_repair", {})
                        if ambience.get("status") == "review":
                            ranges = "、".join(f"{gap['start']:.1f}–{gap['end']:.1f} 秒"
                                               for gap in ambience["ranges"])
                            issues.append({"kind": "ambient_audio", "blocking": False,
                                           "message": (f"自动补底声未通过复测（{ranges}）" if ranges else
                                                       "未能完成成片的长静音检查")
                                           + "。已保留原混音，可在「编辑成片」中试听并按需添加环境音。"})
                        episode.output.update(quality_status="review" if issues else "ready", quality_issues=issues)
                        if job.get("payload", {}).get("reexport"):
                            episode.output["export_job_id"] = job["id"]
                        episode.preflight.pop("export_issue", None)
                    except Exception as error:
                        message = self.failure_message(project, error, episode_number=number, stage="edit")
                        episode.preflight["export_issue"] = {
                            "fingerprint": self.export_fingerprint(project, episode),
                            "message": message, "issues": issues}
                        await run_io(self.checkpoint, job, f"第 {number} 集合成待处理，继续其他集：{message}")
                    await run_io(self.save, project)
                    if not episode.preflight.get("export_issue"):
                        message = (f"第 {number} 集：成片预览已导出，请查看画面、声音与字幕的优化提示" if issues
                                   else f"第 {number} 集：成片已导出，可播放或下载")
                        if ambience.get("status") == "filled":
                            message += f"；已为 {len(ambience['ranges'])} 处长静音补底声并复测"
                        await run_io(self.checkpoint, job, message, stage)
        if pending:
            raise Pending("部分镜头生成中")
        if isinstance(deferred_preflight_error, TextSubmissionUnconfirmed):
            raise deferred_preflight_error
        if (reference_recovery and not deferred_preflight_error
                and not any(isinstance(error, TextSubmissionUnconfirmed) for error in reference_errors) and (
                len(project.video_reference_rejections) != known_reference_records
                or any(s.id not in known_reference_failures and self.confirmed_reference_rejection(s)
                       for n in numbers for s in self.episode(project, n).shots))):
            changed, errors = await self.repair_quality_video_inputs(project, job, numbers, shot_ids=ids)
            if changed:
                raise Pending("已修复新发现的参考图问题，进度已保存，系统将继续制作")
            reference_errors.extend(errors)
        if reference_errors:
            raise reference_errors[0]
        if video_errors:
            raise video_errors[0]
        if deferred_preflight_error:
            raise deferred_preflight_error
        if stage == Stage.VIDEO and job.get("payload", {}).get("video_operation") in {None, "generate"}:
            self.require_quality_recovery_finished(project, job, numbers,
                                                  shot_ids=job.get("payload", {}).get("shot_ids"))
        if (stage == Stage.VIDEO and project.video_remake and not job.get("_remake_step")
                and job.get("payload", {}).get("video_operation") != "check"):
            exports = [n for n in numbers if n in project.video_remake["episode_numbers"]
                       and not self.episode(project, n).output
                       and all(s.clip for s in self.episode(project, n).shots)]
            if exports:
                # Completing a failed remake through the existing shot-retry UI also finishes the movie.
                await self.execute_video_remake(project, job, exports)
