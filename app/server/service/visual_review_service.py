# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Bounded real-image review; missing capability and uncertain calls remain visible."""
import base64
import hashlib
import json

from app.domain.visual import VisualReview
from app.prompt import production as prompts
from app.server.service.async_io import run_io


class VisualReviewOperations:
    async def review_visual_media(self, project, artifact, samples, context):
        pending = {"status": "pending", "scope": "sampled_frames",
                   "reason": "当前文本模型未配置视觉审阅能力，画面与叙事仍需观看确认"}
        if self.settings.mode == "mock":
            return {**pending, "reason": "离线模式未调用视觉模型，画面与叙事仍需观看确认"}
        try:
            model_id, spec = self.settings.choose("text", project.brief)
            if not getattr(spec, "supports_vision", False):
                return pending
            path = await self.media.path_async(artifact["file"])
            # Read the actual file, including imported/replaced media; filenames alone
            # cannot establish that the previous review still applies.
            def digest():
                with path.open("rb") as stream:
                    return hashlib.file_digest(stream, "sha256").hexdigest()
            fingerprint = hashlib.sha256(json.dumps({
                "version": 1, "media": await run_io(digest), "samples": samples, "context": context,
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
                    await self.media.run(*args, "-i", path, "-frames:v", 1,
                                         "-vf", "scale=768:768:force_original_aspect_ratio=decrease",
                                         "-q:v", 3, frame)
                    data = await run_io(frame.read_bytes)
                    images.append("data:image/jpeg;base64," + base64.b64encode(data).decode("ascii"))
                finally:
                    frame.unlink(missing_ok=True)
            prompt = prompts.render("production/visual_review.md",
                                    context=json.dumps(context, ensure_ascii=False),
                                    samples=json.dumps(samples, ensure_ascii=False))
            if context.get("kind") == "reference":
                prompt += "\n" + prompts.load("production/reference_visual_review.md")
            result = await self.text(project, prompt, VisualReview, {}, model_code=model_id, images=images)
            if [check.sample_id for check in result.checks] != [s["id"] for s in samples]:
                raise ValueError("视觉审阅没有逐张对应真实抽帧，不能标记通过")
            checks = [check.model_dump() for check in result.checks]
            status = ("review" if any(c["status"] == "issue" for c in checks) else
                      "pending" if any(c["status"] == "uncertain" for c in checks) else "sampled")
            return {"status": status, "scope": "sampled_frames", "fingerprint": fingerprint,
                    "model_id": model_id, "model_version": spec.model_version,
                    "samples": samples, "checks": checks,
                    "reason": ("抽帧仍有不确定项，请观看确认" if status == "pending" else
                               "抽样画面未发现明确异常；完整动作、音画同步与故事效果仍需观看确认"
                               if status == "sampled" else "抽样画面发现问题，请查看证据并局部修改")}
        except Exception as error:
            # The generated file survives optional review failure. GenerationOperations
            # retains receipts/unknown POSTs, so continuation cannot silently repay it.
            return {**pending, "reason": self.failure_message(project, error, stage="visual_review")}

    async def review_reference_media(self, project, asset, artifact):
        if artifact.get("file"):
            artifact["visual_review"] = await self.review_visual_media(
                project, artifact, [{"id": asset.id, "time": None}],
                {"kind": "reference", "name": asset.name, "type": asset.kind,
                 "visual": asset.visual_prompt, "invariants": asset.invariants,
                 "revision_feedback": artifact.get("revision_feedback", asset.feedback),
                 "project": json.loads(prompts.context(project)), "source": project.brief.source,
                 "intended_frame": artifact.get("prompt"),
                 "contract": artifact.get("reference_contract")})
        else:
            artifact["visual_review"] = {"status": "pending", "reason": "没有可检查的实际图片"}
        await run_io(self.save, project)

    async def review_output_media(self, project, episode, output):
        shots = episode.shots
        # At most six evenly distributed shots, two frames each. Report exactly
        # what was sampled; this is never a claim to have watched a full video.
        selected = {round(i * (len(shots) - 1) / (min(6, len(shots)) - 1))
                    for i in range(min(6, len(shots)))} if len(shots) > 1 else {0}
        samples, context, cursor = [], [], 0
        for index, shot in enumerate(shots):
            context.append({"shot_id": shot.id, "order": shot.order, "start": cursor,
                            "end": cursor + shot.duration, "visual": shot.visual,
                            "narration": shot.narration, "start_state": shot.start_state,
                            "end_state": shot.end_state})
            if index in selected:
                samples.extend({"id": f"{shot.id}:{label}", "shot_id": shot.id,
                                "time": round(cursor + shot.duration * fraction, 3)}
                               for label, fraction in (("start", 0.15), ("end", 0.85)))
            cursor += shot.duration
        review = await self.review_visual_media(project, output, samples, {
            "kind": "output", "script": episode.script.model_dump(),
            "shots": context, "total_shots": len(shots), "sampled_shots": len(selected)})
        output["visual_review"] = review
        output.setdefault("delivery_checks", {})["visual_review"] = review["status"]
        owners = {s["id"]: s["shot_id"] for s in samples}
        orders = {shot.id: shot.order for shot in shots}
        return [{"kind": "visual", "blocking": False, "shot_id": owners[c["sample_id"]],
                 "order": orders[owners[c["sample_id"]]], "message": c["evidence"]
                 + ("；建议：" + c["fix"] if c["fix"] else "")}
                for c in review.get("checks", []) if c["status"] == "issue"]
