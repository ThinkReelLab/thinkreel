# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Ground reference intent, checkpoint planning, then compile for each image model."""
import hashlib
import json
from copy import deepcopy

from pydantic import Field

from app.domain.frame import Frame, FrameCapacity, compile_frame, frame_issues, normalize_frame_metadata
from app.domain.errors import TextSubmissionUnconfirmed
from app.domain.values import Schema
from app.model.providers.text_output import TextOutputError
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.storage.errors import Conflict


LEGACY_COURT = "球场必须符合用户指定的运动类型；篮球场保留篮筐、篮球边线与木地板。"


class ReferencePlan(Schema):
    frames: list[Frame] = Field(min_length=1, max_length=50)


def contaminated_reference(project, asset):
    """Only replace known legacy outputs before any downstream shot work."""
    intent = project.brief.source + project.brief.requirements + asset.visual_prompt + asset.invariants
    return (not asset.approved and not any(e.shots for e in project.episodes)
            and asset.reference.get("status") == "ready"
            and LEGACY_COURT in asset.reference.get("prompt", "")
            and not any(word in intent.casefold() for word in ("篮球", "basketball"))
            and all(v.get("status") == "ready" or
                    not any(v.get(key) for key in ("status", "url", "file", "prompt"))
                    for v in asset.variants))


def variant_labels(kind, english=False):
    labels = {
        "character": (["Front close-up", "Side medium shot", "Full-body wide shot", "Backlit silhouette"],
                      ["近景正面", "中景侧面", "远景全身", "逆光轮廓"]),
        "scene": (["Spatial wide shot", "Low-angle view", "Foreground depth", "Structural detail"],
                  ["空间全景", "低机位仰视", "前景纵深", "结构细节"]),
        "theme": (["Scale composition", "Material and light", "Spatial depth", "Silhouette composition"],
                  ["尺度构图", "材质与主光", "空间纵深", "轮廓构图"]),
        "metaphor": (["Object and surroundings", "Scale relation", "Material detail", "Light and shadow"],
                     ["物体与环境", "尺度关系", "材质细节", "光影关系"]),
    }
    return labels[kind][0 if english else 1]


def reference_context(project):
    selected = next((c for c in project.candidates if c.id == project.selected_script), None)
    scripts = ([e.script.model_dump() for e in project.episodes]
               or ([e.model_dump() for e in selected.episodes] if selected else []))
    return {"project": json.loads(prompts.context(project)), "source": project.brief.source, "script": scripts}


def frame_sources(project, asset, script=""):
    context = reference_context(project)
    # Scene frames can legitimately cite characters and props from the same project.
    # Keep asset boundaries: a quote cannot be assembled from two unrelated records.
    owners = [asset, *[other for other in project.assets if other.id != asset.id]]
    return {
        "asset": "\n\n".join("\n".join((a.name, a.description, a.visual_prompt, a.invariants, a.feedback))
                            for a in owners),
        "project": "\n".join((project.brief.title, project.brief.source,
                              project.brief.requirements, project.brief.style)),
        "script": "\n".join([script, *[e["script"] for e in context["script"]]]),
    }


def fresh_record(record):
    return not any(record.get(key) for key in ("status", "url", "file", "prompt"))


def frame_anchor_candidates(project):
    """Use explicit entity names; discard scene timing labels, not identity details."""
    def names(assets):
        return sorted({a.name.split("·", 1)[0].strip() for a in assets}, key=lambda value: (-len(value), value))

    return {"subject": names(project.assets),
            "setting": names(a for a in project.assets if a.kind == "scene")}


def planning_task(project, batch, limit, *, issues=None, current=None):
    """Separate the requested output inventory from the script's scene inventory."""
    task = prompts.render("production/reference_plan.md",
                          request=json.dumps(reference_context(project), ensure_ascii=False),
                          assets=json.dumps([i[1] for i in batch], ensure_ascii=False), limit=limit)
    task += "\n校验引用时使用以下原文 sources（asset 包含本项目人物、场景、道具等全部素材）：\n"
    task += json.dumps(frame_sources(project, batch[0][0]), ensure_ascii=False)
    task += "\n原文中的实体名称候选（须同时存在于对应画面字段）：\n"
    task += json.dumps(frame_anchor_candidates(project), ensure_ascii=False)
    if issues:
        task += "\n仅修复以下素材的契约问题，已通过的素材无需返回：\n"
        task += json.dumps({"issues": issues, "current": current}, ensure_ascii=False)
    ids = [a.id for a, *_ in batch]
    task += "\n本次只返回以下 asset_id，每项一个 frame，共 " + str(len(ids)) + " 项："
    return task + json.dumps(ids, ensure_ascii=False) + "\n这些是素材，不是剧本镜头；不得只返回场景。"


