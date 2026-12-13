# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""单镜头恢复：重试先查原任务，确认终止后才同事务清除断点。

Single-shot recovery: query the original task first, then clear checkpoints transactionally only
after confirmed termination.
"""
from app.domain import Stage, uid
from app.domain.errors import Pending
from app.storage.local_store import Conflict
from app.server.service.async_io import run_io
from app.utils.time import now
from app.utils.diagnostics import DiagnosticError
import hashlib
import re
from app.model.providers.video_error import video_rejection_kind
from app.model.provenance import account_signature, original_url_available, trusted_portrait_output


REFERENCE_REPLACEMENT_REQUIRED = "参考图仍是已拒绝版本；请在镜头处理面板替换被拒绝的参考图片后继续"


class VideoRecoveryOperations:
    @staticmethod
    def reference_fingerprint(record):
        value = record.get("sha256") or record.get("file") or record.get("asset_uri") or record.get("url") or ""
        return hashlib.sha256(str(value).encode()).hexdigest()

    def reference_snapshot(self, aid, record, project, shot=None):
        index = None
        key = "continuity"
        if aid:
            asset = self.asset(project, aid)
            if record != asset.reference:
                index = next((i for i, variant in enumerate(asset.variants) if variant == record), None)
            key = aid + (":main" if index is None else f":variant:{index}")
            if shot:
                key = next((k for k, value in shot.reference_overrides.items()
                            if k.startswith(aid + ":") and value == record), key)
                if ":variant:" in key:
                    index = int(key.rsplit(":", 1)[1])
        return {"key": key, "asset_id": aid, "variant_index": index,
                "name": asset.name if aid else "上一镜尾帧",
                "fingerprint": self.reference_fingerprint(record)}

    def rejected_video_references(self, project, shot, model_id):
        """Resolve known rejected bytes to the slots of the current shot."""
        spec = self.settings.models[model_id]
        records = self.video_reference_records(project, shot, model_id)
        if shot.continuity == "continue" and spec.reference_mode == "first_frame":
            episode = next((e for e in project.episodes if any(s.id == shot.id for s in e.shots)), None)
            previous = next((s for s in episode.shots if s.order == shot.order - 1), None) if episode else None
            frame = previous.clip.get("continuity_frame") if previous else None
            if frame:
                records = [(None, frame)]
        rejected_fingerprints = set()
        for rejected in project.video_reference_rejections:
            if (rejected.get("provider"), rejected.get("model")) != (spec.provider, spec.model):
                continue
            rejected_fingerprints.update(item.get("fingerprint") for item in rejected.get("inputs", []))
        for episode in project.episodes:
            for previous in episode.shots:
                error = previous.remote.get("error") or {}
                if not isinstance(error, dict):
                    continue
                if error.get("kind") != "input_image_rejected" and video_rejection_kind(error) != "input_image_rejected":
                    continue
                previous_spec = self.settings.models.get(previous.remote.get("model_id"))
                if not previous_spec or (previous_spec.provider, previous_spec.model) != (spec.provider, spec.model):
                    continue
                reference = error.get("reference")
                rejected = error.get("references") or ([reference] if reference else previous.remote.get("reference_inputs", []))
                rejected_fingerprints.update(item.get("fingerprint") for item in rejected if isinstance(item, dict))
        return [self.reference_snapshot(aid, record, project, shot) for aid, record in records
                if self.reference_fingerprint(record) in rejected_fingerprints]

    def require_reference_replacement(self, project, shot, model_id):
        if self.rejected_video_references(project, shot, model_id):
            raise ValueError(REFERENCE_REPLACEMENT_REQUIRED)

    @staticmethod
    def confirmed_reference_rejection(shot):
        remote = shot.remote
        confirmed = (not remote.get("task_id") and remote.get("submission_state") == "rejected"
                     or remote.get("task_id") and remote.get("terminal_status") in {"failed", "cancelled", "expired"})
        return (not shot.clip and remote.get("status") == "failed"
                and confirmed
                and remote.get("checked_at") and (remote.get("error") or {}).get("kind") == "input_image_rejected")

    async def reuse_accepted_video_references(self, project, shot, model_id, rejected):
        """Reuse a successful replacement for the same original bytes and asset slot."""
        if not rejected or shot.clip or (shot.remote and not self.confirmed_reference_rejection(shot)):
            return []
        spec = self.settings.models[model_id]
        signature = account_signature(spec)
        reused = []
        for reference in rejected:
            key = reference["key"]
            if not reference.get("asset_id"):
                continue  # A continuity frame belongs to its own preceding clip.
            for episode in project.episodes:
                for donor in episode.shots:
                    remote = donor.remote
                    if (not donor.clip.get("file") or remote.get("status") != "succeeded"
                            or donor.reference_optimization.get("prompt_version") != 2
                            or donor.request.get("model") != spec.model
                            or self.settings.models.get(remote.get("model_id")) != spec):
                        continue
                    slot = donor.reference_optimization.get("slots", {}).get(key, {})
                    candidate = donor.reference_overrides.get(key, {})
                    if (slot.get("status") != "ready" or candidate.get("status") != "ready"
                            or slot.get("reference", {}).get("fingerprint") != reference["fingerprint"]):
                        continue
                    fingerprint = self.reference_fingerprint(candidate)
                    if (fingerprint == reference["fingerprint"] or not any(
                            row.get("key") == key and row.get("fingerprint") == fingerprint
                            for row in remote.get("reference_inputs", []))):
                        continue
                    if self.settings.mode == "real":
                        # Old successful tasks have no account receipt. Only their
                        # verified original portrait outputs can establish account ownership.
                        recorded = remote.get("account_signature")
                        if not signature or (recorded != signature if recorded
                                             else not trusted_portrait_output(candidate, spec)):
                            continue
                        try:
                            url = await self.video_reference_input(spec, candidate, submission=True)
                        except (OSError, ValueError):
                            continue
                        if not url or (url.startswith("https://") and not original_url_available(url)):
                            continue
                    previous = shot.reference_overrides.get(key)
                    shot.reference_overrides[key] = dict(candidate)
                    if any(row["key"] == key for row in self.rejected_video_references(project, shot, model_id)):
                        if previous is None:
                            del shot.reference_overrides[key]
                        else:
                            shot.reference_overrides[key] = previous
                        continue
                    reused.append(key)
                    break
                if key in reused:
                    break
        return reused

    def remember_video_reference_rejection(self, project, shot, spec):
        error = shot.remote.get("error") or {}
        if error.get("kind") != "input_image_rejected":
            return
        reference = error.get("reference")
        mapped = error.get("references") or ([reference] if reference else [])
        inputs = mapped or shot.remote.get("reference_inputs", [])
        if not inputs:
            return
        record = {"provider": spec.provider, "model": spec.model, "inputs": inputs,
                  "localized": bool(mapped) or len(inputs) == 1}
        if record not in project.video_reference_rejections:
            project.video_reference_rejections.append(record)

    async def replace_video_reference(self, id, number, shot_id, url, reference_key=None):
        """Import a user-selected image for the rejected slot only; never reset shared assets."""
        project = await run_io(self.project, id)
        self.editable(project)
        _, shot = self.recovery_shot(project, number, shot_id)
        error = shot.remote.get("error") or {}
        if not shot.remote:
            model_id, _ = self.choose_shot_video_model(project, shot)
            references = self.rejected_video_references(project, shot, model_id)
        elif error.get("kind") == "input_image_rejected":
            references = error.get("references") or ([error["reference"]] if error.get("reference") else
                                                     shot.remote.get("reference_inputs", []))
        else:
            references = []
        reference = next((ref for ref in references if ref.get("key") == reference_key), None) if reference_key else next(
            (ref for ref in references if ref.get("key") not in shot.reference_overrides
             or self.reference_fingerprint(shot.reference_overrides[ref["key"]]) == ref.get("fingerprint")), None)
        reference = reference or (references[0] if references and reference_key is None else None)
        if shot.clip or not reference or not reference.get("asset_id"):
            raise ValueError("此镜头没有可替换的已定位参考图")
        previous_remote = dict(shot.remote)
        previous_override = shot.reference_overrides.get(reference["key"])
        if url.startswith("asset://"):
            _, spec = self.choose_shot_video_model(project, shot)
            if spec.provider != "seedance" or not re.fullmatch(r"asset://asset-[A-Za-z0-9-]{1,150}", url):
                raise ValueError("素材下载只支持公共 HTTPS；人像资产需使用当前视频账号可用的 asset URI")
            replacement = {"asset_uri": url, "url": url}
        else:
            replacement = await self.media.download(url, ".png")
        project = await run_io(self.project, id)
        self.editable(project)
        _, shot = self.recovery_shot(project, number, shot_id)
        if (shot.remote != previous_remote or shot.clip
                or shot.reference_overrides.get(reference["key"]) != previous_override):
            raise Conflict("镜头任务已更新，请查看最新进度")
        if self.reference_fingerprint(replacement) == reference.get("fingerprint"):
            raise ValueError("参考图仍是已拒绝版本；请提供符合模型要求的不同参考图片")
        shot.reference_overrides[reference["key"]] = {**replacement, "status": "ready", "imported": True,
                                                     "reference_fingerprint": self.reference_fingerprint(replacement)}
        shot.preflight = {}
        await run_io(self.save, project)
        return {"project": project, "notice": "此镜头的参考图已替换，原图与已完成内容保留；请确认后重新提交此镜头。"}

    async def prepare_video_retry(self, project, episode, shot, job):
        """查询已确认失败后，沿用有限自动修复；合格前保留原任务。

        After querying confirms failure, use bounded automatic repairs while retaining the original task
        until validation passes.
        """
        model_id, _ = self.choose_shot_video_model(project, shot)
        self.require_reference_replacement(project, shot, model_id)
        repair_job = {**job, "_quality_structural_repair": True}
        await self.production_preflight(project, repair_job, [(episode, [shot])], strict=False)
        repair_targets = [shot]
        if shot.preflight.get("status") == "blocked":
            repair_targets = await self.optimize_episode_preflight(
                project, episode, repair_job, shot_ids=[shot.id], confirmed_failed_ids={shot.id}) or [shot]
        blocked = [s for s in repair_targets if s.preflight.get("status") == "blocked"]
        if blocked:
            state = episode.storyboard_draft.get("quality_optimization", {})
            if (state.get("status") == "paused" and state.get("job_id") == job["id"]
                    and any(s.preflight.get("technical_issues") for s in blocked)
                    and state.get("rounds", 0) < self.QUALITY_REPAIR_TOTAL_ROUNDS):
                await run_io(self.video_retry_notice, job, "repairing",
                             "原任务已确认失败，正在自动修复生成前问题；尚未重新生成或再次计费。")
                raise Pending("自动修复进度已保存，系统会继续，无需再次点击")
            await run_io(self.video_retry_notice, job, "blocked",
                         "生成前问题尚未解决，原任务已保留，本次未重新生成；请查看镜头的优化建议。")
            raise ValueError("生成前问题尚未解决，原任务已保留，本次未重新生成；请查看镜头的优化建议。"
                             + "诊断：" + "；".join(
                                 f"镜头 {s.order}：{issue}" for s in blocked
                                 for issue in s.preflight.get("issues", [])[:3]))
        self.require_video_preflight(project, shot)

    def queue_video_operation(self, project, number, shot, operation, key, **options):
        if not key or len(key) > 150:
            raise ValueError("请提供 1–150 字符的 Idempotency-Key")
        payload = {"stage": Stage.VIDEO.value, "episode_numbers": [number],
                   "shot_ids": [shot.id], "video_operation": operation, **options}
        for existing in self.jobs(project.id):
            existing_payload = {k: v for k, v in existing["payload"].items() if k != "retry_started"}
            if existing["key"] == key:
                if existing_payload != payload:
                    raise Conflict("同一幂等键不能提交不同任务")
                return existing
            if existing["status"] in {"queued", "running"} and not existing["cancel_requested"] \
                    and existing_payload == payload:
                return existing
        timestamp = now()
        job = {"id": uid(), "revision": 0, "project_id": project.id, "key": key,
               "payload": payload, "stage": Stage.VIDEO.value, "episode_numbers": [number],
               "status": "queued", "created_at": timestamp, "updated_at": timestamp,
               "cancel_requested": False, "error": "", "events": [{
                   "at": timestamp, "stage": "video",
                   "message": f"第 {number} 集镜头 {shot.order}："
                              + {"check": "查看最新进度", "generate": "生成此镜头",
                                 "optimize_reference": "自动优化被拒绝的参考图",
                                 "retry": "先查询原任务，确认失败后重新生成"}[operation]}]}
        # 只写任务，执行时才改镜头；不会使正在执行的项目快照失效。
        # Write only the task; modify shots during execution so active project snapshots remain valid.
        self.storage.save("jobs", job)
        return job

    def generate_video(self, id, number, shot_id, key):
        project = self.project(id)
        episode, shot = self.recovery_shot(project, number, shot_id)
        self.validate_single_video(project, episode, shot)
        if shot.remote.get("status") in {"failed", "submitting"}:
            raise Conflict("此镜头需要确认重新生成")
        return self.queue_video_operation(project, number, shot, "generate", key)

    def validate_single_video(self, project, episode, shot):
        """Authorize a saved shot without requiring unused assets or other video requests."""
        from app.server.service.montage_service import remake_requires_original_job

        remake = project.video_remake
        if (not shot.clip and shot.id in remake.get("shot_ids", ())
                and remake_requires_original_job(remake)):
            raise Conflict("请在任务记录继续本镜头的原重做任务。")
        number = episode.script.number
        if not project.selected_script or not episode.storyboard_approved:
            raise ValueError(f"第 {number} 集分镜尚未确认")
        previous = next((s for s in episode.shots if s.order == shot.order - 1), None)
        if shot.continuity == "continue" and previous is None:
            raise ValueError(f"镜头 {shot.order} 缺少需要承接的上一镜")
        for aid in shot.asset_ids:
            asset = self.asset(project, aid)
            if not asset.approved or asset.reference.get("status") != "ready":
                raise ValueError(f"镜头 {shot.order} 的参考素材「{asset.name}」尚未准备并确认")
            index = shot.asset_variants.get(aid)
            if index is not None and (index < 0 or index >= len(asset.variants)
                                      or asset.variants[index].get("status") != "ready"):
                raise ValueError(f"镜头 {shot.order} 的参考素材「{asset.name}」所选变体尚未准备完成")
        self.validate_plan(project, [shot], start=shot.order, count=1, previous=previous)

    def recovery_shot(self, project, number, shot_id):
        episode = self.episode(project, number)
        shot = next((s for s in episode.shots if s.id == shot_id), None)
        if shot is None:
            raise ValueError("镜头不存在")
        return episode, shot

    async def check_video(self, id, number, shot_id, task_id=None):
        project = await run_io(self.project, id)
        _, shot = self.recovery_shot(project, number, shot_id)
        if shot.clip:
            return {"project": project, "notice": "镜头已完成，可直接预览"}
        if any(j["status"] in {"queued", "running"} for j in await run_io(self.jobs, id)):
            if task_id and task_id != shot.remote.get("task_id") \
                    and (shot.remote.get("status") != "submitting" or shot.remote.get("task_id")):
                raise Conflict("已有任务编号不能替换，请查询原任务")
            target = shot.remote.get("task_id") or task_id
            if not target:
                raise ValueError("提交结果未确认，可在高级选项关联已有任务或确认重新生成")
            job = await run_io(self.queue_video_operation, project, number, shot, "check",
                               uid(), task_id=target)
            return {"project": project, "job": job,
                    "notice": "已安排查看最新进度，系统会查询已有任务并更新镜头结果。"}
        if task_id and task_id != shot.remote.get("task_id"):
            if shot.remote.get("status") != "submitting" or shot.remote.get("task_id"):
                raise Conflict("已有任务编号不能替换，请查询原任务")
            shot.remote.update(task_id=task_id, status="submitted")
            await run_io(self.save, project)
        if not shot.remote.get("task_id"):
            raise ValueError("提交结果待核实，请从供应商控制台补录任务编号")
        try:
            await self.video(project, shot, check_only=True)
            notice = "原任务已完成，片段已保存"
        except Pending:
            notice = "镜头仍在生成，稍后可再次查看最新进度"
        except DiagnosticError:
            if shot.remote.get("status") != "failed":
                raise
            notice = self.video_failure(project, shot)
        return {"project": project, "notice": notice}

    def retry_video(self, id, number, shot_id, allow_paid_retry, key, *, allow_unconfirmed_retry=False):
        if not allow_paid_retry:
            raise ValueError("请明确确认仅此镜头重新生成可能再次计费")
        if not key or len(key) > 150:
            raise ValueError("请提供 1–150 字符的 Idempotency-Key")
        payload = {"stage": Stage.VIDEO.value, "episode_numbers": [number],
                   "shot_ids": [shot_id], "allow_paid_retry": True}
        if allow_unconfirmed_retry:
            payload["allow_unconfirmed_retry"] = True
        for existing in self.jobs(id):
            if existing["key"] == key:
                comparison = {k: v for k, v in existing["payload"].items()
                              if k not in {"video_operation", "previous_remote", "retry_started"}}
                if comparison != payload:
                    raise Conflict("同一幂等键不能提交不同任务")
                return existing
        project = self.project(id)
        episode, shot = self.recovery_shot(project, number, shot_id)
        model_id, _ = self.choose_shot_video_model(project, shot)
        self.require_reference_replacement(project, shot, model_id)
        rejected = shot.remote.get("status") == "failed" and shot.remote.get("submission_state") == "rejected"
        unknown = shot.remote.get("status") == "submitting"
        if (not shot.clip and not shot.remote.get("task_id")
                and not rejected and not (unknown and allow_unconfirmed_retry)):
            raise Conflict("无法查询原任务，本次未重新生成；请先关联已有任务编号")
        self.validate_single_video(project, episode, shot)
        options = {"allow_paid_retry": True, "previous_remote": dict(shot.remote)}
        if allow_unconfirmed_retry:
            options["allow_unconfirmed_retry"] = True
        return self.queue_video_operation(project, number, shot, "retry", key, **options)

    def video_retry_notice(self, job, outcome, message, *, project=None, previous=None):
        latest = self.storage.get("jobs", job["id"])
        event = {"at": now(), "stage": "video", "message": message, "retry_outcome": outcome}
        if previous is not None:
            event["previous_remote"] = previous
        if outcome == "regenerating":
            latest["payload"]["retry_started"] = True
        latest["events"].append(event)
        if project is None:
            self.save_job(latest)
        else:
            expected = latest["revision"]
            latest.update(revision=expected + 1, updated_at=now())
            self.save(project, extra_writes=[("jobs", latest, expected)])

    async def execute_video_retry(self, project, shot, job):
        latest = await run_io(self.storage.get, "jobs", job["id"])
        started = latest["payload"].get("retry_started", False)
        resuming = started
        if not started:
            if shot.clip:
                await run_io(self.video_retry_notice, job, "completed", "原任务已完成，片段已保存，本次未重新生成。")
                return
            original = job["payload"]["previous_remote"].get("task_id")
            if not original:
                previous = job["payload"]["previous_remote"]
                rejected = previous.get("status") == "failed" and previous.get("submission_state") == "rejected"
                authorized_unknown = (previous.get("status") == "submitting"
                                      and job["payload"].get("allow_unconfirmed_retry") is True)
                if shot.remote != previous or not (rejected or authorized_unknown):
                    await run_io(self.video_retry_notice, job, "changed",
                                 "镜头任务已更新，本次未重新生成，请查看最新进度。")
                    return
                episode = next(e for e in project.episodes if any(s.id == shot.id for s in e.shots))
                await self.prepare_video_retry(project, episode, shot, job)
                shot.remote = {}
                await run_io(self.video_retry_notice, job, "regenerating",
                             "正在重新提交此镜头；已完成片段保留。",
                             project=project, previous=previous)
                started = True
            else:
                await self.execute_existing_video_retry(project, shot, job, original)
                latest = await run_io(self.storage.get, "jobs", job["id"])
                if not latest["payload"].get("retry_started"):
                    return
                started = True
        if not shot.remote and resuming:
            episode = next(e for e in project.episodes if any(s.id == shot.id for s in e.shots))
            await self.prepare_video_retry(project, episode, shot, job)
        await self.video(project, shot)
        if shot.clip:
            await run_io(self.video_retry_notice, job, "regenerated", "此镜头已重新生成并保存，已完成片段保留。")

    async def execute_existing_video_retry(self, project, shot, job, original):
        """Existing tasks are always queried before any regeneration."""
        if shot.remote.get("task_id") != original:
            await run_io(self.video_retry_notice, job, "changed", "镜头任务已更新，本次未重新生成，请查看最新进度。")
            return
        await run_io(self.checkpoint, job, "正在查询原任务，确认失败后才重新生成")
        checked_at = shot.remote.get("checked_at")
        try:
            await self.video(project, shot, check_only=True)
        except Pending:
            await run_io(self.video_retry_notice, job, "running", "原任务仍在运行，已继续等待，本次未重新生成。")
            return
        except DiagnosticError:
            # Require a terminal result confirmed by this query, not cached failure.
            if shot.remote.get("status") != "failed" or shot.remote.get("checked_at") == checked_at:
                await run_io(self.video_retry_notice, job, "unconfirmed", "未能确认原任务状态，本次未重新生成，请稍后再试。")
                return
        except Exception:
            await run_io(self.video_retry_notice, job, "unconfirmed", "查询原任务未成功，本次未重新生成，请稍后再试。")
            return
        else:
            await run_io(self.video_retry_notice, job, "completed", "原任务已完成，片段已保存，本次未重新生成。")
            return
        episode = next(e for e in project.episodes if any(s.id == shot.id for s in e.shots))
        await self.prepare_video_retry(project, episode, shot, job)
        previous = dict(shot.remote)
        shot.remote = {}
        # Persist reset with the started marker so recovery cannot clear a new task.
        await run_io(self.video_retry_notice, job, "regenerating", "原任务已确认失败，正在重新生成此镜头。",
                     project=project, previous=previous)
