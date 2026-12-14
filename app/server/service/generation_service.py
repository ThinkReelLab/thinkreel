# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""模型生成、费用预留与不可重复提交的断点操作。

Model generation, fee reservation and checkpoint operations preventing duplicate submissions.
"""
from app.server.service.async_io import run_io
import asyncio
import hashlib
import json
import os
import logging
from app.prompt import production as prompts
from app.prompt.loader import load
from app.model.providers.factory import create_provider as Provider
from app.domain.errors import Pending, TextSubmissionUnconfirmed
from app.utils.time import now
from app.model.call_logging import diagnostic_context, log_call, production_context
from app.utils.diagnostics import DiagnosticError, exception_details, failure_reason, safe_reason
from app.model.providers.text_output import TextOutputError, validate_text_output
from app.model.providers.text import response_sink
from app.model.providers.video_error import (
    video_error, video_error_text, confirmed_video_rejection, video_rejection_kind, rejected_reference,
    rejected_references,
)
from app.model.providers.image_error import image_error_kind
from app.model.text_tasks import current_text_task, text_task_spec, SCRIPT_REVIEW_TASKS, compatible_review_profile
from app.model.provenance import account_signature, original_image_provenance
from app.domain.narration import generated_audio
from app.domain.frame import EditLocalization, Frame, compile_frame, compile_reference_edit, compile_variant
from app.utils.public_errors import log_failure, public_error
from app.server.service.budget_service import price_snapshot, settle
from app.server.service.storyboard_recovery_service import (
    STORYBOARD_REPLAY_CHANGED, storyboard_failure_message, storyboard_replay_pending,
    storyboard_request, storyboard_retry_archive,
)


logger = logging.getLogger(__name__)


class GenerationOperations:
    @staticmethod
    def retain_normalized_receipt(project, key, schema):
        """Archive the exact response before replacing it with a normalized result."""
        if schema.__name__ not in {"ScriptOptions", "VisualReview", "CastReview"}:
            return
        cache = project.text_cache[key]
        if cache["status"] not in {"invalid", "received"}:
            return
        saved = cache["result"]
        try:
            schema.model_validate_json(saved["output"])
        except ValueError:
            receipt_key = "receipt:" + key
            project.text_cache.setdefault(receipt_key, {
                "status": "superseded", "schema": schema.__name__, "model": cache["model"],
                "original_key": key, "reason": ("local_options_normalization" if schema.__name__ == "ScriptOptions"
                                                else "local_visual_normalization"),
                "result": dict(saved), "usage": cache.get("usage", {})})
            cache["original_response_key"] = receipt_key

    async def cached_text_result(self, project, key, schema):
        """恢复已收完整响应，只做本地解析与结算，不发请求。"""
        cache = project.text_cache[key]
        if cache["status"] == "submitting":
            raise TextSubmissionUnconfirmed("文本调用结果待核实，避免重复付费；核实后显式允许付费重试")
        if cache["status"] in {"invalid", "received"}:
            saved = cache["result"]
            try:
                result = validate_text_output(saved["output"], schema, cache.get("usage"), saved.get("finish_reason"))
            except TextOutputError:
                if cache["status"] == "received" and schema.__name__ in {"VisualReview", "CastReview"}:
                    cache["status"] = "invalid"
                    await run_io(self.save, project)
                raise
            self.retain_normalized_receipt(project, key, schema)
            settle(project, cache.get("billing"), cache.get("usage"))
            cache.update(status="ready", result=result.model_dump())
            await run_io(self.save, project)
        else:
            result = schema.model_validate(cache["result"])
        logger.info("模型缓存命中 project_id=%s kind=text model_id=%s schema=%s",
                    project.id, cache["model"], schema.__name__)
        return result

    @staticmethod
    def unresolved_text(project, prompt, schema):
        """Find previous paid requests before switching a response contract."""
        input_keys = {hashlib.sha256((value + schema.__name__).encode()).hexdigest()
                      for value in prompts.legacy_prompt_variants(prompt, schema)}
        return any((key in input_keys or cache.get("input_key") in input_keys)
                   and cache["status"] in {"submitting", "received", "invalid"}
                   for key, cache in project.text_cache.items())

    @staticmethod
    def failure_message(project, error, **context):
        log_failure(logger, error, project_id=project.id, **context)
        return public_error(error)

    def completed_script(self, project, prompt, schema, *, legacy_unprofiled=False):
        """阶段续跑可复用完整首稿；仅额度变化无需重新创作已完成内容。

        Stage continuation reuses complete first drafts; limit-only changes need not recreate finished
        content. Contract upgrades may explicitly reuse legacy unprofiled full revisions.
        """
        input_keys = {hashlib.sha256((value + schema.__name__).encode()).hexdigest()
                      for value in prompts.legacy_prompt_variants(prompt, schema)}
        model_id, spec = self.settings.choose("text", project.brief)
        _, profile = text_task_spec(spec, schema)
        def comparable(value):
            return {k: v for k, v in value.items() if k != "max_tokens"}
        matches = [c for k, c in project.text_cache.items()
                   if k in input_keys or c.get("input_key") in input_keys]
        review_profile = profile is not None and profile.get("task") in SCRIPT_REVIEW_TASKS
        if any(c["status"] in {"submitting", "invalid"} or review_profile and c["status"] == "received"
               for c in matches):
            return None
        for cache in reversed(matches):
            if (cache["status"] == "ready" and cache["model"] == model_id
                    and (compatible_review_profile(cache.get("profile"), profile)
                         or (cache.get("profile") is not None
                             and comparable(cache["profile"]) == comparable(profile))
                         or (legacy_unprofiled and cache.get("profile") is None))):
                logger.info("续跑复用完整剧本 project_id=%s model_id=%s", project.id, model_id)
                return schema.model_validate(cache["result"])
        return None

    def reserve(self, project, model_id, spec, units, purpose):
        with_audio = generated_audio(project.brief, spec) if spec.kind == "video" else False
        price = spec.price_for_resolution(project.brief.resolution, with_audio) if spec.kind == "video" else spec.unit_price
        amount = 0 if self.settings.mode == "mock" else round(units * price, 6)
        project.reserved_cny = round(project.reserved_cny + amount, 6)
        project.ledger.append({"at": now(), "model": model_id, "purpose": purpose,
                               "units": units, "reserved_cny": amount, "mock": self.settings.mode == "mock"})
        return {"entry_index": len(project.ledger) - 1,
                **price_snapshot(spec, project.brief.resolution, with_audio)}

    async def text(self, project, prompt, schema, mock_value, *, model_code=None, images=None,
                   retry_invalid_media_with_model=False):
        storyboard = storyboard_request.get()
        if not images and storyboard_replay_pending(project, storyboard):
            # Replay only the exact pre-directing request already authorized.
            key = storyboard["recovery"]["input_key"]
            if saved := project.text_cache.get(key):
                for earlier in prompts.legacy_prompt_variants(prompt, schema):
                    if hashlib.sha256((earlier + schema.__name__).encode()).hexdigest() == saved.get("input_key", key):
                        prompt = earlier
                        break
        media_scope = None
        if images:
            brief = project.brief.model_copy(deep=True)
            if model_code is not None:
                brief.model_overrides["text"] = model_code
            vision_id, vision_spec = self.settings.choose("text", brief)
            media_scope = hashlib.sha256(json.dumps({
                "prompt": prompt, "schema": schema.__name__,
                "images": [hashlib.sha256(image.encode()).hexdigest() for image in images]},
                sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            unresolved = next((key for key, cache in project.text_cache.items()
                               if cache.get("media_scope") == media_scope
                               and (cache["status"] in {"submitting", "received"}
                                    or cache["status"] == "invalid" and (
                                        not retry_invalid_media_with_model or cache["model"] == vision_id))), None)
            if unresolved:
                return await self.cached_text_result(project, unresolved, schema)
            # Media and model identity belong to the paid request identity. Never reuse
            # a text-only verdict, or submit an unknown media request twice.
            if not vision_spec.supports_vision:
                raise ValueError("当前文本模型未配置图片输入能力")
            identity = json.dumps({
                "model_id": vision_id, "spec": vision_spec.model_dump(mode="json"),
                "images": [hashlib.sha256(image.encode()).hexdigest() for image in images]},
                sort_keys=True, ensure_ascii=False)
            prompt += "\n媒体请求身份：" + hashlib.sha256(identity.encode()).hexdigest()
        input_key = hashlib.sha256((prompt + schema.__name__).encode()).hexdigest()
        spec, profile = None, None
        if model_code is not None:
            brief = project.brief.model_copy(deep=True)
            brief.model_overrides["text"] = model_code
            model_id, spec = self.settings.choose("text", brief)
        if not images and (schema.__name__ in {"ScriptResult", "ScriptOptionRevisionResult", "ShotPlan"}
                           or current_text_task.get() in {"script", *SCRIPT_REVIEW_TASKS}):
            model_id, original_spec = self.settings.choose("text", project.brief)
            spec, profile = text_task_spec(original_spec, schema)
        key = (hashlib.sha256((input_key + json.dumps(profile, sort_keys=True)).encode()).hexdigest()
               if profile is not None else input_key)
        cache = project.text_cache.get(key)
        input_keys = [hashlib.sha256((value + schema.__name__).encode()).hexdigest()
                      for value in prompts.legacy_prompt_variants(prompt, schema)]
        if cache is None:
            # 推理模式或输出额度变化不允许重发结果未确认的原请求；格式恢复仍本地解析。
            # Changes in reasoning mode or output limits do not permit resubmitting unresolved requests;
            # recover formats by local parsing.
            uncertain = next(((k, c) for k, c in project.text_cache.items()
                              if (k in input_keys or c.get("input_key") in input_keys)
                              and c["status"] in {"submitting", "invalid", "received"}), None)
            if uncertain:
                key, cache = uncertain
            elif profile and profile.get("task") in SCRIPT_REVIEW_TASKS:
                legacy = next(((k, c) for k, c in reversed(list(project.text_cache.items()))
                               if (k in input_keys or c.get("input_key") in input_keys)
                               and c["status"] == "ready" and c["model"] == model_id
                               and compatible_review_profile(c.get("profile"), profile)), None)
                if legacy:
                    key, cache = legacy
            elif schema.__name__ == "ShotPlan":
                # Output limits do not invalidate complete storyboards; older profiles remain reusable.
                def same_storyboard_profile(previous):
                    return (previous is None or
                            {k: v for k, v in previous.items() if k != "max_tokens"} ==
                            {k: v for k, v in profile.items() if k != "max_tokens"})
                legacy = next(((k, c) for k, c in project.text_cache.items()
                               if (k in input_keys or c.get("input_key") in input_keys)
                               and c["status"] == "ready" and same_storyboard_profile(c.get("profile"))
                               and c["model"] == model_id), None)
                if legacy:
                    key, cache = legacy
        if cache is None:
            for alias in input_keys[1:]:
                alias_key = (hashlib.sha256((alias + json.dumps(profile, sort_keys=True)).encode()).hexdigest()
                             if profile is not None else alias)
                if alias_key in project.text_cache:
                    key, cache = alias_key, project.text_cache[alias_key]
                    break
        if storyboard_replay_pending(project, storyboard):
            if cache and key == storyboard["recovery"]["input_key"]:
                if spec is None:
                    model_id, spec = self.settings.choose("text", project.brief)
                if (cache["status"] != "submitting" or cache["model"] != model_id
                        or cache.get("profile") != profile or cache.get("input_key", input_key) != input_key):
                    raise TextSubmissionUnconfirmed(STORYBOARD_REPLAY_CHANGED)
                project.text_cache[storyboard_retry_archive(storyboard)] = {
                    **cache, "status": "superseded", "previous_status": "submitting",
                    "original_key": key, "retry_authorized_at": now(), "retry_job_id": storyboard["job_id"]}
                del project.text_cache[key]
                cache = None
            elif not cache or cache.get("status") == "submitting":
                # Earlier steps can be read from disk, but the authorization is for
                # this exact request. Do not silently submit a different prompt.
                raise TextSubmissionUnconfirmed(STORYBOARD_REPLAY_CHANGED)
        if cache:
            if storyboard and "start" in storyboard and cache.get("status") == "submitting":
                if not cache.get("storyboard_scope"):
                    cache["storyboard_scope"] = {k: v for k, v in storyboard.items() if k != "recovery"}
                    await run_io(self.save, project)
                status = cache.get("failure", {}).get("http_status")
                raise TextSubmissionUnconfirmed(storyboard_failure_message(status))
            return await self.cached_text_result(project, key, schema)
        if spec is None:
            model_id, spec = self.settings.choose("text", project.brief)
        # UTF-8 bytes provide a conservative input-token allowance, including the actual
        # system instruction, schema and message overhead; output already uses token units.
        input_bytes = len((load("production/structured_output.md") + prompt +
                           json.dumps(schema.model_json_schema(), ensure_ascii=False)).encode("utf-8")) + 256
        # Conservatively reserve image input from transmitted data, then settle actual usage.
        input_bytes += sum(len(image) for image in (images or []))
        billing = self.reserve(project, model_id, spec, (input_bytes + spec.max_tokens) / 1_000_000,
                               "text:" + schema.__name__)
        metadata = {"input_key": input_key, "profile": profile} if profile is not None else {}
        if media_scope:
            metadata["media_scope"] = media_scope
        metadata["billing"] = billing
        metadata.update(schema=schema.__name__, submitted_at=now())
        if storyboard and "start" in storyboard:
            metadata["storyboard_scope"] = {k: v for k, v in storyboard.items() if k != "recovery"}
        if (schema.__name__ != "ScriptOptionRevisionResult" and (schema.__name__ == "ScriptOptions"
             or profile and profile.get("task") in {"script", "script_options", *SCRIPT_REVIEW_TASKS})
                and (project.script_draft.get("candidates")
                     or project.script_draft.get("operation") in {"options", "expand"})):
            from copy import deepcopy
            metadata["scope"] = {"operation": "script",
                                 "episode_number": project.script_draft.get("episode_number"),
                                 "job_id": production_context.get().get("job_id", project.script_draft.get("job_id"))}
            metadata["script_checkpoint"] = deepcopy(project.script_draft)
        if schema.__name__ == "NarrationRevision":
            owners = [(e.script.number, s.id) for e in project.episodes for s in e.shots
                      if s.narration_timing.get("automatic_repair", {}).get("pending_input_key") == input_key]
            if len(owners) == 1:
                metadata["scope"] = {"episode_number": owners[0][0], "shot_id": owners[0][1]}
        elif schema.__name__ in {"StoryboardVisualRepair", "QualityVerification"}:
            state_name = "quality_verification" if schema.__name__ == "QualityVerification" else "quality_optimization"
            owners = [e for e in project.episodes if
                      e.storyboard_draft.get(state_name, {}).get("pending_input_key") == input_key]
            if len(owners) == 1:
                metadata["scope"] = {"episode_number": owners[0].script.number,
                                    "shot_ids": owners[0].storyboard_draft[state_name].get("pending_shot_ids", [])}
        project.text_cache[key] = {"status": "submitting", "model": model_id, **metadata}
        await run_io(self.save, project)
        log_call("任务模式", spec, mode=self.settings.mode, project_id=project.id, model_id=model_id,
                 schema=schema.__name__, text_task=profile["task"] if profile else "default",
                 thinking=spec.thinking, max_tokens=spec.max_tokens)
        if self.settings.mode == "mock":
            result, usage = schema.model_validate(mock_value), {}
            log_call("模拟返回", spec, mode="mock", project_id=project.id, model_id=model_id,
                     schema=schema.__name__, output_chars=len(result.model_dump_json()))
        else:
            async def receive(output, usage, finish_reason):
                settle(project, billing, usage)
                project.text_cache[key] = {
                    "status": "received", "model": model_id, "usage": usage, **metadata,
                    "received_at": now(), "result": {"output": output, "finish_reason": finish_reason}}
                await run_io(self.save, project)
            token = response_sink.set(receive)
            try:
                instruction = ("Write all creative text, dialogue, narration and review feedback in English. "
                               "Preserve schema keys, IDs and enumerated values.\n\n"
                               if project.brief.content_language == "en" else "")
                provider = Provider(spec)
                result, usage = (await provider.text(instruction + prompt, schema, images=images)
                                 if images else await provider.text(instruction + prompt, schema))
            except TextOutputError as error:
                # 已收到的响应与无法确认的 POST 分开；改进校验后可本地重解析，无需再次付费。
                # Separate received responses from uncertain POSTs; improved validation can reparse locally
                # without paying again.
                settle(project, billing, error.usage)
                project.text_cache[key] = {
                    "status": "invalid", "model": model_id, "usage": error.usage, **metadata,
                    "result": {"output": error.output, "finish_reason": error.finish_reason}}
                await run_io(self.save, project)
                raise TextOutputError(
                    str(error) + "；模型返回已保存，修复格式后可复用，不自动重复请求",
                    error.output, error.usage, error.finish_reason) from error
            except Exception as error:
                # Preserve known receipts even if parsing/persistence fails after HTTP success.
                # Without a receipt, keep the unknown POST marker and archive bounded diagnostics.
                cache = project.text_cache[key]
                cache["failure"] = {"at": now(), **exception_details(error)}
                if metadata.get("script_checkpoint") and cache["status"] == "submitting":
                    project.script_draft.update(
                        pending_input_key=key, quality_status="needs_repair",
                        quality_message="审稿请求未返回完整结果，最后有效草稿已保留；请使用文本恢复入口。")
                try:
                    await run_io(self.save, project)
                except Exception:
                    logger.exception("文本响应存档失败 project_id=%s input_key=%s", project.id, key)
                if (metadata.get("storyboard_scope") and cache["status"] == "submitting"
                        and cache["failure"].get("http_status") in {502, 503, 504, 522, 523, 524}):
                    raise TextSubmissionUnconfirmed(storyboard_failure_message(cache["failure"]["http_status"])) from error
                raise
            finally:
                response_sink.reset(token)
        settle(project, billing, usage)
        self.retain_normalized_receipt(project, key, schema)
        receipt_key = project.text_cache[key].get("original_response_key")
        project.text_cache[key] = {"status": "ready", "model": model_id,
                                   "result": result.model_dump(), "usage": usage, **metadata,
                                   **({"original_response_key": receipt_key} if receipt_key else {})}
        await run_io(self.save, project)
        return result

    async def source(self, project, job):
        text = project.brief.source
        # 逐层压缩长文，每块结果缓存，续跑不重复支付文本请求。
        # Compress long text in layers and cache each chunk's result so continuation does not repay text
        # requests.
        while len(text) > 12000:
            summaries = []
            for index in range(0, len(text), 10000):
                await run_io(self.checkpoint, job, f"整理长文 {index // 10000 + 1}")
                chunk = text[index:index + 10000]
                result = await self.text(project,
                    prompts.render("production/summary.md", source=chunk),
                    prompts.Summary, {"summary": chunk[:500], "facts": [], "characters": [], "timeline": []})
                summary = result.model_dump_json()
                if len(summary) > 2000:
                    raise ValueError("长文摘要过长，无法稳定压缩")
                summaries.append(summary)
            reduced = "\n".join(summaries)
            if len(reduced) >= len(text):
                raise ValueError("长文摘要未有效压缩")
            text = reduced
        return text

    async def image(self, project, record, prompt, purpose, references=None, state_lock=None):
        # 同一批图片共享锁；预算、产物与修订一起保存，请求和下载在锁外并行。
        # Image batches share a lock; save budget, artifacts and revisions together while requests and
        # downloads run concurrently outside it.
        lock = state_lock if state_lock is not None else asyncio.Lock()
        submit = False
        async with lock:
            if record.get("status") == "ready":
                logger.info("模型缓存命中 project_id=%s kind=image purpose=%s", project.id, purpose)
                return
            if record.get("status") == "submitting":
                raise ValueError("图片提交结果待核实；核实后显式允许付费重试或导入已有素材")
            if record.get("status") == "failed":
                raise ValueError("参考图片被供应商拒绝；请先修改对应素材描述或导入参考图片，再继续制作")
            if not record.get("url"):
                model_id, spec = self.settings.choose("image", project.brief)
                contract = record.get("reference_contract", {})
                if contract.get("cast"):
                    if self.settings.mode != "mock" and (spec.provider != "seedream" or not references):
                        raise ValueError("群像缺少完整的角色原图对照板，尚未提交供应商")
                elif correction := contract.get("visual_correction"):
                    from app.server.service.reference_visual_repair import visual_correction_prompt
                    if correction.get("source") and (spec.provider != "seedream"
                                                     or not spec.max_reference_images or not references):
                        raise ValueError("自动修图缺少原图，尚未提交供应商")
                    if prompt != visual_correction_prompt(correction, spec.max_prompt_chars):
                        raise ValueError("自动修图请求与已保存的修复要求不一致")
                elif contract.get("variant_master"):
                    from app.server.service.reference_prompt_service import compile_master_variant
                    if self.settings.mode != "mock" and not references:
                        raise ValueError("变体缺少主参考图，尚未提交供应商")
                    if prompt != compile_master_variant(contract["variation"], spec.max_prompt_chars,
                                                        identity_lock=contract.get("variant_identity_lock", False)):
                        raise ValueError("变体提示与已校验的参考图取景要求不一致")
                elif contract.get("frame"):
                    frame = Frame.model_validate(contract["frame"])
                    variation = contract.get("variation", "")
                    silhouette = (contract.get("form") or {}).get("silhouette", "")
                    if contract.get("local_edit_source"):
                        if spec.provider != "seedream" or not spec.max_reference_images or not references:
                            raise ValueError("局部改图缺少所选图片模型可用的原图，尚未提交供应商")
                        localization = EditLocalization(region=contract.get("local_edit_box"),
                                                        regions=contract.get("local_edit_regions") or [])
                        expected = compile_reference_edit(frame, spec.max_prompt_chars, masked=bool(localization.boxes()))
                    elif contract.get("variant_framing"):
                        expected, _ = compile_variant(frame, spec.max_prompt_chars, variation,
                                                      revision_feedback=contract.get("revision_feedback", ""),
                                                      silhouette=silhouette)
                    else:
                        expected, _ = compile_frame(frame, spec.max_prompt_chars, variation,
                                                    revision_feedback=contract.get("revision_feedback", ""),
                                                    silhouette=silhouette)
                    if prompt != expected:
                        raise ValueError("图片请求与已校验画面计划不一致，尚未提交供应商")
                if len(prompt) > spec.max_prompt_chars:
                    raise ValueError("图片提示词超过模型限制，请缩短素材描述")
                self.reserve(project, model_id, spec, 1, purpose)
                record.update(status="submitting", model=model_id, prompt=prompt)
                await run_io(self.save, project)
                if self.settings.mode == "mock":
                    record.update(status="ready", mock=True, prompt=prompt)
                    await run_io(self.save, project)
                    log_call("模拟返回", spec, mode="mock", project_id=project.id, model_id=model_id,
                             purpose=purpose, image_count=0)
                    return
                submit = True
        if submit:
            try:
                ratio = (record.get("reference_contract") or {}).get("cast_ratio") or project.brief.ratio
                url = await Provider(spec).image(prompt, ratio, references=references,
                                                 image_size=project.brief.image_size)
            except Exception as error:
                fields = getattr(error, "diagnostic_fields", {})
                identifier = log_failure(logger, error, project_id=project.id, image_purpose=purpose,
                                         model_id=model_id, provider=spec.provider)
                error_kind = image_error_kind(fields)
                rejected = error_kind == "content_rejected"
                async with lock:
                    record.update(status="failed" if rejected else "submitting", error={
                        "kind": error_kind,
                        "message": public_error("OutputImageSensitiveContentDetected") if rejected else public_error(error),
                        "error_id": identifier, "http_status": fields.get("http_status"),
                        "code": safe_reason(fields.get("error_code", "")),
                        "request_id": safe_reason(fields.get("supplier_request_id", "")),
                        "purpose": purpose,
                    })
                    await run_io(self.save, project)
                raise
            async with lock:
                record.update(url=url, status="generated", provenance=original_image_provenance(spec, references))
                record["provenance"]["original_url"] = url
                await run_io(self.save, project)
        downloaded = await self.media.download(record["url"], ".png")
        async with lock:
            record.update(downloaded, status="ready", prompt=prompt)
            if record.get("provenance"):
                record["provenance"]["original_sha256"] = record.get("sha256")
            await run_io(self.save, project)
        logger.info("模型素材就绪 project_id=%s kind=image purpose=%s", project.id, purpose)

    async def video(self, project, shot, *, check_only=False, take_hint=None):
        number = next((e.script.number for e in project.episodes if any(s.id == shot.id for s in e.shots)), None)
        with diagnostic_context(project_id=project.id, episode_number=number, stage="video",
                                shot_id=shot.id, shot_order=shot.order):
            try:
                return await self._video(project, shot, check_only=check_only, take_hint=take_hint)
            except DiagnosticError as error:
                model_id = shot.request.get("_model_id")
                spec = self.settings.models.get(model_id)
                context = dict(episode_number=number, shot_id=shot.id, shot_order=shot.order, stage="video",
                               model_id=model_id, provider=spec.provider if spec else None,
                               model=spec.model if spec else None, task_id=shot.remote.get("task_id"))
                for key, value in context.items():
                    error.diagnostic_fields.setdefault(key, value)
                raise

    async def _video(self, project, shot, *, check_only=False, take_hint=None):
        if shot.clip:
            await self.audit_native_dialogue(project, shot)
            logger.info("模型缓存命中 project_id=%s kind=video shot_id=%s", project.id, shot.id)
            return
        if not shot.remote and not check_only:
            await self.prepare_shot_video_model(project, shot, None)
        model_id = shot.remote.get("model_id") or shot.request["_model_id"]
        spec = self.settings.models[model_id]
        if not shot.remote and shot.request["model"] != spec.model:
            raise ValueError("模型配置已变更，请恢复原配置后续跑")
        if check_only and not shot.remote.get("task_id"):
            raise ValueError("请先补录供应商任务编号")
        if not shot.remote and not check_only:
            self.require_video_preflight(project, shot)
        if self.settings.mode == "mock" and not check_only:
            shot.clip = await self.media.mock_clip(shot.duration, project.brief.ratio)
            shot.clip["mock"] = True
            await run_io(self.save, project)
            await self.audit_native_dialogue(project, shot)
            log_call("模拟返回", spec, mode="mock", project_id=project.id,
                     model_id=model_id, shot_id=shot.id)
            return
        if not shot.remote:
            if check_only:
                raise ValueError("核实任务不能提交新视频")
            if not os.getenv(spec.key_env) or spec.unit_price <= 0:
                raise ValueError("视频模型未配置密钥或价格")
            inflight = sum(1 for e in project.episodes for s in e.shots
                           if s.remote.get("status") == "submitted")
            if inflight >= self.settings.max_inflight_videos:
                raise Pending("已达到视频并发上限，先等待已有任务完成")
            # 检查和重签均在费用预留、submitting 存档之前完成。
            # Complete checks and resigning before reserving fees or archiving submitting state.
            reference_inputs = []
            body = await self.build_shot_video(project, shot, continuity_frame=True, submission=True,
                                               reference_inputs=reference_inputs, **({"take_hint": take_hint} if take_hint else {}))
            # #region debug-point A-B:reference-inputs
            if os.getenv("THINKREEL_DEBUG_VIDEO"):
                try:
                    import urllib.request
                    urllib.request.urlopen(urllib.request.Request(os.environ["THINKREEL_DEBUG_VIDEO"], data=json.dumps({"sessionId": "video-reference-rejection", "runId": os.getenv("THINKREEL_DEBUG_RUN", "pre-fix"), "hypothesisId": "A-B", "location": "generation:submission", "msg": "[DEBUG] Ordered reference inputs", "data": {"shot": shot.id, "assets": shot.asset_ids, "variants": shot.asset_variants, "types": [c.get("type") for c in body.get("content", [])]}}).encode(), headers={"Content-Type": "application/json"}), timeout=1).close()
                except Exception:
                    pass
            # #endregion
            billing = self.reserve(project, model_id, spec, shot.duration, "video:" + shot.id)
            shot.remote = {"status": "submitting", "model_id": model_id, "billing": billing,
                           "reference_inputs": reference_inputs, "account_signature": account_signature(spec)}
            if take_hint:
                shot.remote["take_hint"] = take_hint
            await run_io(self.save, project)
            try:
                task_id = await Provider(spec).video(body)
            except Exception as error:
                fields = getattr(error, "diagnostic_fields", {})
                # #region debug-point A:rejection
                if os.getenv("THINKREEL_DEBUG_VIDEO"):
                    try:
                        import urllib.request
                        urllib.request.urlopen(urllib.request.Request(os.environ["THINKREEL_DEBUG_VIDEO"], data=json.dumps({"sessionId": "video-reference-rejection", "runId": os.getenv("THINKREEL_DEBUG_RUN", "pre-fix"), "hypothesisId": "A", "location": "generation:rejection", "msg": "[DEBUG] Provider rejection", "data": {"shot": shot.id, "code": fields.get("error_code"), "message": public_error(error), "status": fields.get("http_status")}}).encode(), headers={"Content-Type": "application/json"}), timeout=1).close()
                    except Exception:
                        pass
                # #endregion
                rejected = confirmed_video_rejection(fields)
                failure = {**video_error({"code": fields.get("error_code")}),
                           "message": public_error(error)}
                if fields.get("http_status") is not None:
                    failure["http_status"] = fields["http_status"]
                kind = video_rejection_kind(fields) if rejected else None
                if kind:
                    failure["kind"] = kind
                    failure["references"] = rejected_references(fields, reference_inputs)
                    reference = rejected_reference(fields, reference_inputs)
                    if reference:
                        failure["reference"] = reference
                shot.remote.update(
                    status="failed" if rejected else "submitting",
                    submission_state="rejected" if rejected else "unknown",
                    error=failure)
                if rejected:
                    shot.remote["checked_at"] = now()
                    self.remember_video_reference_rejection(project, shot, spec)
                    if billing["rates"].get("free_failed_video"):
                        settle(project, billing, actual=0)
                await run_io(self.save, project)
                raise
            shot.remote.update(status="submitted", task_id=task_id)
            await run_io(self.save, project)
        if shot.remote["status"] == "submitting":
            raise ValueError("视频提交结果待核实；请补录供应商 task_id 后重试，或显式允许再次付费")
        if shot.remote.get("status") == "failed" and not check_only:
            raise self.video_failure_error(project, shot)
        # 下载未完成时重新查询原 task_id，获取供应商当前地址，不重复生成。
        # If download is incomplete, query the original task_id for the current provider URL without
        # regenerating.
        if shot.remote.get("task_id"):
            # #region debug-point D:poll
            if os.getenv("THINKREEL_DEBUG_VIDEO"):
                try:
                    import urllib.request
                    urllib.request.urlopen(urllib.request.Request(os.environ["THINKREEL_DEBUG_VIDEO"], data=json.dumps({"sessionId": "video-reference-rejection", "runId": os.getenv("THINKREEL_DEBUG_RUN", "pre-fix"), "hypothesisId": "D", "location": "generation:poll", "msg": "[DEBUG] Query accepted task", "data": {"shot": shot.id, "status": shot.remote.get("status")}}).encode(), headers={"Content-Type": "application/json"}), timeout=1).close()
                except Exception:
                    pass
            # #endregion
            result = await Provider(spec).poll(shot.remote["task_id"])
            shot.remote["checked_at"] = now()
            status = result.get("status")
            waiting = {"pending", "queued", "running", "processing", "submitted", "preparing", "created"}
            if not isinstance(status, str) or status not in waiting | {"succeeded", "failed", "cancelled", "expired"}:
                message = "未能确认原视频任务状态，请使用查询进度核实；已保留原 task_id"
                count = shot.remote.get("unrecognized_polls", 0) + 1
                shot.remote["unrecognized_polls"] = count
                if count >= 3:
                    shot.remote["poll_issue"] = True
                await run_io(self.save, project)
                if check_only or count >= 3:
                    raise ValueError(message)
                raise Pending("供应商暂未返回可识别状态，稍后查询原任务")
            reset_poll = "unrecognized_polls" in shot.remote
            shot.remote.pop("unrecognized_polls", None)
            shot.remote.pop("poll_issue", None)
            if status in {"failed", "cancelled", "expired"}:
                shot.remote.update(status="failed", terminal_status=status)
                shot.remote["error"] = video_error(result.get("error"))
                kind = video_rejection_kind(shot.remote["error"])
                if kind:
                    shot.remote["error"]["kind"] = kind
                    shot.remote["error"]["references"] = rejected_references(
                        shot.remote["error"], shot.remote.get("reference_inputs", []))
                    reference = rejected_reference(shot.remote["error"], shot.remote.get("reference_inputs", []))
                    if reference:
                        shot.remote["error"]["reference"] = reference
                    self.remember_video_reference_rejection(project, shot, spec)
                billing = shot.remote.get("billing")
                if billing and billing["rates"].get("free_failed_video"):
                    settle(project, billing, actual=0)
                await run_io(self.save, project)
                log_call("镜头失败", spec, level=logging.ERROR, model_id=model_id,
                         task_id=shot.remote.get("task_id"), status=status,
                         error_code=shot.remote["error"].get("code"),
                         error_message=shot.remote["error"].get("message"),
                         reason=failure_reason(shot.remote["error"]))
                raise self.video_failure_error(project, shot)
            if status != "succeeded":
                if check_only:
                    shot.remote.update(status="submitted")
                    shot.remote.pop("error", None)
                if check_only or reset_poll:
                    await run_io(self.save, project)
                raise Pending("视频生成中，稍后继续查询同一 task_id")
            shot.remote["usage"] = result.get("usage") or {}
            settle(project, shot.remote.get("billing"), shot.remote["usage"])
            shot.remote.update(status="succeeded")
            await run_io(self.save, project)
            url = result.get("content", {}).get("video_url")
            if not url:
                raise ValueError("视频任务成功但未返回视频 URL")
            shot.remote.update(status="succeeded", url=url)
            shot.remote.pop("error", None)
            await run_io(self.save, project)
        shot.clip = await self.media.download(shot.remote["url"], ".mp4")
        # Archive the paid result before optional local audio inspection.
        await run_io(self.save, project)
        if shot.clip.get("file"):
            path = await self.media.path_async(shot.clip["file"])
            if path.is_file():
                import re
                try:
                    probe = await self.media.probe(path)
                    shot.clip["has_audio"] = bool(re.search(r"Stream .*Audio:", probe))
                    if shot.request.get("generate_audio") and not shot.clip["has_audio"]:
                        shot.clip["audio_warning"] = "供应商返回的片段没有音轨；原片已保留，请补充后期音轨或确认费用后重做有声片段。"
                except (OSError, ValueError):
                    shot.clip["audio_warning"] = "片段已保存，音轨检查暂未完成，请试听原片。"
        await run_io(self.save, project)
        await self.audit_native_dialogue(project, shot)
        logger.info("模型素材就绪 project_id=%s kind=video shot_id=%s task_id=%s",
                    project.id, shot.id, shot.remote.get("task_id"))

    @staticmethod
    def video_failure_error(project, shot):
        number = next((e.script.number for e in project.episodes if any(s.id == shot.id for s in e.shots)), None)
        error = video_error(shot.remote.get("error"))
        return DiagnosticError(GenerationOperations.video_failure(project, shot),
                               episode_number=number, shot_id=shot.id, shot_order=shot.order, stage="video",
                               task_id=shot.remote.get("task_id"), status=shot.remote.get("status"),
                               error_code=error.get("code"), error_message=error.get("message"))

    @staticmethod
    def video_failure(project, shot):
        number = next((e.script.number for e in project.episodes if any(s.id == shot.id for s in e.shots)), None)
        location = f"第 {number} 集镜头 {shot.order}" if number is not None else f"镜头 {shot.order}"
        if shot.remote.get("task_id") and (shot.remote.get("error") or {}).get("kind") == "input_image_rejected":
            return f"{location}：原视频任务已终止，参考图未通过供应商检查"
        error = video_error(shot.remote.get("error"))
        code = f"（错误码 {error['code']}）" if error.get("code") else ""
        return f"{location}视频生成失败：{video_error_text(error)}{code}"

    async def voice(self, project, shot):
        episode = next(e for e in project.episodes if any(s.id == shot.id for s in e.shots))
        self.refresh_shot_voice_identity(project, episode, shot)
        if shot.voice.get("remote_audio_url") and not shot.voice.get("file"):
            if shot.voice.get("input_fingerprint") != self.voice_fingerprint(project, shot):
                raise ValueError("已生成的远程配音与当前配置不一致")
            spec = self.settings.models[shot.voice["model"]]
            artifact = await self.media.download(shot.voice["remote_audio_url"], "." + spec.audio_setting.format)
            shot.voice.update(artifact, status="generated")
            await run_io(self.save, project)
        if shot.voice.get("file"):
            fingerprint = shot.voice.get("input_fingerprint")
            if fingerprint and fingerprint != self.voice_fingerprint(project, shot):
                raise ValueError(f"镜头 {shot.order} 已有配音与当前台词或音色不一致，请重新配音")
            logger.info("模型缓存命中 project_id=%s kind=speech shot_id=%s", project.id, shot.id)
            await self.measure_voice(project, shot)
            return
        if shot.voice.get("status") == "submitting":
            raise ValueError("语音提交结果待核实；请显式允许付费重试")
        model_id, spec = self.narration_spec(project.brief, shot)
        if len(shot.narration) > spec.max_speech_chars:
            raise ValueError(f"本镜配音超过 {model_id} 的 {spec.max_speech_chars} 字符上限，请局部缩短台词")
        billing = self.reserve(project, model_id, spec, len(shot.narration) / 1000, "voice:" + shot.id)
        shot.voice = {"status": "submitting", "model": model_id,
                      "voice_id": spec.voice_id, "actual_model": spec.model,
                      "voice_name": spec.voice_names.get(spec.voice_id, spec.voice_id),
                      "input_fingerprint": self.voice_fingerprint(project, shot), "billing": billing}
        await run_io(self.save, project)
        if self.settings.mode == "mock":
            settle(project, billing, actual=0)
            voice = await self.media.mock_voice(shot.narration)
            log_call("模拟返回", spec, mode="mock", project_id=project.id,
                     model_id=model_id, shot_id=shot.id)
        else:
            data, info = await Provider(spec).speech(shot.narration, spec.voice_id)
            shot.voice["usage"] = info
            settle(project, billing, info)
            await run_io(self.save, project)
            if info.get("remote_audio_url"):
                shot.voice.update(remote_audio_url=info["remote_audio_url"], usage=info, status="generated")
                await run_io(self.save, project)
                # 供应商成功结果已存档；失败续跑只下载，不发出第二次付费请求。
                # Successful provider results are archived; recovery retries only downloads without another paid
                # request.
                await self.voice(project, shot)
                return
            path = self.media.new("." + spec.audio_setting.format)
            await run_io(path.write_bytes, data)
            voice = await run_io(self.media.artifact, path, usage=info)
        # 先保存原始音频；实测失败或停机续跑只测量，不重复合成或收费。
        # Save original audio first; after measurement failures or restarts, measure only without
        # repeating synthesis or charges.
        shot.voice.update(voice, status="generated")
        await run_io(self.save, project)
        await self.measure_voice(project, shot)
        logger.info("模型素材就绪 project_id=%s kind=speech shot_id=%s", project.id, shot.id)
