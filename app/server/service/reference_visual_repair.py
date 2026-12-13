# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""One evidence-driven correction per unconfirmed main reference."""
from copy import deepcopy

from app.domain.frame import Frame, compile_frame
from app.server.service.async_io import run_io


def visual_repair_fixes(record):
    review = record.get("visual_review") or {}
    if review.get("status") != "review":
        return []
    return list(dict.fromkeys(check["fix"].strip() for check in review.get("checks", [])
                              if check.get("status") == "issue" and (check.get("evidence") or "").strip()
                              and (check.get("fix") or "").strip()))


def can_repair_reference(asset):
    record = asset.reference
    return (not asset.approved and not asset.cast and not record.get("imported")
            and record.get("status") == "ready" and bool(record.get("file") and record.get("prompt"))
            and (record.get("visual_repair") or {}).get("status") in {None, "running"}
            and bool(visual_repair_fixes(record)))


def visual_correction_prompt(correction, limit):
    fixes = "；".join(correction["fixes"])
    if correction.get("source"):
        prompt = ("只修复输入图中已核实的画面差异：" + fixes + "。"
                  "保持与修正无关的主体特征、姿态、构图、场景、光线和画幅。输出一张完整的单帧图。")
    else:
        prompt = ("本次只纠正以下可见问题：" + fixes + "。其余要求仍须保留。\n" + correction["base_prompt"])
    if len(prompt) > limit:
        raise ValueError("参考图自动修复要求超出当前模型的提示长度")
    return prompt


async def repair_visual_reference(service, project, job, asset, spec):
    if service.settings.mode == "mock" or not can_repair_reference(asset):
        return
    original = asset.reference
    state = original.setdefault("visual_repair", {"status": "running", "candidate": {}})
    candidate = state["candidate"]
    if candidate.get("status") == "submitting" and not candidate.get("url"):
        state["status"] = "request_unknown"
        await run_io(service.save, project)
        return

    async def finish(status):
        state["status"] = status
        await run_io(service.save, project)

    try:
        await run_io(service.checkpoint, job, f"{asset.name}：正在自动修复已发现的画面差异")
        if not candidate:
            contract = deepcopy(original.get("reference_contract") or {})
            base = original["prompt"]
            if contract.get("frame"):
                base, _ = compile_frame(Frame.model_validate(contract["frame"]), spec.max_prompt_chars,
                                        contract.get("variation", ""),
                                        revision_feedback=contract.get("revision_feedback", ""),
                                        silhouette=(contract.get("form") or {}).get("silhouette", ""))
            correction = {"fixes": visual_repair_fixes(original), "base_prompt": base}
            if spec.provider == "seedream" and getattr(spec, "max_reference_images", 0):
                correction["source"] = original["file"]
            prompt = visual_correction_prompt(correction, spec.max_prompt_chars)
            for key in ("local_edit_source", "local_edit_regions", "local_edit_box"):
                contract.pop(key, None)
            candidate.update(prompt=prompt, reference_contract={**contract, "visual_correction": correction},
                             **({"revision_feedback": original["revision_feedback"]}
                                if original.get("revision_feedback") else {}))
            await run_io(service.save, project)

        correction = candidate["reference_contract"]["visual_correction"]
        references = None
        if correction.get("source") and not candidate.get("url") and candidate.get("status") != "ready":
            data = await service.reference_edit_pixels(correction["source"])
            if not data:
                await finish("unavailable")
                return
            references = [data]
        if candidate.get("status") != "ready":
            # Use the standard receipt, but don't loop through unrelated content-rejection repair.
            await service.image(project, candidate, candidate["prompt"], f"reference:{asset.id}:visual-repair",
                                references=references)
        if (not candidate.get("file") or candidate["file"] == original["file"]
                or (original.get("sha256") and candidate.get("sha256") == original["sha256"])):
            await finish("unresolved")
            return
        await run_io(service.checkpoint, job, f"{asset.name}：正在复检自动修复后的图片")
        if not candidate.get("visual_review"):
            await service.review_reference_media(project, asset, candidate)
        verdict = (candidate.get("visual_review") or {}).get("status")
        if verdict != "sampled":
            await finish("unresolved" if verdict == "review" else "unverified")
            return
        await run_io(service.checkpoint, job, f"{asset.name}：新版参考图复检通过")
        await run_io(service.invalidate_reference_storyboards, project, asset)
    except InterruptedError:
        raise
    except Exception as error:
        service.failure_message(project, error, stage="reference_visual_repair", asset_id=asset.id)
        if candidate.get("url") and candidate.get("status") != "ready":
            # Only download the existing receipt when the user continues.
            await finish("running")
        else:
            await finish("request_unknown" if candidate.get("status") == "submitting" else "unavailable")
        return

    previous = {key: value for key, value in original.items() if key != "visual_repair"}
    asset.preparation.setdefault("reference_history", []).append({
        "reason": "自动修复参考图，复检通过", "reference": previous, "variants": deepcopy(asset.variants)})
    asset.preparation.pop("accepted_reference", None)
    asset.variants = []
    # Preserve the live Asset reference dict used by the stage and archive the previous image.
    original.clear()
    original.update(candidate, visual_repair={"status": "fixed"})
    await run_io(service.save, project)
