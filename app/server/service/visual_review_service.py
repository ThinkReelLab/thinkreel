# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Bounded real-image review; missing capability and uncertain calls remain visible."""
import base64
import hashlib
import json

from app.domain.asset_visuals import (
    FACE_IDENTITY_REGIONS, VARIANT_IDENTITY_VERSION, requires_variant_identity, variant_master_source,
)
from app.domain.visual import CastReview, TakeReview, VisualReview
from app.domain.errors import TextSubmissionUnconfirmed
from app.model.providers.text_output import TextOutputError
from app.domain.frame import EditBox
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.server.service.cast_reference import CAST_COMPARISON_VERSION, cast_board, cast_input_groups, cast_snapshot, cast_sources
from app.server.service.reference_prompt_service import variant_identity_master


def check_variant_face(check):
    features = check.get("identity_features", [])
    if any(feature["status"] == "issue" for feature in features):
        check["status"] = "issue"
        check["evidence"] = "；".join(f["evidence"] for f in features if f["status"] == "issue")
    elif check["status"] == "clear" and (
            sorted(f["region"] for f in features) != sorted(FACE_IDENTITY_REGIONS)
            or any(feature["status"] != "clear" for feature in features)):
        check["status"] = "uncertain"
        check["evidence"] = "；".join(f["evidence"] for f in features if f["status"] == "uncertain") or (
            "缺少完整的头面特征对照证据")


