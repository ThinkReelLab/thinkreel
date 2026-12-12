# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Generate and review one replacement without changing the active reference."""

from app.server.service.async_io import run_io
from app.server.service.reference_prompt_service import variant_image_prompt, variant_labels, variant_uses_image
from app.storage.errors import Conflict


class VariantOperations:
    def variant_target(self, project, asset_id, index):
        asset = self.asset(project, asset_id)
        if index < 0 or index >= len(asset.variants) or asset.variants[index].get("status") != "ready":
            raise ValueError("请选择一张已完成的变体")
        return asset, asset.variants[index]

    @staticmethod
    def variant_source(record):
        return [record.get(key) for key in ("sha256", "file", "prompt", "replacement_job_id")]

    @staticmethod
    def variant_bindings(project, asset_id, index):
        affected = [(episode, shot) for episode in project.episodes for shot in episode.shots
                    if shot.asset_variants.get(asset_id) == index]
        if any(shot.remote or shot.clip for _, shot in affected):
            raise Conflict("该变体已用于提交或完成的镜头，原图需要保留；可在项目新版本中重做")
        return affected

    def check_variant_rebuild(self, project, asset_id, index, job_id=None):
        asset, original = self.variant_target(project, asset_id, index)
        self.variant_bindings(project, asset_id, index)
        draft = asset.preparation.get("variant_candidates", {}).get(str(index), {})
        if draft.get("job_id") != job_id and draft.get("image", {}).get("status") in {
                "submitting", "generated", "adapting", "repairing"}:
            raise Conflict("上一次变体重做尚有未恢复的请求，请先在任务记录中处理该任务；原图仍可使用")
        return asset, original, draft

    def resume_variant(self, project_id, asset_id, index, job_id):
        project = self.project(project_id)
        _, _, draft = self.check_variant_rebuild(project, asset_id, index, job_id)
        image = draft.get("image", {})
        if draft.get("job_id") != job_id or image.get("status") not in {"generated", "adapting", "repairing"}:
            raise Conflict("没有可继续的变体任务，原图仍可使用")
        job = self.storage.get("jobs", job_id)
        if job["project_id"] != project_id or job["payload"].get("asset_ids") != [asset_id] \
                or job["payload"].get("variant_index") != index:
            raise Conflict("任务与选中的变体不匹配")
        return self.retry(job_id)

    async def execute_variant_rebuild(self, project, job):
        payload = job["payload"]
        asset_id, index = payload["asset_ids"][0], payload["variant_index"]
        asset, original, draft = self.check_variant_rebuild(project, asset_id, index, job["id"])
        _, spec = self.settings.choose("image", project.brief)
        if draft.get("job_id") != job["id"]:
            frame = original.get("reference_contract", {}).get("frame") or \
                asset.reference.get("reference_contract", {}).get("frame")
            prompt, contract = variant_image_prompt(asset, index, spec, frame_data=frame)
            label = variant_labels(asset.kind, project.brief.content_language == "en")[index]
            draft = {"job_id": job["id"], "source": self.variant_source(original),
                     "image": {"label": label, "reference_contract": contract}}
            asset.preparation.setdefault("variant_candidates", {})[str(index)] = draft
        else:
            if draft["source"] != self.variant_source(original):
                raise Conflict("原变体已更新，请刷新后重新选择；当前变体仍可使用")
            image = draft["image"]
            prompt = image.get("prompt") or variant_image_prompt(
                asset, index, spec, frame_data=image["reference_contract"].get("frame"))[0]
        image = draft["image"]
        await run_io(self.checkpoint, job, f"{asset.name}：重做变体 {index + 1}，保留原图")
        references = None
        if not image.get("url") and image.get("status") not in {"ready", "submitting"} \
                and variant_uses_image(asset.kind, spec):
            url = await run_io(self.media.remote_url, asset.reference)
            references = [url] if url else None
        await self.image_with_recovery(project, job, asset, image, prompt,
                                       f"variant-candidate:{asset_id}:{index}:{job['id']}",
                                       references=references)
        if not image.get("visual_review"):
            await self.review_reference_media(project, asset, image)

    def apply_variant(self, project_id, asset_id, index, job_id):
        project = self.project(project_id)
        self.editable(project)
        asset, original = self.variant_target(project, asset_id, index)
        if original.get("replacement_job_id") == job_id:
            return project
        drafts = asset.preparation.get("variant_candidates", {})
        draft = drafts.get(str(index), {})
        candidate = draft.get("image", {})
        if draft.get("job_id") != job_id or candidate.get("status") != "ready" \
                or draft.get("source") != self.variant_source(original):
            raise Conflict("候选图尚未就绪或原图已变更，请刷新后重新对照")
        if not candidate.get("file") and not candidate.get("mock"):
            raise ValueError("候选图尚未保存，原图仍可使用")
        if candidate.get("sha256") and candidate["sha256"] in {original.get("sha256"), asset.reference.get("sha256")}:
            raise ValueError("候选图与原变体或主参考图是同一文件，请重新生成候选")
        affected = self.variant_bindings(project, asset_id, index)
        asset.variants[index] = {
            **candidate, "replacement_job_id": job_id,
            "previous_image": {key: original[key] for key in ("file", "url", "sha256") if key in original},
        }
        del drafts[str(index)]
        if not drafts:
            asset.preparation.pop("variant_candidates", None)
        for episode, shot in affected:
            shot.preflight = {}
            episode.preflight = {}
        self.save(project)
        return project
