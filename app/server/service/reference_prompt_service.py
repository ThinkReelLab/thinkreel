# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Ground reference intent, checkpoint planning, then compile for each image model."""
import hashlib
import json
from copy import deepcopy

from pydantic import Field

from app.domain.frame import (Frame, FrameCapacity, compile_frame, compile_variant, frame_issues,
                              normalize_frame_metadata, physical_details)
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
        "character": (["Front close-up", "Side medium shot", "Full-body wide shot", "Backlit silhouette",
                       "Elevated portrait", "Rear three-quarter", "Ground-level portrait", "Distinctive feature"],
                      ["近景正面", "中景侧面", "远景全身", "逆光轮廓", "高位肖像", "斜后方", "贴地肖像", "识别特征"]),
        "scene": (["Spatial wide shot", "Low-angle view", "Foreground depth", "Structural detail",
                   "Overhead layout", "Reverse view", "Edge view", "Ground texture"],
                  ["空间全景", "低机位仰视", "前景纵深", "结构细节", "俯视格局", "反向取景", "空间边缘", "地面纹理"]),
        "theme": (["Scale composition", "Material and light", "Spatial depth", "Silhouette composition",
                   "Overhead composition", "Ground perspective", "Theme in context", "Negative space"],
                  ["尺度构图", "材质与主光", "空间纵深", "轮廓构图", "俯视构图", "贴地透视", "主题与环境", "留白构图"]),
        "metaphor": (["Object and surroundings", "Scale relation", "Material detail", "Light and shadow",
                      "Overhead geometry", "Low-angle outline", "Part and whole", "Isolated object"],
                     ["物体与环境", "尺度关系", "材质细节", "光影关系", "俯视几何", "低位轮廓", "局部与整体", "独立物体"]),
    }
    return labels[kind][0 if english else 1]


def variant_direction(kind, index, image_identity=False):
    directions = {
        "character": ("相机移到主体正前方并靠近，头脸成为主体，裁去大部分躯体",
                      "相机绕至主体侧方，以中景拍摄侧面轮廓和姿态",
                      "相机后撤到远景，完整呈现主体全身及周围环境",
                      "相机移至主光对侧，优先表现逆光边缘和完整剪影",
                      "相机抬到头部上方斜向俯拍，以头肩和上方可见结构为主",
                      "相机移到斜后方，以中景表现背部形态和转折轮廓",
                      "相机贴近主体脚下的地面仰拍，突出主体与地面的高度关系",
                      "相机靠近最有识别度的现有身体特征，画面只保留该特征及邻近部位"),
        "scene": ("相机后撤，以广角展示地点的完整格局及地标之间的关系",
                  "相机降到接近地面的位置向上仰拍，用透视和遮挡凸显地标高度",
                  "相机移到已有前景物旁，以近处遮挡与远处地标形成纵深",
                  "相机靠近现有地标的结构节点，让结构细节占据画面主体",
                  "相机提高后向下俯拍，展示地面的平面格局和已有物体的间距",
                  "相机移至场地相对的一端，沿反方向看向原地标",
                  "相机移至地点边缘向内侧斜看，把地点边界与内部空间的关系纳入画面",
                  "相机靠近地面，取样已有地表纹理与相邻物体的接触处"),
        "theme": ("相机后撤，用远景突出主题主体与环境的大小对比",
                  "相机靠近主题细节，取能看清材质表面与现有光源落点的方向",
                  "相机横移，用主题主体和已有地标的遮挡与层次表现纵深",
                  "相机移至亮背景一侧的对面，以清晰的边缘剪影突出主题轮廓",
                  "相机从上方斜向下看，用已存在形体的几何关系组织画面",
                  "相机沿地表向主题主体仰拍，突出近处地面和主体之间的透视",
                  "相机从主题主体外侧以中景取景，展示主体与最直接相关的环境细节",
                  "相机横移，使主体位于一侧，利用地点内原有的空旷区域形成留白"),
        "metaphor": ("相机后撤至环境中景，同时展现隐喻物体和它所处的环境",
                     "改变机位，用同场既有物体作尺度参照，突出隐喻物体的体量",
                     "相机靠近隐喻物体，用特写呈现表面材质和结构纹理",
                     "相机移至斜侧方向，同时展示隐喻物体的受光面和它的投影",
                     "相机从上方俯拍，呈现物体原有的平面形状与几何结构",
                     "相机降至物体下方仰拍，突出物体和既有背景之间的轮廓边界",
                     "相机从斜上方取中近景，展示物体上有叙事含义的现有局部及其在整体中的位置",
                     "相机将物体单独取入近景，仅在边缘留出少量同一地点的环境"),
    }
    continuity = "保留同一主体、地点、姿态和时刻，按新机位决定哪些细节入镜。"
    source = "参考图仅用于识别主体外观，不沿用原图景别、角度或画面位置。" if image_identity else ""
    return directions[kind][index] + "。" + continuity + source