def delivery_sample_plan(shots):
    """Favor planned on-screen changes while retaining first/last and temporal coverage."""
    if not shots:
        return {}
    budget = 12
    changes = {i for i, shot in enumerate(shots)
               if shot.duration >= 3 and shot.start_state.strip() and shot.end_state.strip()
               and shot.start_state.strip().casefold() != shot.end_state.strip().casefold()}
    selected = {0, len(shots) - 1}
    middle_budget = min(2, len(changes)) if len(shots) > 1 else min(1, len(changes))
    count = min(len(shots), (budget - middle_budget) // 2)
    for _ in range(count - len(selected)):
        selected.add(max((i for i in range(len(shots)) if i not in selected),
                         key=lambda i: (min(abs(i - j) for j in selected), i in changes, -i)))
    slots = {i: [("start", 0.15), ("end", 0.85)] for i in sorted(selected)}
    # If evenly spaced sampling missed the planned change entirely, trade one
    # interior slot for the most distant eligible shot; never drop the boundaries.
    if changes and not selected & changes and len(selected) > 2:
        index = max(changes, key=lambda i: (min(abs(i - j) for j in selected), -i))
        nearest = min((i for i in selected if i not in {0, len(shots) - 1}),
                      key=lambda i: (abs(i - index), i))
        slots[index] = slots.pop(nearest)
    for i in sorted(slots.keys() & changes)[:min(middle_budget, budget - 2 * len(slots))]:
        slots[i].insert(1, ("middle", 0.50))
    return slots


class VisualReviewOperations:
    async def review_visual_media(self, project, artifact, samples, context, *, comparison=None, model_code=None):
        pending = {"status": "pending", "scope": "sampled_frames",
                   "reason": "当前文本模型未配置视觉审阅能力，画面与叙事仍需观看确认"}
        if self.settings.mode == "mock":
            return {**pending, "reason": "离线模式未调用视觉模型，画面与叙事仍需观看确认"}
        try:
            model_id, spec = ((model_code, self.settings.models[model_code]) if model_code
                              else self.settings.choose("text", project.brief))
            if not getattr(spec, "supports_vision", False):
                return pending
            path = await self.media.path_async(artifact["file"])
            comparison_path = await self.media.path_async(comparison["file"]) if comparison else None
            # Read the actual file, including imported/replaced media; filenames alone
            # cannot establish that the previous review still applies.
            def digest(file):
                with file.open("rb") as stream:
                    return hashlib.file_digest(stream, "sha256").hexdigest()
            reference_guidance = (prompts.load("production/reference_visual_review.md")
                                  if context.get("kind") == "reference" else "")
            fingerprint = hashlib.sha256(json.dumps({
                "version": 2, "media": await run_io(digest, path), "samples": samples, "context": context,
                **({"comparison": await run_io(digest, comparison_path)} if comparison_path else {}),
                "guidance": [prompts.load("production/visual_review.md"), reference_guidance],
                "model": model_id, "spec": spec.model_dump(mode="json")},
                sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            saved = artifact.get("visual_review", {})
            if saved.get("fingerprint") == fingerprint:
                return saved
            images = []
            for sample in samples:
                frame = self.media.new(".jpg")
                try:
                    args = ["-ss", sample["time"]] if sample.get("time") is not None else []
                    filters = ([EditBox.model_validate(sample["crop"]).ffmpeg_crop()]
                               if sample.get("crop") else [])
                    size = 1536 if comparison and context.get("kind") == "reference" else 768
                    filters.append(f"scale={size}:{size}:force_original_aspect_ratio=decrease")
                    source = comparison_path if sample.get("role") == "master" else path
                    await self.media.run(*args, "-i", source, "-frames:v", 1,
                                         "-vf", ",".join(filters),
                                         "-q:v", 3, frame)
                    data = await run_io(frame.read_bytes)
                    images.append("data:image/jpeg;base64," + base64.b64encode(data).decode("ascii"))
                finally:
                    frame.unlink(missing_ok=True)
            prompt = prompts.render("production/visual_review.md",
                                    context=json.dumps(context, ensure_ascii=False),
                                    samples=json.dumps(samples, ensure_ascii=False))
            if reference_guidance:
                prompt += "\n" + reference_guidance
            async def read_review(instruction, **options):
                schema = TakeReview if context.get("kind") == "first_take" else VisualReview
                result = await self.text(project, instruction, schema, {}, model_code=model_id, images=images,
                                         **options)
                if [check.sample_id for check in result.checks] != [s["id"] for s in samples]:
                    raise TextOutputError("视觉审阅未按顺序对应真实图片", result.model_dump_json(), {})
                return result

            try:
                result = await read_review(prompt)
            except TextOutputError:
                if context.get("kind") != "reference":
                    raise
                # A complete bad response can get one differently constrained review.
                # This fixed request identity also resumes its own receipt on later clicks.
                result = await read_review(prompt + (
                    "\n复核输出格式：只输出 checks。严格按 samples 的 ID 和顺序；"
                    "每项只含 sample_id/status/evidence/fix，不加任何额外字段。"
                    + ("变体对照的最后一项另含 identity_features；逐项仅给 region/status/evidence。"
                       if comparison else "不要输出 identity_features。")), retry_invalid_media_with_model=True)
            checks = [check.model_dump(exclude_defaults=True) for check in result.checks]
            if comparison and context.get("kind") == "reference":
                check_variant_face(checks[-1])
            for check in checks:
                check.setdefault("fix", "")
            status = ("review" if any(c["status"] == "issue" for c in checks) else
                      "pending" if any(c["status"] == "uncertain" for c in checks) else "sampled")
            return {"status": status, "scope": "sampled_frames", "fingerprint": fingerprint,
                    "model_id": model_id, "model_version": spec.model_version,
                    "samples": samples, "checks": checks,
                    "reason": ("抽帧仍有不确定项，请观看确认" if status == "pending" else
                               "抽样画面未发现明确异常；完整动作、音画同步与故事效果仍需观看确认"
                               if status == "sampled" else "抽样画面发现问题，请查看证据并局部修改")}
        except InterruptedError:
            raise
        except Exception as error:
            # The generated file survives optional review failure. GenerationOperations
            # retains receipts/unknown POSTs, so continuation cannot silently repay it.
            reason = self.failure_message(project, error, stage="visual_review")
            issue = ("review_format" if isinstance(error, TextOutputError) else "review_request_unknown"
                     if isinstance(error, TextSubmissionUnconfirmed) else "review_unavailable")
            return {**pending, "reason": reason, "issue": issue}

    async def review_reference_media(self, project, asset, artifact, *, variant=False):
        if asset.cast and not variant:
            artifact["visual_review"] = await self.review_cast_reference(project, asset, artifact)
            await run_io(self.save, project)
            return
        if artifact.get("file"):
            contract = artifact.get("reference_contract") or {}
            correction = contract.get("visual_correction") or {}
            frame = contract.get("frame") or {}
            focus = frame.get("revision_focus") if not contract.get("variant_framing") else None
            identity_variant = (variant or contract.get("variant_framing")) and requires_variant_identity(asset, artifact)
            master = None
            baseline = asset.reference
            if (identity_variant and variant_identity_master(asset, contract)
                    and baseline.get("file") and baseline["file"] != artifact["file"]
                    and (not contract.get("variant_master")
                         or contract["variant_master"] == variant_master_source(baseline))):
                master = baseline
            samples = [{"id": asset.id, "time": None, **({"role": "variant"} if master else {})}]
            if master:
                samples.insert(0, {"id": asset.id + ":master", "time": None, "role": "master"})
            if focus:
                boxes = contract.get("local_edit_regions") or (
                    [contract["local_edit_box"]] if contract.get("local_edit_box") else [])
                for index, box in enumerate(boxes):
                    samples.append({"id": asset.id + (f":detail:{index + 1}" if len(boxes) > 1 else ":detail"),
                                    "time": None, "crop": box})
            context = {"kind": "reference", "name": asset.name, "type": asset.kind}
            if master:
                context.update(variant_identity_comparison=VARIANT_IDENTITY_VERSION,
                               identity_regions=FACE_IDENTITY_REGIONS)
            else:
                context.update({
                 **({"revision_focus": focus, "invariants": frame.get("must_keep", [])} if focus else
                    {"visual": asset.visual_prompt, "invariants": asset.invariants}),
                 "revision_feedback": contract.get("revision_feedback") or artifact.get("revision_feedback", asset.feedback),
                 "project": json.loads(prompts.context(project)), "source": project.brief.source,
                 "intended_frame": correction.get("base_prompt") or artifact.get("prompt"),
                 "contract": ({key: value for key, value in contract.items() if key != "visual_correction"}
                              if correction else artifact.get("reference_contract"))})
                if len(samples) > 1:
                    context["crop_rule"] = "局部裁剪只核对框内实际可见的特征；整体轮廓及遮罩外特征以完整图检查。"
            review = await self.review_visual_media(
                project, artifact, samples, context, **({"comparison": master} if master else {}))
            if master:
                review = {**review, "identity_reference": variant_master_source(master),
                          "identity_version": VARIANT_IDENTITY_VERSION}
                if review["status"] == "sampled":
                    review["reason"] = ("No clear character mismatch found against the main reference."
                                        if project.brief.content_language == "en" else
                                        "已逐项对照头部轮廓、眉眼、口鼻和下颌，未发现明确的角色外形差异")
            elif identity_variant:
                reason = ("The main reference is not usable for comparison. Character consistency is unverified."
                          if project.brief.content_language == "en" else
                          "主参考图暂不能作为外形基准，变体尚未核验为同一角色")
                review = {**review, "identity_unverified": True,
                          "status": "review" if review["status"] == "review" else "pending",
                          "reason": reason}
            artifact["visual_review"] = review
            if not variant and review.get("checks"):
                review["reason"] = {
                    "review": "参考图与画面要求有差异",
                    "pending": "参考图有细节暂时无法核实",
                    "sampled": "参考图检查未发现明确差异",
                }[review["status"]]
        else:
            artifact["visual_review"] = {"status": "pending", "reason": "没有可检查的实际图片"}
        await run_io(self.save, project)

    async def review_cast_reference(self, project, asset, artifact):
        pending = {"status": "pending", "reason": "群像尚未完成与全部角色原图的逐一对照"}
        if self.settings.mode == "mock" or not artifact.get("file"):
            return pending
        frame = self.media.new(".jpg")
        try:
            _, spec = self.settings.choose("text", project.brief)
            if not spec.supports_vision:
                return pending
            members = cast_sources(project, asset)
            snapshot = cast_snapshot(members)
            if (artifact.get("reference_contract") or {}).get("cast") != snapshot:
                return {**pending, "reason": "群像使用的角色原图已变更，请按当前素材重新生成"}
            source_groups = cast_input_groups([member.reference for member in members.values()], 2)
            boards = [await cast_board(self.media, group) for group in source_groups]
            source = await self.media.path_async(artifact["file"])
            await self.media.run("-i", source, "-frames:v", 1, "-vf",
                                 "scale=2560:2560:force_original_aspect_ratio=decrease", "-q:v", 2, frame)
            encoded = "data:image/jpeg;base64," + base64.b64encode(await run_io(frame.read_bytes)).decode("ascii")
            slots = [f"slot-{i}" for i in range(1, len(members) + 1)]
            task = (
                f"最后一张是待审群像，前 {len(boards)} 张是原图对照板，逐张按图片顺序、板内按行读。"
                "先数群像实际可独立辨认的主体，写 visible_count。再按群像从左到右逐一对照同序原图，"
                "sample_id 使用下方槽位编号，status 为 clear/issue/uncertain，evidence 写清两张图实际可见差异，fix 给最小修复。"
                "必须同一张连续画面；重复、缺失、次序错误、重叠、截肢、回退兽态、头颈/肢体/体型不匹配标 issue。"
                "压暗或尺寸过小导致身份无法对照标 uncertain，不能用风格、物种名或提示词代替实图证据。"
                "先独立读原图的格子，再看群像同序角色。禁止把群像的鼻、耳或尾反写成原图特征。"
                "头颈对照包含真实可见的额头、眼鼻口及下颌；不要仅凭同类耳朵、象牙、羽翼等判断身份相同。"
                "原图保持弓背、俯首、屈腿或拖尾时，成图保留这些姿态是正确的；不要用统一的笔直站姿来验收。"
                "比较各自比例和关节轮廓，不凭两图绝对像素高度、画面位置或背景差异判姿态变化。"
                "逐项先描述原图实际的承重脚、头颈相对肩线与尾部姿态，再对照成图。"
                "只有找到对应角色具体的头颈及躯干/四肢特征，且与其原图相符，才给 clear。"
                f"\n槽位顺序：{'、'.join(slots)}")
            result = await self.text(project, task, CastReview, {}, images=[*boards, encoded])
            checks = [check.model_dump(exclude_defaults=True) for check in result.checks]
            if [check["sample_id"] for check in checks] != slots:
                return {**pending, "reason": "审核没有逐一覆盖名单中的全部角色"}
            for check, identity in zip(checks, members, strict=True):
                check["sample_id"] = identity
            count_ok = result.visible_count == len(members)
            status = ("review" if not count_ok or any(c["status"] == "issue" for c in checks) else
                      "pending" if any(c["status"] == "uncertain" for c in checks) else "sampled")
            if not count_ok:
                checks.append({"sample_id": "cast-count", "status": "issue",
                               "evidence": f"群像应有 {len(members)} 位，实图辨认到 {result.visible_count} 位"})
            return {"status": status, "comparison_version": CAST_COMPARISON_VERSION,
                    "cast_reference": snapshot, "visible_count": result.visible_count,
                    "checks": checks, "reason": {"review": "群像人数或角色外形与原图不符",
                                                "pending": pending["reason"],
                                                "sampled": "群像人数和角色外形已逐对应核对"}[status]}
        except InterruptedError:
            raise
        except Exception as error:
            self.failure_message(project, error, stage="cast_reference_review", asset_id=asset.id)
            return pending
        finally:
            frame.unlink(missing_ok=True)

    async def review_output_media(self, project, episode, output):
        shots = episode.shots
        plan = delivery_sample_plan(shots)
        samples, context, cursor = [], [], 0
        for index, shot in enumerate(shots):
            context.append({"shot_id": shot.id, "order": shot.order, "start": cursor,
                            "end": cursor + shot.duration, "visual": shot.visual, "camera": shot.camera, "beat": shot.beat,
                            "narration": shot.narration, "start_state": shot.start_state,
                            "end_state": shot.end_state})
            if index in plan:
                samples.extend({"id": f"{shot.id}:{label}", "shot_id": shot.id,
                                "time": round(cursor + shot.duration * fraction, 3)}
                               for label, fraction in plan[index])
            cursor += shot.duration
        review = await self.review_visual_media(project, output, samples, {
            "kind": "output", "script": episode.script.model_dump(),
            "shots": context, "total_shots": len(shots), "sampled_shots": len(plan)})
        output["visual_review"] = review
        output.setdefault("delivery_checks", {})["visual_review"] = review["status"]
        owners = {s["id"]: s["shot_id"] for s in samples}
        orders = {shot.id: shot.order for shot in shots}
        return [{"kind": "visual", "blocking": False, "shot_id": owners[c["sample_id"]],
                 "order": orders[owners[c["sample_id"]]], "message": c["evidence"]
                 + ("；建议：" + c["fix"] if c["fix"] else "")}
                for c in review.get("checks", []) if c["status"] == "issue"]
