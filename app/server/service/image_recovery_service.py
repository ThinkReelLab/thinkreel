# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""图片明确拒绝后的有限自动适配；未知请求不重提，成功素材不重做。

Bounded automatic adaptation after explicit image rejection; never resubmit unknown requests or
recreate successful assets.
"""
import asyncio
import json

from pydantic import Field

from app.domain.values import Schema
from app.domain.frame import Frame, compile_frame, compile_variant, expression_issues, frame_issues, normalize_frame_metadata
from app.model.providers.image_error import confirmed_image_rejection
from app.model.providers.text_output import TextOutputError
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.utils.public_errors import public_error


class ImagePromptRepair(Schema):
    prompt: str = Field(min_length=1, max_length=6000)
    # Optional only for replaying receipts from the previous response contract.
    frame: Frame | None = None


def repaired_image_prompt(project, asset, repair, limit, *, script="", require_frame=False, variant_direction="",
                          revision_feedback="", silhouette="", appearance=None, revision_focus=None):
    from app.server.service.reference_prompt_service import frame_anchor_candidates, frame_sources
    if repair.frame:
        if repair.frame.asset_id != asset.id:
            raise ValueError("参考图片修复计划对应了其他素材")
        sources = frame_sources(project, asset, script)
        frame, metadata_repairs = normalize_frame_metadata(repair.frame, sources, frame_anchor_candidates(project))
        frame.appearance_revision = appearance
        frame.revision_focus = revision_focus
        frame.revised_silhouette = None  # The active silhouette comes from the retained contract.
        frame.local_edit = None  # A rejected input edit continues without the input image.
        issues = frame_issues(frame, sources)
        if revision_focus and not variant_direction and (not frame.composition.strip() or not frame.lighting.strip()):
            issues.append("修订后的改动部位须有明确构图和照明")
        if issues:
            raise ValueError("参考图片修复画面计划有冲突：" + "；".join(issues))
        if variant_direction:
            prompt, omitted = compile_variant(frame, limit, variant_direction, revision_feedback=revision_feedback,
                                              silhouette=silhouette)
        else:
            prompt, omitted = compile_frame(frame, limit, revision_feedback=revision_feedback, silhouette=silhouette)
        return prompt, {"frame": frame.model_dump(exclude_none=True), "variation": variant_direction,
                        **({"variant_framing": True} if variant_direction else {}),
                        **({"revision_feedback": revision_feedback} if revision_feedback else {}),
                        "omitted_optional_fields": omitted, "scope": "text_contract",
                        "metadata_repairs": metadata_repairs}
    if require_frame or revision_feedback:
        raise ValueError("修复响应缺少结构化单帧计划 frame")
    revised = repair.prompt.strip()
    if expression_issues(revised) or not revised or len(revised) > limit:
        raise ValueError("旧参考图片修复表达包含多个时刻或超出模型限制，原响应已保留")
    return revised, {"scope": "legacy_expression", "status": "pending"}


class ImageRecoveryOperations:
    async def prepare_image_repair(self, project, asset, state, task, limit, *, model_code=None, script="",
                                   variant_direction="", revision_feedback="", silhouette="", appearance=None,
                                   revision_focus=None):
        request = state.get("frame_request")
        if request is None:
            request = {"task": task, "round": 1}
            state["frame_request"] = request
            await run_io(self.save, project)
        while True:
            failure = None
            try:
                repair = await self.text(project, request["task"], ImagePromptRepair,
                                         {"prompt": asset.visual_prompt + "。采用原创服装与场景。"},
                                         **({"model_code": model_code} if model_code else {}))
                current = repair.model_dump()
            except TextOutputError as error:
                failure, current = error, {"received_output": error.output[-16000:]}
            if failure is None:
                try:
                    result = repaired_image_prompt(
                        project, asset, repair, limit, script=script, variant_direction=variant_direction,
                        revision_feedback=revision_feedback,
                        silhouette=silhouette, appearance=appearance, revision_focus=revision_focus,
                        require_frame="只返回包含 prompt 与 frame 字段" in request["task"]
                        and self.settings.mode != "mock")
                except ValueError as error:
                    failure = error
            if failure is not None:
                if request["round"] >= 2:
                    request["issue"] = str(failure)
                    await run_io(self.save, project)
                    raise failure
                request = {**request, "round": 2, "task": request["task"]
                           + "\n仅修复画面契约错误，不改变题材与剧情；返回 prompt 与完整 frame："
                           + json.dumps({"issue": str(failure), "current": current}, ensure_ascii=False)}
                state["frame_request"] = request
                await run_io(self.save, project)
                continue
            state.pop("frame_request", None)
            return result

    async def image_with_recovery(self, project, job, asset, record, prompt, purpose, *,
                                  references=None, state_lock=None, repair_model_code=None):
        lock = state_lock if state_lock is not None else asyncio.Lock()
        while True:
            async with lock:
                # URL 已保存即表示返回已收到，只需恢复下载；不重复提交模型。
                # A saved URL means the response was received; recover downloads without resubmitting the model
                # request.
                if record.get("status") == "submitting" and record.get("url"):
                    record["status"] = "generated"
                    await run_io(self.save, project)
                elif record.get("status") == "submitting" and confirmed_image_rejection(record):
                    record["status"] = "failed"
                    record["error"]["kind"] = "content_rejected"
                    record["error"]["message"] = public_error("OutputImageSensitiveContentDetected")
                    await run_io(self.save, project)
                    await run_io(self.checkpoint, job, asset.name + "：已核实旧请求明确被拒绝，开始自动适配图片表达")
                recovery = record.get("auto_repair") or {}
                current_prompt = recovery.get("prompt") or record.get("prompt") or prompt
                if record.get("status") in {"failed", "adapting"} and confirmed_image_rejection(record):
                    if record.get("reference_contract", {}).get("cast"):
                        raise ValueError(f"「{asset.name}」的群像参考图被供应商拒绝；已保留角色绑定，不回退到纯文字重画")
                    if (record.get("reference_contract", {}).get("local_edit_regions")
                            or record.get("reference_contract", {}).get("local_edit_box")):
                        raise ValueError("局部重绘图片被供应商拒绝；请调整该素材描述或导入图片")
                    if record.get("reference_contract", {}).get("variant_master"):
                        raise ValueError(f"「{asset.name}」的参考图变体被图片模型拒绝；请调整主参考图后重试")
                    completed_rounds = recovery.get("round", 0)
                    if completed_rounds >= 2:
                        raise ValueError("参考图片经两轮自动适配仍未通过内容检查；已完成素材保留，请调整该素材或导入参考图")
                    round_number = completed_rounds + 1
                    await run_io(self.checkpoint, job,
                                 f"{asset.name}：图片未通过内容检查，正在自动适配第 {round_number}/2 轮")
                    _, spec = self.settings.choose("image", project.brief)
                    content = {
                        "asset": asset.model_dump(include={"id", "kind", "name", "description",
                                                          "visual_prompt", "invariants", "feedback"}),
                        "current_prompt": current_prompt,
                        "rejection_code": record["error"]["code"],
                        "round": round_number, "max_prompt_chars": min(6000, spec.max_prompt_chars),
                    }
                    from app.server.service.reference_prompt_service import frame_anchor_candidates, frame_sources
                    content["sources"] = frame_sources(project, asset)
                    content["anchor_candidates"] = frame_anchor_candidates(project)
                    content["frame"] = record.get("reference_contract", {}).get("frame")
                    framing = dict(record.get("reference_contract", {}))
                    edit_source = framing.pop("local_edit_source", None)
                    edit_box = framing.pop("local_edit_box", None)
                    if framing.get("variant_brief"):
                        content["variant_brief"] = framing["variant_brief"]
                    if framing.get("form"):
                        content["form"] = framing["form"]
                    direction = framing.get("variation", "") if framing.get("variant_framing") else ""
                    if direction:
                        content["variant_camera"] = direction
                    repair_task = prompts.render("production/image_repair.md", request=json.dumps(
                                                 {"project": json.loads(prompts.context(project)),
                                                  "source": project.brief.source}, ensure_ascii=False),
                                                 content=json.dumps(content, ensure_ascii=False))
                    if (record.get("status") == "adapting" and not record.get("frame_request")
                            and any(c.get("schema") == "ImagePromptRepair" and c.get("status") == "submitting"
                                    for c in project.text_cache.values())):
                        from app.domain.errors import TextSubmissionUnconfirmed
                        raise TextSubmissionUnconfirmed("旧图片修复请求待核实，不会因契约升级重发付费请求")
                    record["status"] = "adapting"
                    await run_io(self.save, project)
                    # 少数修复文本请求串行；共用项目锁，避免并发图片归档覆盖费用与文本缓存。
                    # Serialize the few repair text requests under the project lock to prevent concurrent image
                    # archiving from overwriting costs and text caches.
                    revised_prompt, contract = await self.prepare_image_repair(
                        project, asset, record, repair_task, spec.max_prompt_chars, model_code=repair_model_code,
                        variant_direction=direction, revision_feedback=framing.get("revision_feedback", ""),
                        silhouette=framing.get("form", {}).get("silhouette", ""),
                        appearance=(framing.get("frame") or {}).get("appearance_revision",
                                                                   framing.get("appearance_revision")),
                        revision_focus=(framing.get("frame") or {}).get("revision_focus"))
                    if revised_prompt == current_prompt.strip():
                        raise ValueError("参考图片自动适配未产生有效修改，请调整素材描述或导入参考图")
                    attempts = list(recovery.get("attempts", []))
                    attempts.append({"prompt": current_prompt, "error": dict(record["error"]),
                                     **({"local_edit_source": edit_source} if edit_source else {}),
                                     **({"local_edit_box": edit_box} if edit_box else {})})
                    record["auto_repair"] = {
                        "round": round_number, "prompt": revised_prompt, "attempts": attempts,
                        "original_prompt": recovery.get("original_prompt", current_prompt),
                    }
                    record["status"] = "repairing"
                    record.pop("error", None)
                    record["prompt"] = revised_prompt
                    record["reference_contract"] = {**framing, **contract}
                    await run_io(self.save, project)
                    current_prompt = revised_prompt
                    if edit_source:
                        references = None
                await run_io(self.checkpoint, job, asset.name + "：生成或恢复参考图片")
            try:
                await self.image(project, record, current_prompt, purpose, references=references, state_lock=lock)
            except Exception:
                if record.get("status") == "failed" and confirmed_image_rejection(record):
                    continue
                raise
            if record.get("auto_repair"):
                async with lock:
                    await run_io(self.checkpoint, job, asset.name + "：自动适配完成，参考图片已保存，等待确认")
            return