def variant_uses_image(kind, spec):
    return kind == "character" and spec.provider in {"seedream", "minimax-image"} and bool(spec.max_reference_images)


def variant_image_prompt(asset, index, spec, *, frame_data=None):
    direction = variant_direction(asset.kind, index, variant_uses_image(asset.kind, spec))
    saved = asset.preparation.get("reference_frame", {})
    frame_data = frame_data or saved.get("frame")
    if frame_data:
        frame = Frame.model_validate(frame_data)
        prompt, omitted = compile_variant(frame, spec.max_prompt_chars, direction)
        return prompt, {"frame": frame.model_dump(), "variation": direction, "variant_framing": True,
                        "omitted_optional_fields": omitted}
    # Imported and pre-contract references have no Frame; use their own source descriptions.
    details = "。".join(filter(None, (physical_details(x) for x in
                      (asset.name, asset.description, asset.visual_prompt, asset.invariants, asset.feedback))))
    prompt = direction + details + "。单帧、单一时刻、连续空间；无拼贴、文字、水印。"
    if len(prompt) > spec.max_prompt_chars:
        raise FrameCapacity("变体的主体与固定特征超出图片模型限制，请选择支持更长提示词的图片模型")
    return prompt, {"variation": direction, "variant_framing": True}


def validate_variant_capacity(project, asset, frame, spec):
    for index in range(project.brief.variants_per_asset):
        variant_image_prompt(asset, index, spec, frame_data=frame.model_dump())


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
    task += "\n引文只复制连续原句；镜号和时间范围不属于引文，不要加在摘录前。"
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


class ReferencePlanBlocked(ValueError):
    def __init__(self):
        super().__init__("参考素材画面计划需处理；已通过的素材可先生成")