def original_planning_inputs(request):
    """Read legacy saved inputs without changing the identity of a paid request."""
    try:
        task = request["task"]
        decoder = json.JSONDecoder()
        context = decoder.raw_decode(task.split("项目与已选剧本：\n", 1)[1])[0]
        assets = decoder.raw_decode(task.split("\n素材：\n", 1)[1])[0]
        return context, {a["id"]: a for a in assets}
    except (ValueError, KeyError, IndexError, TypeError):
        return None, {}


class ReferencePromptOperations:
    def reset_reference_planning(self, project, asset, allow_paid_retry=False):
        """Respect explicit edits without losing unknown requests for other batch members."""
        for owner in project.assets:
            request = owner.preparation.get("reference_request")
            if request and asset.id in request["fingerprints"]:
                key = hashlib.sha256((request["task"] + ReferencePlan.__name__).encode()).hexdigest()
                cache = project.text_cache.get(key, {})
                if cache.get("status") == "submitting" and not allow_paid_retry:
                    raise Conflict("参考图规划原请求结果待核实；请核实后允许付费重试再修改素材")
                owner.preparation.setdefault("reference_request_history", []).append({
                    "request": deepcopy(request), "input_key": key, "reset_asset_ids": [asset.id]})
                owner.preparation.pop("reference_request", None)
            for previous in owner.preparation.get("reference_request_history", []):
                if asset.id not in previous["request"]["fingerprints"]:
                    continue
                if (project.text_cache.get(previous["input_key"], {}).get("status") == "submitting"
                        and asset.id not in previous["reset_asset_ids"] and not allow_paid_retry):
                    raise Conflict("参考图规划原请求结果待核实；请核实后允许付费重试再修改素材")
                if asset.id not in previous["reset_asset_ids"]:
                    previous["reset_asset_ids"].append(asset.id)

    async def prepare_reference_prompts(self, project, job, assets, *, variants=False):
        _, spec = self.settings.choose("image", project.brief)
        context = reference_context(project)
        requested = {a.id for a in assets}
        for owner in project.assets:
            pending = owner.preparation.get("reference_request", {})
            if set(pending.get("fingerprints", {})) & requested:
                requested.update(pending["fingerprints"])
        assets = [a for a in project.assets if a.id in requested]
        for owner in project.assets:
            for previous in owner.preparation.get("reference_request_history", []):
                unresolved = set(previous["request"]["fingerprints"]) - set(previous["reset_asset_ids"])
                if (unresolved & requested
                        and project.text_cache.get(previous["input_key"], {}).get("status") == "submitting"):
                    raise TextSubmissionUnconfirmed("原批次参考图规划请求待核实，未授权的素材不会重复付费")
        candidates = []
        for asset in assets:
            records = asset.variants if variants else [asset.reference]
            legacy = not variants and contaminated_reference(project, asset)
            fresh = (any(fresh_record(r) for r in records)
                     or variants and len(records) < project.brief.variants_per_asset)
            if not fresh and not legacy:
                continue
            content = asset.model_dump(include={"id", "kind", "name", "description",
                                                "visual_prompt", "invariants", "feedback"})
            fingerprint = hashlib.sha256(json.dumps(
                {"context": context, "asset": content, "template": prompts.load("production/reference_plan.md"),
                 "schema": Frame.model_json_schema()},
                sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            candidates.append((asset, content, fingerprint, legacy))
        missing = []
        for item in candidates:
            saved = item[0].preparation.get("reference_frame", {})
            if saved.get("fingerprint") != item[2] or not saved.get("frame"):
                missing.append(item)
                continue
            try:
                frame = Frame.model_validate(saved["frame"])
                for label in (variant_labels(item[0].kind, project.brief.content_language == "en") if variants else [""]):
                    compile_frame(frame, spec.max_prompt_chars, label)
            except FrameCapacity:
                missing.append(item)
        # Resume the exact saved batch, even when a continuation selects only part of it.
        for owner in project.assets:
            request = owner.preparation.get("reference_request")
            if request and set(request["fingerprints"]) & {a.id for a in assets}:
                batch = []
                for asset in project.assets:
                    if asset.id not in request["fingerprints"]:
                        continue
                    match = next((i for i in candidates if i[0].id == asset.id), None)
                    if match is None:
                        raise TextSubmissionUnconfirmed("参考图规划的原输入已改变；先核实已保存请求，避免重复付费")
                    if match[2] != request["fingerprints"][asset.id]:
                        original_context, original_assets = original_planning_inputs(request)
                        if original_context != context or original_assets.get(asset.id) != match[1]:
                            raise TextSubmissionUnconfirmed("参考图规划的原输入已改变；先核实已保存请求，避免重复付费")
                    batch.append(match)
                await self.plan_reference_batch(project, job, batch, spec, request=request, owner=owner,
                                                variants=variants)
                missing = [i for i in missing if i[0].id not in request["fingerprints"]]
        if missing:
            # Do not supersede unknown requests from the previous free-text contract.
            if any(c.get("schema") == "ReferenceFrames" and c.get("status") in {"submitting", "received", "invalid"}
                   for c in project.text_cache.values()):
                raise TextSubmissionUnconfirmed("旧参考图规划请求待核实，升级画面契约不会自动重发付费请求")
            _, text_spec = self.settings.choose("text", project.brief)
            batch_size = max(1, min(4, (text_spec.max_tokens - 1024) // 1400))
            for start in range(0, len(missing), batch_size):
                await self.plan_reference_batch(project, job, missing[start:start + batch_size], spec,
                                                variants=variants)
        for asset, _, _, legacy in candidates:
            if legacy:
                asset.preparation.setdefault("reference_history", []).append({
                    "reason": "旧公共模板注入无关场馆；按当前剧本重新生成",
                    "reference": deepcopy(asset.reference), "variants": deepcopy(asset.variants)})
                asset.reference = {}
                asset.variants = []
        if any(item[3] for item in candidates):
            await run_io(self.save, project)

    async def plan_reference_batch(self, project, job, batch, spec, *, request=None, owner=None, variants=False):
        owner = owner or batch[0][0]
        if request is None:
            task = planning_task(project, batch, spec.max_prompt_chars)
            request = {"fingerprints": {a.id: f for a, _, f, _ in batch}, "task": task, "round": 1,
                       "contract": 2}
            owner.preparation["reference_request"] = request
            await run_io(self.save, project)
        remaining = batch
        while True:
            await run_io(self.checkpoint, job, "整理参考图：校验主体依据、单帧状态与模型容量")
            mock = {"frames": [
                {"asset_id": a.id, "subject": frame_sources(project, a)["asset"][:120].split("\n")[0]
                 if len(a.name) >= 2 else frame_sources(project, a)["asset"][:2],
                 "setting": a.name[:120] if len(a.name) >= 2 else frame_sources(project, a)["asset"][:2],
                 "state": "动作刚开始，主体清晰可见",
                 "subject_anchor": {"source": "asset", "quote": a.name[:120] if len(a.name) >= 2
                                    else frame_sources(project, a)["asset"][:2]},
                 "setting_anchor": {"source": "asset", "quote": a.name[:120] if len(a.name) >= 2
                                    else frame_sources(project, a)["asset"][:2]},
                 "evidence": [{"source": "asset", "quote": frame_sources(project, a)["asset"][:200]}]}
                for a, *_ in batch]}
            issues, compiled = {}, {}
            try:
                result = await self.text(project, request["task"], ReferencePlan, mock)
                frames = {f.asset_id: f for f in result.frames}
                current = result.model_dump()
                duplicates = {f.asset_id for f in result.frames
                              if sum(other.asset_id == f.asset_id for other in result.frames) > 1}
            except TextOutputError as error:
                # Only a confirmed received response is eligible for bounded schema repair.
                frames, duplicates = {}, set()
                current = {"received_output": error.output[-16000:]}
                issues["schema"] = [str(error)]
            unresolved = []
            for asset, content, fingerprint, legacy in remaining:
                saved = asset.preparation.get("reference_frame", {})
                if saved.get("fingerprint") == fingerprint and saved.get("frame"):
                    try:
                        saved_frame = Frame.model_validate(saved["frame"])
                        for label in (variant_labels(asset.kind, project.brief.content_language == "en")
                                      if variants else [""]):
                            compile_frame(saved_frame, spec.max_prompt_chars, label)
                        continue
                    except ValueError:
                        pass
                frame = frames.get(asset.id)
                if frame is None or asset.id in duplicates:
                    issues[asset.id] = ["缺少此素材的 frame" if frame is None else "此素材的 asset_id 重复"]
                    unresolved.append((asset, content, fingerprint, legacy))
                    continue
                sources = frame_sources(project, asset)
                frame, metadata_repairs = normalize_frame_metadata(frame, sources, frame_anchor_candidates(project))
                problems = frame_issues(frame, sources)
                try:
                    prompt, omitted = compile_frame(frame, spec.max_prompt_chars)
                    for label in (variant_labels(asset.kind, project.brief.content_language == "en") if variants else []):
                        compile_frame(frame, spec.max_prompt_chars, label)
                    compiled[asset.id] = (prompt, omitted)
                except FrameCapacity as error:
                    problems.append(str(error))
                if problems:
                    issues[asset.id] = problems
                    unresolved.append((asset, content, fingerprint, legacy))
                else:
                    prompt, omitted = compiled[asset.id]
                    asset.preparation["reference_frame"] = {
                        "fingerprint": fingerprint, "frame": frame.model_dump(), "prompt": prompt,
                        "checks": {"status": "validated", "scope": "text_contract",
                                   "omitted_optional_fields": omitted, "planning_rounds": request["round"],
                                   "metadata_repairs": metadata_repairs}}
            if not unresolved:
                owner.preparation.pop("reference_request", None)
                await run_io(self.save, project)
                return
            # Inventory omissions get one bounded split into single-asset work. Never split an
            # unknown request, or turn a persistent single-asset conflict into an infinite retry.
            inventory_failure = bool(duplicates or issues.get("schema")
                                     or any(a.id not in frames for a, *_ in unresolved))
            if request["round"] >= 2 and (request.get("contract") != 2
                                         or len(request["fingerprints"]) > 1 and inventory_failure):
                owner.preparation.setdefault("reference_request_history", []).append({
                    "request": deepcopy(request),
                    "input_key": hashlib.sha256((request["task"] + ReferencePlan.__name__).encode()).hexdigest(),
                    "reset_asset_ids": []})
                owner.preparation.pop("reference_request", None)
                await run_io(self.save, project)
                for item in unresolved:
                    await self.plan_reference_batch(project, job, [item], spec, variants=variants)
                return
            if request["round"] >= 2:
                request["issues"] = issues
                await run_io(self.save, project)
                raise ValueError("参考图画面计划仍有明确冲突；已保留计划与原素材，尚未提交付费图片请求")
            remaining = unresolved
            request = {**request, "round": 2,
                       "task": planning_task(project, remaining, spec.max_prompt_chars,
                                             issues=issues, current=current)}
            owner.preparation["reference_request"] = request
            await run_io(self.save, project)

    def reference_image_prompt(self, asset, limit, variation=""):
        saved = asset.preparation.get("reference_frame", {})
        if saved.get("frame"):
            frame = Frame.model_validate(saved["frame"])
            prompt, omitted = compile_frame(frame, limit, variation)
            return prompt, {"frame": frame.model_dump(), "variation": variation,
                            "fingerprint": saved["fingerprint"], "omitted_optional_fields": omitted}
        # Old paid requests keep their original prompt and recovery identity.
        base = saved.get("prompt") or prompts.render("production/reference.md", visual=asset.visual_prompt,
                                                   invariants=asset.invariants, feedback=asset.feedback)
        return base + (f"。变体：{variation}，保持上述特征。" if variation else ""), None