def planning_issue_codes(problems):
    codes = []
    for problem in problems:
        if problem.startswith("画面依据不在原文中："):
            codes.append("evidence")
        elif problem.startswith(("subject 的", "setting 的")):
            codes.append("anchor")
        elif problem.startswith("画面包含多个时刻或拼贴："):
            codes.append("multiple_frames")
        elif "超出图片模型限制" in problem:
            codes.append("capacity")
        else:
            codes.append("format")
    return list(dict.fromkeys(codes))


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
        asset.preparation.pop("reference_plan_issue", None)
        # A replacement candidate belongs to the previous active image. Prior
        # requests and media remain in the project revision history.
        asset.preparation.pop("variant_candidates", None)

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
                if variants:
                    validate_variant_capacity(project, item[0], frame, spec)
                else:
                    compile_frame(frame, spec.max_prompt_chars, revision_feedback=asset.feedback)
            except ValueError:
                missing.append(item)
        blocked = set()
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
                        # Ready siblings can leave the planning set after partial image generation.
                        continue
                    if match[2] != request["fingerprints"][asset.id]:
                        original_context, original_assets = original_planning_inputs(request)
                        saved = asset.preparation.get("reference_frame", {})
                        # Round two asks for unresolved items only. Recheck previously validated
                        # siblings instead of demanding their original inputs in the repair task.
                        if (original_context == context and asset.id not in original_assets
                                and saved.get("fingerprint") == request["fingerprints"][asset.id]
                                and saved.get("frame")):
                            try:
                                frame = Frame.model_validate(saved["frame"])
                                if frame_issues(frame, frame_sources(project, asset)):
                                    raise ValueError("Saved frame no longer passes grounding")
                                if variants:
                                    validate_variant_capacity(project, asset, frame, spec)
                                else:
                                    compile_frame(frame, spec.max_prompt_chars, revision_feedback=asset.feedback)
                            except ValueError:
                                pass
                            else:
                                saved["fingerprint"] = match[2]
                                continue
                        if original_context != context or original_assets.get(asset.id) != match[1]:
                            raise TextSubmissionUnconfirmed("参考图规划的原输入已改变；先核实已保存请求，避免重复付费")
                    batch.append(match)
                if batch:
                    blocked.update(await self.plan_reference_batch(project, job, batch, spec, request=request,
                                                                   owner=owner, variants=variants))
                missing = [i for i in missing if i[0].id not in request["fingerprints"]]
        if missing:
            # Do not supersede unknown requests from the previous free-text contract.
            if any(c.get("schema") == "ReferenceFrames" and c.get("status") in {"submitting", "received", "invalid"}
                   for c in project.text_cache.values()):
                raise TextSubmissionUnconfirmed("旧参考图规划请求待核实，升级画面契约不会自动重发付费请求")
            _, text_spec = self.settings.choose("text", project.brief)
            batch_size = max(1, min(4, (text_spec.max_tokens - 1024) // 1400))
            for start in range(0, len(missing), batch_size):
                blocked.update(await self.plan_reference_batch(
                    project, job, missing[start:start + batch_size], spec, variants=variants))
        for asset, _, _, legacy in candidates:
            if legacy and asset.id not in blocked:
                asset.preparation.setdefault("reference_history", []).append({
                    "reason": "旧公共模板注入无关场馆；按当前剧本重新生成",
                    "reference": deepcopy(asset.reference), "variants": deepcopy(asset.variants)})
                asset.reference = {}
                asset.variants = []
        if any(item[3] for item in candidates):
            await run_io(self.save, project)
        return blocked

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
                {"asset_id": a.id, "subject": a.name[:120],
                 "setting": a.name[:120],
                 "state": "动作刚开始，主体清晰可见",
                 "subject_anchor": {"source": "asset", "quote": a.name[:120]},
                 "setting_anchor": {"source": "asset", "quote": a.name[:120]},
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
                        if variants:
                            validate_variant_capacity(project, asset, saved_frame, spec)
                        else:
                            compile_frame(saved_frame, spec.max_prompt_chars, revision_feedback=asset.feedback)
                        asset.preparation.pop("reference_plan_issue", None)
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
                    prompt, omitted = compile_frame(frame, spec.max_prompt_chars,
                                                    revision_feedback=asset.feedback if not variants else "")
                    if variants:
                        validate_variant_capacity(project, asset, frame, spec)
                    compiled[asset.id] = (prompt, omitted)
                except FrameCapacity as error:
                    problems.append(str(error))
                if problems:
                    issues[asset.id] = problems
                    unresolved.append((asset, content, fingerprint, legacy))
                else:
                    prompt, omitted = compiled[asset.id]
                    asset.preparation.pop("reference_plan_issue", None)
                    asset.preparation["reference_frame"] = {
                        "fingerprint": fingerprint, "frame": frame.model_dump(), "prompt": prompt,
                        "checks": {"status": "validated", "scope": "text_contract",
                                   "omitted_optional_fields": omitted, "planning_rounds": request["round"],
                                   "metadata_repairs": metadata_repairs}}
            if not unresolved:
                owner.preparation.pop("reference_request", None)
                await run_io(self.save, project)
                return set()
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
                blocked = set()
                for item in unresolved:
                    blocked.update(await self.plan_reference_batch(project, job, [item], spec, variants=variants))
                return blocked
            if request["round"] >= 2:
                request["issues"] = issues
                for asset, *_ in unresolved:
                    asset.preparation["reference_plan_issue"] = {
                        "job_id": job["id"], "reasons": planning_issue_codes(issues[asset.id])}
                await run_io(self.save, project)
                return {asset.id for asset, *_ in unresolved}
            remaining = unresolved
            request = {**request, "round": 2,
                       "task": planning_task(project, remaining, spec.max_prompt_chars,
                                             issues=issues, current=current)}
            owner.preparation["reference_request"] = request
            await run_io(self.save, project)

    def reference_image_prompt(self, asset, limit, variation=""):
        if asset.reference.get("prompt"):
            return asset.reference["prompt"], asset.reference.get("reference_contract")
        saved = asset.preparation.get("reference_frame", {})
        if saved.get("frame"):
            frame = Frame.model_validate(saved["frame"])
            feedback = asset.feedback.strip() if fresh_record(asset.reference) else ""
            prompt, omitted = compile_frame(frame, limit, variation, revision_feedback=feedback)
            return prompt, {"frame": frame.model_dump(), "variation": variation,
                            "fingerprint": saved["fingerprint"], "omitted_optional_fields": omitted,
                            **({"revision_feedback": feedback} if feedback else {})}
        # Old paid requests keep their original prompt and recovery identity.
        base = saved.get("prompt") or prompts.render("production/reference.md", visual=asset.visual_prompt,
                                                   invariants=asset.invariants, feedback=asset.feedback)
        return base + (f"。变体：{variation}，保持上述特征。" if variation else ""), None
