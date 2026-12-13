# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Targeted reference regeneration with durable receipts and optional single-shot continuation."""
import json
import hashlib
import asyncio
import base64
import mimetypes
import re

from app.domain import Stage
from app.domain.asset_visuals import shot_asset_image
from app.server.service.cast_reference import human_accepted_production_reference
from app.domain.errors import Pending, TextSubmissionUnconfirmed
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.server.service.image_recovery_service import ImagePromptRepair
from app.server.service.reference_visual_repair import visual_repair_fixes
from app.storage.errors import Conflict
from app.utils.time import now
from app.model.provenance import portrait_image_model, account_signature
from app.model.providers.image_error import confirmed_image_rejection

VISUAL_REFERENCE_REPAIR_REQUIRED = "分镜参考图与确认内容不一致。请在质检区选择「修复参考图并复查」；分镜与已完成内容保留。"
VISUAL_REFERENCE_REPAIR_UNVERIFIED = "新参考图尚未通过画面复核。请查看质检区的对应素材和检查依据；原图与分镜保留。"
VISUAL_REFERENCE_VISION_REQUIRED = "修复分镜参考图需要支持图片输入的文本模型复核。请在制作设置中选择可用的视觉模型后继续。"
IMAGE_REPAIR_VERB = r"^\s*(?:重绘|重做|重(?:新)?生成|替换|更换|修复|redraw\b|regenerate\b|replace\b|rebuild\b)"


class StoryboardReferencePending(ValueError):
    """A local reference problem must not revoke other shots' technical checks."""


def storyboard_reference_repair_authorized(job):
    payload = job.get("payload", {})
    return payload.get("repair_rejected_references") is True or (
        job.get("stage") == Stage.STORYBOARD
        and payload.get("storyboard_operation") == "repair"
        and payload.get("confirm_after_repair") is True)


class ReferenceOperations:
    QUALITY_REFERENCE_LIMIT = 2
    REFERENCE_REPAIR_EXHAUSTED = "参考图自动修复已停止：当前输入没有可用的新替代图，请在镜头处理面板更换参考图；已完成内容保留。"

    @staticmethod
    def image_only_repair_fix(asset_id, issue, fix):
        """Resolve the repair subject, independently of the reviewer's category label."""
        if (issue.get("category") not in {"identity", "execution"} or issue.get("cut_conflict")
                or not isinstance(fix, str) or not re.match(IMAGE_REPAIR_VERB, fix, re.I)):
            return False
        subject = re.split(r"[:：；;。]", fix, maxsplit=1)[0]
        token = rf"(?<![\w-]){re.escape(asset_id)}(?![\w-])"
        if re.search(r"(?:同时|并且?|also|and)\s*(?:改|调整|修改|重写|replace|edit|rewrite).{0,12}"
                     r"(?:分镜|镜头描述|旁白|台词|shot description|storyboard|dialogue|narration)", fix, re.I):
            return False
        if explicit := issue.get("reference_asset_id"):
            return explicit == asset_id and bool(re.search(token, subject) or re.search(
                r"参考图|原图|替代图|变体|reference\s+(?:image|photo)|variant", subject, re.I))
        return bool(re.search(token, issue.get("location", "")) and re.search(token, subject))

    def storyboard_reference_repairs(self, project, shot):
        """Resolve visual work independently of how the text reviewer phrases the fix."""
        if shot.clip or shot.remote or shot.preflight.get("reference_block"):
            return {}
        repairs = {}
        issues = shot.preflight.get("technical_issues", [])
        if not shot.preflight:
            # A model/settings migration can invalidate preflight while leaving the
            # already recorded repair directions and original image evidence intact.
            episode = next((e for e in project.episodes if any(s.id == shot.id for s in e.shots)), None)
            state = episode.storyboard_draft.get("quality_optimization", {}) if episode else {}
            if state.get("status") in {"needs_edit", "reference_recheck"}:
                issues = [d for d in state.get("directions", []) if d.get("status") != "resolved"
                          and shot.id in d.get("target_shot_ids", [])]
        for issue in issues:
            if issue.get("category") not in {"identity", "execution"} or issue.get("cut_conflict"):
                continue
            fixes = issue.get("original_requested_fixes") or issue.get("requested_fixes") or [issue.get("fix", "")]
            for aid in shot.asset_ids:
                matched = [f for f in fixes if self.image_only_repair_fix(aid, issue, f)]
                image_only = bool(matched) and len(matched) == len(fixes)
                # Older reviews bundled "change the shot OR replace the image" into a
                # single instruction. Never forward that instruction to either model.
                # Recover the image part using the actual image review, not its prose.
                mixed = not image_only and issue.get("reference_asset_id") == aid
                if not (image_only or mixed):
                    continue
                asset = next((a for a in project.assets if a.id == aid), None)
                index = shot.asset_variants.get(aid)
                if not asset or index is not None and not 0 <= index < len(asset.variants):
                    continue
                base = shot_asset_image(asset, index)
                key = self.reference_snapshot(aid, base, project)["key"]
                image = shot.reference_overrides.get(key, base)
                if mixed:
                    if human_accepted_production_reference(project, asset, image):
                        continue
                    if shot.request.get("_model_id") in self.settings.models:
                        spec = self.settings.models[shot.request["_model_id"]]
                        if shot.continuity == "continue" and spec.reference_mode == "first_frame":
                            continue
                        try:
                            if not any(
                                    ref_aid == aid and self.reference_fingerprint(record)
                                    == self.reference_fingerprint(image)
                                    for ref_aid, record in self.video_reference_records(project, shot)):
                                continue
                        except ValueError:
                            continue  # Capability planning must establish the input first.
                    matched = [f"修复参考图 {aid}：{fix}" for fix in visual_repair_fixes(image)]
                remaining = [fix for fix in matched
                             if not self.settled_reference_issue(project, shot, key, asset, image, issue, fix)]
                if not remaining:
                    continue
                # A text review alone does not establish an image defect.
                observation = image.get("visual_review", {})
                if observation.get("status") == "sampled":
                    if set(remaining).issubset(image.get("storyboard_verified_fixes", [])):
                        continue
                    # Older receipts did not copy the reviewed instructions onto
                    # an adopted image. Match the receipt to the bound bytes first.
                    if key in shot.reference_overrides and any(
                            identity.startswith(key + ":") and slot.get("status") == "ready"
                            and self.reference_fingerprint(slot.get("image", {})) == self.reference_fingerprint(image)
                            and all(f"；{fix}；" in f"；{slot.get('required', '')}；" for fix in remaining)
                            for identity, slot in shot.reference_optimization.get("storyboard_visual_repairs", {}).items()):
                        continue
                observed = [c["evidence"] for c in observation.get("checks", [])
                            if c.get("status") == "issue" and c.get("evidence")]
                confirmed = observation.get("status") == "review" and bool(observed)
                target = repairs.setdefault(key, {"asset_id": aid, "name": asset.name, "source": image,
                                                  "fixes": [], "evidence": [], "confirmed": confirmed})
                if mixed:
                    target["mixed_review"] = True
                target["fixes"].extend(fix for fix in remaining if fix not in target["fixes"])
                for evidence in (issue.get("evidence"), *observed):
                    if isinstance(evidence, str) and evidence and evidence not in target["evidence"]:
                        target["evidence"].append(evidence)
        return repairs

    @staticmethod
    def retire_mixed_reference_directions(episode, shot, aid):
        """Discard the old text/image compromise; the changed shot needs a fresh review."""
        shot.preflight.pop("stall_fingerprint", None)
        state = episode.storyboard_draft.setdefault("quality_optimization", {})
        token = rf"(?<![\w-]){re.escape(aid)}(?![\w-])"
        state["directions"] = [
            direction for direction in state.get("directions", [])
            if not (set(direction.get("target_shot_ids", [])) == {shot.id}
                    and (direction.get("reference_asset_id") == aid or any(
                        re.search(r"(?:替换|更换|replace)\s*" + token, fix, re.I)
                        for fix in direction.get("original_requested_fixes", []))))]
        for key in ("convergence", "stalled_scope", "feedback"):
            state.pop(key, None)
        state["rounds"] = 0

    def superseded_mixed_reference_assets(self, project, shot):
        """Old reviews could cite a rejected variant even when video uses the master."""
        if (shot.clip or shot.remote or shot.preflight.get("status") != "blocked"
                or shot.request.get("_model_id") not in self.settings.models
                or (shot.preflight.get("structural_review_version") or 0) >= self.QUALITY_STRUCTURAL_REVIEW_VERSION):
            return set()
        try:
            actual = {(aid, self.reference_fingerprint(record))
                      for aid, record in self.video_reference_records(project, shot)}
        except ValueError:
            return set()
        stale = set()
        for issue in shot.preflight.get("technical_issues", []):
            aid = issue.get("reference_asset_id")
            index = shot.asset_variants.get(aid)
            if (aid not in shot.asset_ids or index is None or issue.get("cut_conflict")
                    or self.image_only_repair_fix(aid, issue, issue.get("fix"))):
                continue
            asset = self.asset(project, aid)
            if 0 <= index < len(asset.variants):
                variant = asset.variants[index]
                if (visual_repair_fixes(variant)
                        and (aid, self.reference_fingerprint(variant)) not in actual):
                    stale.add(aid)
        return stale

    def accepted_reference_art_direction(self, project, asset, image, issue, fix):
        return (self.image_only_repair_fix(asset.id, issue, fix)
                and human_accepted_production_reference(project, asset, image))

    def settled_reference_issue(self, project, shot, key, asset, image, issue, fix):
        if self.accepted_reference_art_direction(project, asset, image, issue, fix):
            return True
        if not self.image_only_repair_fix(asset.id, issue, fix):
            return False
        if image.get("visual_review", {}).get("status") == "sampled" and fix in image.get("storyboard_verified_fixes", []):
            return True
        identity = f"{key}:{self.reference_fingerprint(image)}"
        receipt = self.storyboard_reference_receipt(
            project, shot.reference_optimization.get("storyboard_visual_repairs", {}).get(identity, {}), identity)
        # A targeted review finding the original sufficient settles the image request.
        # An old, general visual review or a receipt for different requirements does not.
        return (receipt.get("source_review", {}).get("status") == "sampled"
                and (fix in receipt.get("fixes", []) or fix == receipt.get("required")))

    def accepted_reference_issue(self, project, episode, issue):
        """Dismiss an image-only request only if it is settled in every affected shot."""
        fix = issue.get("fix") or ""
        candidates = [a for a in project.assets if self.image_only_repair_fix(a.id, issue, fix)]
        targets = self.quality_location_shot_ids(episode, issue.get("location", ""))
        if len(candidates) != 1 or not targets:
            return False
        asset = candidates[0]
        for shot in episode.shots:
            if shot.id not in targets:
                continue
            if asset.id not in shot.asset_ids:
                return False
            index = shot.asset_variants.get(asset.id)
            if index is not None and not 0 <= index < len(asset.variants):
                return False
            base = shot_asset_image(asset, index)
            key = self.reference_snapshot(asset.id, base, project)["key"]
            image = shot.reference_overrides.get(key, base)
            if not self.settled_reference_issue(project, shot, key, asset, image, issue, fix):
                return False
        return True

    def approved_storyboard_reference_fallback(self, project, shot, key, target):
        """Prefer the approved master to redrawing an ordinary, flagged camera variant."""
        aid, variant = target["asset_id"], target["source"]
        if (key in shot.reference_overrides or ":variant:" not in key or not target["confirmed"]
                or variant.get("replacement_job_id") or (variant.get("reference_contract") or {}).get("variant_brief")):
            return None
        asset = self.asset(project, aid)
        master = asset.reference
        if not human_accepted_production_reference(project, asset, master):
            return None
        try:
            model_id, _ = self.choose_shot_video_model(project, shot)
            probe = shot.model_copy(update={"reference_overrides": {**shot.reference_overrides, key: master}})
            if any(ref["key"] == key for ref in self.rejected_video_references(project, probe, model_id)):
                return None
        except ValueError:
            return None  # The normal capability/configuration checks handle this separately.
        return master

    async def restore_approved_storyboard_references(self, project, episode, targets, job):
        changed = False
        for shot in targets:
            for key, target in self.storyboard_reference_repairs(project, shot).items():
                if master := self.approved_storyboard_reference_fallback(project, shot, key, target):
                    shot.reference_overrides[key] = master
                    if target.get("mixed_review"):
                        self.retire_mixed_reference_directions(episode, shot, target["asset_id"])
                    changed = True
        if changed:
            episode.storyboard_draft.setdefault("quality_optimization", {})["status"] = "reference_recheck"
            await run_io(self.save, project)
            await run_io(self.checkpoint, job, f"第 {episode.script.number} 集：问题变体已回退到确认过的主图，继续复查分镜")
        return changed

    async def storyboard_reference_image_input(self, source, spec):
        if spec.provider != "seedream" or not spec.max_reference_images or not source.get("file"):
            return None
        try:
            path = await self.media.path_async(source["file"])
            mime = mimetypes.guess_type(path.name)[0]
            if mime not in {"image/png", "image/jpeg", "image/webp"} or path.stat().st_size > 8 * 1024 * 1024:
                return None
            data = await run_io(path.read_bytes)
            if source.get("sha256") and hashlib.sha256(data).hexdigest() != source["sha256"]:
                return None
            return [f"data:{mime};base64," + base64.b64encode(data).decode("ascii")]
        except (KeyError, OSError, ValueError):
            return None

    def storyboard_reference_repair_cards(self, project, shot):
        receipts = shot.reference_optimization.get("storyboard_visual_repairs", {})
        cards = []
        for key, target in self.storyboard_reference_repairs(project, shot).items():
            if self.approved_storyboard_reference_fallback(project, shot, key, target):
                cards.append({"asset_id": target["asset_id"], "name": target["name"], "status": "ready_to_repair",
                              "fixes": target["fixes"], "evidence": target["evidence"], "slot": key, "retryable": True})
                continue
            identity = f"{key}:{self.reference_fingerprint(target['source'])}"
            slot = self.storyboard_reference_receipt(project, receipts.get(identity, {}), identity)
            record = slot.get("image", {})
            provider_rejected = shot.reference_optimization.get("storyboard_visual_rejections", {}).get(identity)
            cards.append({
                "asset_id": target["asset_id"], "name": target["name"], "fixes": target["fixes"],
                "evidence": target["evidence"], "slot": key,
                "status": ("rejected" if provider_rejected or slot.get("status") == "rejected" or record.get("status") == "failed"
                           else "submission_unknown" if record.get("status") == "submitting"
                           else "pending" if slot.get("status") == "pending"
                           else "ready_to_repair"),
                "repair_issue": ("video_reference_rejected" if provider_rejected else slot.get("repair_issue")
                                 or ("generation_failed" if record.get("status") == "failed" else None)),
                "review_target": slot.get("review_target"),
                "retryable": slot.get("repair_issue") not in {
                    "source_uncertain", "candidate_uncertain", "review_request_unknown", "review_format"},
                "findings": [c["evidence"] for c in (slot.get("source_review", {}) if slot.get("review_target") == "source"
                             else record.get("visual_review", {})).get("checks", [])
                             if c.get("status") in {"issue", "uncertain"} and c.get("evidence")],
            })
        return cards

    @staticmethod
    def storyboard_reference_receipt(project, slot, identity):
        if owner_id := slot.get("shared_owner"):
            owner = next((s for e in project.episodes for s in e.shots if s.id == owner_id), None)
            if owner is not None:
                if receipt := owner.reference_optimization.get("storyboard_visual_repairs", {}).get(identity):
                    return receipt
            # A missing owner leaves an unverified request, not a fresh one.
            return {"image": {"status": "submitting"}}
        return slot

    async def repair_storyboard_reference_quality(self, project, episode, targets, job):
        """Keep paid image receipts per slot and publish only independently reviewed replacements."""
        if await self.restore_approved_storyboard_references(project, episode, targets, job):
            return True
        work = [(shot, key, target) for shot in targets
                for key, target in self.storyboard_reference_repairs(project, shot).items()]
        if not work:
            return False
        episode.storyboard_draft["reference_recovery_job_id"] = job["id"]
        await run_io(self.save, project)
        if not storyboard_reference_repair_authorized(job):
            return False
        _, text_spec = self.settings.choose("text", project.brief)
        vision = {}
        if self.settings.mode == "real" and not text_spec.supports_vision:
            # Use an available visual verifier for this check only; the project's
            # chosen writing model and image model remain the same.
            choices = [(key, spec) for key, spec in self.settings.models.items()
                       if spec.kind == "text" and spec.supports_vision
                       and self.settings.configured(spec) and spec.unit_price > 0]
            if not choices:
                raise StoryboardReferencePending(VISUAL_REFERENCE_VISION_REQUIRED)
            vision["model_code"] = self.settings.preferred_choice(choices)[0]
        image_id, spec = self.settings.choose("image", project.brief)
        unresolved = False
        source_cleared = False
        groups = {}
        unknown = set()
        for shot, key, target in work:
            identity = f"{key}:{self.reference_fingerprint(target['source'])}"
            local = shot.reference_optimization.get("storyboard_visual_repairs", {}).get(identity)
            receipt = self.storyboard_reference_receipt(project, local or {}, identity)
            image = receipt.get("image", {})
            if image.get("status") == "submitting":
                unknown.add(identity)
            # Existing receipts own their original contract; only combine new requests.
            group = (identity, local.get("shared_owner", shot.id) if local is not None else None)
            groups.setdefault(group, []).append((shot, key, target))
        for (identity, receipt_owner), members in groups.items():
            if identity in unknown:
                continue
            shot, key, target = members[0]
            asset = self.asset(project, target["asset_id"])
            source = target["source"]
            owner = shot.reference_optimization.setdefault("storyboard_visual_repairs", {})
            slot = self.storyboard_reference_receipt(project, owner.get(identity, {}), identity)
            fixes = list(dict.fromkeys(fix for _, _, member in members for fix in member["fixes"]))
            if not slot:
                required = "；".join(fixes)
                framing = (source.get("reference_contract") or {}).get("variation", "")
                prompt = (
                    f"生成单张参考图，只表现「{asset.name}」，无分屏、无字幕。"
                    f"必须兑现的修复：{required}\n固定特征：{asset.invariants}\n"
                    f"原设计：{asset.visual_prompt}\n原取景：{framing}\n项目风格：{project.brief.style}")
                if len(prompt) > spec.max_prompt_chars:
                    # Drop supporting context before ever truncating the correction itself.
                    prompt = f"单张参考图：{asset.name}。必须兑现：{required}\n固定特征：{asset.invariants}"
                if len(prompt) > spec.max_prompt_chars:
                    for member, _, _ in members:
                        member.reference_optimization.setdefault("storyboard_visual_repairs", {})[identity] = {
                            "image": {}, "status": "rejected", "repair_issue": "prompt_capacity"}
                    await run_io(self.save, project)
                    unresolved = True
                    continue
                slot = owner[identity] = {"image": {}, "prompt": prompt, "required": required, "fixes": fixes,
                                          "image_model": image_id, "image_version": spec.model}
                for member, _, _ in members[1:]:
                    member.reference_optimization.setdefault("storyboard_visual_repairs", {})[identity] = {
                        "shared_owner": shot.id}
                await run_io(self.save, project)
            record = slot["image"]
            if record.get("status") == "failed" or slot.get("status") == "rejected":
                unresolved = True
                continue
            if not slot.get("source_confirmed"):
                if not source.get("file"):
                    slot.update(status="rejected", repair_issue="source_unavailable")
                    unresolved = True
                    await run_io(self.save, project)
                    continue
                observed = await self.review_visual_media(
                    project, source, [{"id": asset.id, "time": None}],
                    {"kind": "reference", "name": asset.name, "type": asset.kind,
                     "revision_focus": slot["required"], "invariants": asset.invariants,
                     "review_rule": "只核对修复要求列出的差异：现有图已满足则 clear，实际缺失且可指出画面证据才标 issue。"},
                    **vision)
                if observed.get("status") != "review" or not any(
                        c.get("status") == "issue" and c.get("evidence") for c in observed.get("checks", [])):
                    clear = observed.get("status") == "sampled"
                    issue = (None if clear else observed.get("issue")
                             or ("source_uncertain" if observed.get("checks") else "source_unverified"))
                    slot.update(status="source_clear" if clear else "pending",
                                repair_issue=issue, review_target="source", source_review=observed)
                    source_cleared |= clear
                    unresolved |= not clear
                    await run_io(self.save, project)
                    continue
                slot["source_confirmed"] = True
                slot.pop("repair_issue", None)
                slot.pop("review_target", None)
                slot.pop("source_review", None)
                await run_io(self.save, project)
            if record.get("status") not in {"generated", "ready"} and (
                    slot["image_model"], slot["image_version"]) != (image_id, spec.model):
                slot.update(status="pending", repair_issue="image_model_changed")
                await run_io(self.save, project)
                unresolved = True
                continue
            await run_io(self.checkpoint, job, f"第 {episode.script.number} 集镜头 {shot.order}："
                         f"修复参考图「{asset.name}」，通过画面复核后才替换")
            try:
                references = (None if record.get("url") or record.get("status") == "ready"
                              else await self.storyboard_reference_image_input(source, spec))
                await self.image(project, record, slot["prompt"], f"storyboard_reference:{receipt_owner or shot.id}:{identity}",
                                 references=references)
            except (InterruptedError, Pending):
                raise
            except Exception:
                if record.get("status") == "generated" and record.get("url"):
                    slot.update(status="pending", repair_issue="candidate_download")
                    await run_io(self.save, project)
                    unresolved = True
                    continue
                if record.get("status") != "failed":
                    if record.get("status") == "submitting":
                        unknown.add(identity)
                        continue
                    raise
                unresolved = True
                continue
            if self.reference_fingerprint(record) == self.reference_fingerprint(source):
                slot["status"] = "rejected"
                slot["repair_issue"] = "unchanged"
            else:
                review = await self.review_visual_media(
                    project, record, [{"id": asset.id, "time": None}],
                    {"kind": "reference", "name": asset.name, "type": asset.kind,
                     "revision_focus": slot["required"], "invariants": asset.invariants,
                     "visual": asset.visual_prompt,
                   "review_rule": "逐项检查实际画面是否兑现修复要求并保留固定特征；无法确认必须标为 uncertain。"},
                    **vision)
                record["visual_review"] = review
                slot["status"] = {"sampled": "ready", "review": "rejected"}.get(review["status"], "pending")
                if slot["status"] == "ready":
                    slot.pop("repair_issue", None)
                    slot.pop("review_target", None)
                else:
                    slot["review_target"] = "candidate"
                    slot["repair_issue"] = (
                        "candidate_mismatch" if slot["status"] == "rejected" else review.get("issue")
                        or ("candidate_uncertain" if review.get("checks") else "candidate_unverified"))
            await run_io(self.save, project)
            if slot["status"] != "ready":
                unresolved = True
                continue
            for member, slot_key, member_target in members:
                if not set(member_target["fixes"]).issubset(slot.get("fixes", member_target["fixes"])):
                    unresolved = True
                    continue
                model_id, _ = self.choose_shot_video_model(project, member)
                probe = member.model_copy(update={"reference_overrides": {**member.reference_overrides, slot_key: record}})
                if any(ref["key"] == slot_key for ref in self.rejected_video_references(project, probe, model_id)):
                    rejected = member.reference_optimization.setdefault("storyboard_visual_rejections", {})
                    rejected[identity] = True
                    unresolved = True
                    continue
                member.reference_overrides[slot_key] = {**record,
                    "storyboard_verified_fixes": slot.get("fixes", member_target["fixes"])}
                if member_target.get("mixed_review"):
                    self.retire_mixed_reference_directions(episode, member, member_target["asset_id"])
            # Don't erase other unresolved observations for this shot while processing its remaining slots.
            episode.storyboard_draft.setdefault("quality_optimization", {})["status"] = "reference_recheck"
            await run_io(self.save, project)
        if unknown or unresolved:
            report = [{"shot_id": shot.id, "order": shot.order,
                       "references": self.storyboard_reference_repair_cards(project, shot)}
                      for shot in targets]
            await run_io(self.checkpoint, job, f"第 {episode.script.number} 集：已记录待处理的参考图",
                         reference_report={"episode": episode.script.number,
                                           "shots": [row for row in report if row["references"]]})
        if unknown:
            raise TextSubmissionUnconfirmed("参考图请求结果待核实；核实前不会再次提交")
        if unresolved:
            raise StoryboardReferencePending(VISUAL_REFERENCE_REPAIR_UNVERIFIED)
        if source_cleared:
            episode.storyboard_draft.setdefault("quality_optimization", {})["status"] = "reference_recheck"
            await run_io(self.save, project)
        return True

    def reference_needs_optimization(self, shot, reference):
        replacement = shot.reference_overrides.get(reference["key"])
        return not replacement or self.reference_fingerprint(replacement) == reference.get("fingerprint")

    def reference_repair_targets(self, shot):
        error = shot.remote.get("error") or {}
        if shot.clip or not isinstance(error, dict) or error.get("kind") != "input_image_rejected":
            raise ValueError("此镜头没有需要自动优化的被拒绝参考图")
        references = error.get("references") or ([error["reference"]] if error.get("reference") else
                                                 shot.remote.get("reference_inputs", []))
        return [ref for ref in references if isinstance(ref, dict) and ref.get("asset_id") and ref.get("key")]

    def located_quality_reference(self, project, shot, video, reference):
        """Spend on a slot only when the rejection identifies its input."""
        def matches(ref):
            return ref.get("fingerprint") == reference["fingerprint"]

        error = shot.remote.get("error") or {}
        explicit = error.get("references") or ([error["reference"]] if error.get("reference") else [])
        if any(matches(ref) for ref in explicit):
            return True
        return any((item.get("provider"), item.get("model")) == (video.provider, video.model)
                   and item.get("localized", len(item.get("inputs", [])) == 1)
                   and any(matches(ref) for ref in item.get("inputs", []))
                   for item in project.video_reference_rejections)

    async def repair_quality_reference_slot(self, project, shot, reference, video, job):
        """Authorize at most one automatic repair per slot and video model across clicks."""
        key = reference["key"]
        owner = shot.reference_optimization
        attempts = owner.setdefault("quality_attempts", {})
        identity = f"{video.provider}:{video.model}:{key}"
        slot = attempts.get(identity)
        image_id, image = self.settings.choose("image", project.brief)
        text_id, text = self.settings.choose("text", project.brief)
        if (self.settings.mode == "real" and video.provider == "seedance"
                and (not portrait_image_model(image) or not account_signature(image)
                     or account_signature(image) != account_signature(video))):
            raise ValueError("写实人像优化需要同账号的 Seedream 5.0 Flash 或 Pro 文生图模型或可用人像资产")
        if slot is None:
            if sum(attempt.get("operation_job_id") == job["id"]
                   for episode in project.episodes for target in episode.shots
                   for attempt in target.reference_optimization.get("quality_attempts", {}).values()
                   ) >= self.QUALITY_REFERENCE_LIMIT:
                raise ValueError(self.REFERENCE_REPAIR_EXHAUSTED)
            slot = {"reference": reference, "image": {}, "operation_job_id": job["id"],
                    "image_model": image_id, "image_version": image.model,
                    "text_model": text_id, "text_version": text.model}
            attempts[identity] = slot
            await run_io(self.save, project)
        elif (slot["reference"]["fingerprint"] != reference["fingerprint"] or slot.get("status") == "ready"
              or slot.get("unusable")
              or slot.get("status") == "blocked" and not slot["image"].get("url")):
            if slot["image"].get("status") == "submitting" and not slot["image"].get("url"):
                raise TextSubmissionUnconfirmed("参考图请求结果待核实；核实前不会再次提交")
            raise ValueError(self.REFERENCE_REPAIR_EXHAUSTED)
        state = {"slots": {key: slot}}
        payload = {k: slot[k] for k in ("image_model", "image_version", "text_model", "text_version")}
        try:
            await self.repair_reference_images(project, job, shot, {
                **payload, "references": [reference], "quality_repair": True}, state)
        except Exception:
            prompt = slot.get("text_prompt")
            text_key = hashlib.sha256((prompt + ImagePromptRepair.__name__).encode()).hexdigest() if prompt else None
            if (slot["image"].get("status") == "submitting" and not slot["image"].get("url")
                    or project.text_cache.get(text_key, {}).get("status") == "submitting"):
                raise TextSubmissionUnconfirmed("参考图请求结果待核实；核实前不会再次提交") from None
            raise
        owner.setdefault("slots", {})[key] = slot
        owner["prompt_version"] = 2
        await run_io(self.save, project)

    async def repair_quality_video_inputs(self, project, job, numbers, *, shot_ids=None):
        """Fix the actual rejected inputs before allowing a fresh video submission."""
        if not self.has_video_reference_rejections(project):
            return False, []
        # Resolve existing uncertain video requests before buying any replacements.
        if any(s.remote.get("status") == "submitting" and not s.clip
               for n in numbers for s in self.episode(project, n).shots):
            return False, []
        changed, errors = False, []
        paid = job.get("payload", {}).get("repair_rejected_references") is True
        for number in numbers:
            episode = self.episode(project, number)
            for shot in episode.shots:
                confirmed = self.confirmed_reference_rejection(shot)
                if (shot_ids and shot.id not in shot_ids) or shot.clip or (shot.remote and not confirmed):
                    continue
                affected = bool(confirmed or shot.preflight.get("reference_block"))
                try:
                    model_id, video = self.choose_shot_video_model(project, shot)
                    rejected = self.rejected_video_references(project, shot, model_id)
                    if not rejected and not confirmed:
                        continue
                    affected = True
                    if await self.reuse_accepted_video_references(project, shot, model_id, rejected):
                        shot.preflight = {}
                        await run_io(self.save, project)
                        await run_io(self.checkpoint, job, f"第 {number} 集镜头 {shot.order}："
                                     "已复用通过视频生成的替代参考图，无需重新生图")
                        changed = True
                    if paid and not any(isinstance(error, TextSubmissionUnconfirmed) for error in errors):
                        for ref in self.rejected_video_references(project, shot, model_id):
                            if ref.get("asset_id") and self.located_quality_reference(project, shot, video, ref):
                                await self.repair_quality_reference_slot(project, shot, ref, video, job)
                                changed = True
                    await self.check_preflight_references(project, episode, [shot], job)
                    if not paid or not confirmed or shot.preflight.get("reference_block"):
                        continue
                    # Never reissue unchanged rejected bytes, even after a model change.
                    rejected_receipt = self.reference_repair_targets(shot)
                    current = {self.reference_fingerprint(record)
                               for _, record in self.video_reference_records(project, shot, model_id)}
                    if not rejected_receipt or any(ref.get("fingerprint") in current for ref in rejected_receipt):
                        continue
                    await self.prepare_video_retry(project, episode, shot, job)
                    previous = dict(shot.remote)
                    shot.remote = {}
                    await run_io(self.video_retry_notice, job, "reference_repaired",
                                 f"第 {number} 集镜头 {shot.order}：被拒参考图已更换并通过预检，继续制作",
                                 project=project, previous=previous)
                    changed = True
                except InterruptedError:
                    raise
                except (Pending, TextSubmissionUnconfirmed) as error:
                    errors.append(error)
                except Exception as error:
                    if affected:
                        errors.append(error)
        return changed, errors

    def optimize_video_reference(self, id, number, shot_id, request, key):
        if not request.allow_paid_retry:
            raise ValueError("请确认自动优化参考图和继续制作可能产生模型费用")
        if not key or len(key) > 150:
            raise ValueError("请提供 1–150 字符的 Idempotency-Key")
        previous_jobs = self.jobs(id)
        for previous in previous_jobs:
            if previous["key"] == key:
                original = previous["payload"]
                if (original.get("video_operation") != "optimize_reference"
                        or original.get("shot_ids") != [shot_id]
                        or previous["episode_numbers"] != [number]
                        or original.get("requested_reference_key") != request.reference_key
                        or original.get("restore_style", False) != request.restore_style
                        or original.get("resume_video") != request.resume_video):
                    raise Conflict("同一幂等键不能提交不同任务")
                return previous
        project = self.project(id)
        _, shot = self.recovery_shot(project, number, shot_id)
        model_id, video = self.choose_shot_video_model(project, shot)
        local_rejection = not shot.remote and not shot.clip and shot.preflight.get("reference_block")
        if local_rejection:
            references = self.rejected_video_references(project, shot, model_id)
            if any(not ref.get("asset_id") or not self.located_quality_reference(project, shot, video, ref)
                   for ref in references):
                raise ValueError("供应商未能定位可自动更换的参考图，请在镜头面板选择合适的替代图")
        else:
            references = self.reference_repair_targets(shot)
        if request.reference_key:
            all_references = references
            references = [ref for ref in references if ref["key"] == request.reference_key]
            if request.resume_video and any(
                    ref["key"] != request.reference_key and self.reference_needs_optimization(shot, ref)
                    for ref in all_references):
                raise ValueError("自动继续制作前需要优化本镜头全部被拒参考图")
        elif not request.restore_style:
            references = [ref for ref in references if self.reference_needs_optimization(shot, ref)]
        image_id, image = self.settings.choose("image", project.brief)
        text_id, text = self.settings.choose("text", project.brief)
        privacy = "PrivacyInformation" in shot.remote.get("error", {}).get("code", "")
        if (self.settings.mode == "real" and (privacy or local_rejection) and video.provider == "seedance"
                and (not portrait_image_model(image) or not account_signature(image)
                     or account_signature(image) != account_signature(video))):
            raise ValueError("写实人像优化需要同账号的 Seedream 5.0 Flash 或 Pro 文生图模型或可用人像资产")
        content = {"references": references, "image_model": image_id, "image_version": image.model,
                   "text_model": text_id, "text_version": text.model,
                   "restore_style": request.restore_style, "prompt_version": 2,
                   "requested_reference_key": request.reference_key,
                   "resume_video": request.resume_video, "allow_paid_retry": True,
                   "previous_remote": dict(shot.remote)}
        if local_rejection:
            self.validate_stage(project, Stage.VIDEO, [number])
            content.update(local_rejection=True, quality_repair=True)
        payload = {"stage": Stage.VIDEO.value, "episode_numbers": [number], "shot_ids": [shot.id],
                   "video_operation": "optimize_reference", **content}
        for previous in reversed(previous_jobs):
            comparable = {k: v for k, v in previous["payload"].items() if k != "retry_started"}
            # A new authorized click must not silently return a finished failure.
            # Exact-key replays above remain idempotent; saved provider receipts
            # still protect execution from submitting unknown paid requests again.
            if (comparable == payload and previous["status"] in {"queued", "running"}
                    and not previous.get("cancel_requested")):
                return previous
        if not references:
            raise ValueError("被拒绝的参考图已替换，请重新提交此镜头")
        for ref in references:
            self.asset(project, ref["asset_id"])
        return self.queue_video_operation(project, number, shot, "optimize_reference", key, **content)

    async def execute_reference_optimization(self, project, job):
        payload = job["payload"]
        episode, shot = self.recovery_shot(project, job["episode_numbers"][0], payload["shot_ids"][0])
        state = shot.reference_optimization
        if state.get("job_id") == job["id"] and state.get("status") == "completed":
            return
        if payload.get("prompt_version", 1) < 2:
            raise ValueError("旧参考图优化方案已停用；已保存图片保留，请按项目风格重新优化")
        if state.get("job_id") != job["id"]:
            if shot.remote != payload["previous_remote"] or shot.clip:
                raise Conflict("镜头任务已更新，请查看最新进度")
            if payload.get("local_rejection"):
                model_id, _ = self.choose_shot_video_model(project, shot)
                current = {(ref["key"], ref["fingerprint"])
                           for ref in self.rejected_video_references(project, shot, model_id)}
                if any((ref["key"], ref["fingerprint"]) not in current for ref in payload["references"]):
                    raise Conflict("镜头参考图已更新，请查看最新进度")
            state = {"job_id": job["id"], "status": "optimizing", "slots": {}, "started_at": now(),
                     "quality_attempts": state.get("quality_attempts", {}),
                     "prompt_version": payload.get("prompt_version", 1)}
            shot.reference_optimization = state
            await run_io(self.save, project)
        if (payload.get("local_rejection") and not payload.get("restore_style")
                and not shot.remote and not shot.clip and not state["slots"]):
            model_id, _ = self.choose_shot_video_model(project, shot)
            current = {(ref["key"], ref["fingerprint"]) for ref in payload["references"]}
            rejected = [ref for ref in self.rejected_video_references(project, shot, model_id)
                        if (ref["key"], ref["fingerprint"]) in current]
            if await self.reuse_accepted_video_references(project, shot, model_id, rejected):
                shot.preflight = {}
                await run_io(self.save, project)
                await run_io(self.checkpoint, job, "已复用通过视频生成的替代参考图，无需重新生图")
        await self.repair_reference_images(project, job, shot, payload, state)
        if payload["resume_video"]:
            if not state.get("continuation_notified"):
                state["continuation_notified"] = True
                await run_io(self.save, project)
                await run_io(self.checkpoint, job, "参考图已保存，正在预检并继续制作此镜头")
            if payload.get("local_rejection"):
                await self.execute({**job, "payload": {**payload, "video_operation": "generate"}})
                project = await run_io(self.project, project.id)
                episode, shot = self.recovery_shot(project, job["episode_numbers"][0], payload["shot_ids"][0])
                state = shot.reference_optimization
            else:
                await self.execute_video_retry(project, shot, job)
            if not shot.clip:
                raise Pending("此镜头视频结果仍在确认，已保存优化后的参考图")
            if all(s.clip for s in episode.shots):
                # Reuse the regular export stage, including saved audio/subtitles and output history.
                self.mark_export_pending(episode)
                await run_io(self.save, project)
                export_job = {**job, "stage": Stage.EDIT.value,
                              "payload": {**payload, "video_operation": "reference_export"}}
                await self.execute(export_job)
                project = await run_io(self.project, project.id)
                _, shot = self.recovery_shot(project, episode.script.number, shot.id)
                state = shot.reference_optimization
        state["status"] = "completed"
        await run_io(self.save, project)
        await run_io(self.checkpoint, job, "此镜头参考图已自动优化；其他镜头与已完成产物保留")

    async def repair_reference_images(self, project, job, shot, payload, state):
        """Prepare replacements with durable slot receipts; never submit video here."""
        # Completed slots and generated URLs survive worker restarts; no new request for saved results.
        errors = []
        prepared = []
        selected = set()
        # Check every old receipt before buying text or images for any slot.
        for reference in payload["references"]:
            slot = state["slots"].get(reference["key"], {})
            record = slot.get("image", {})
            prompt = slot.get("text_prompt")
            text_key = hashlib.sha256((prompt + ImagePromptRepair.__name__).encode()).hexdigest() if prompt else None
            if (record.get("status") == "submitting" and not record.get("url")
                    and not confirmed_image_rejection(record)
                    or project.text_cache.get(text_key, {}).get("status") == "submitting"):
                raise TextSubmissionUnconfirmed("参考图请求结果待核实；核实前不会再次提交")
        for reference in payload["references"]:
            key = reference["key"]
            if key in selected:
                continue
            selected.add(key)
            slot = state["slots"].setdefault(key, {"reference": reference, "image": {},
                                                  "previous_image": dict(shot.reference_overrides.get(key, {}))})
            if slot.get("status") == "ready":
                continue
            if not payload.get("restore_style") and not self.reference_needs_optimization(shot, reference):
                slot.update(status="ready", image=dict(shot.reference_overrides[key]))
                await run_io(self.save, project)
                continue
            asset = self.asset(project, reference["asset_id"])
            record = slot["image"]
            await run_io(self.checkpoint, job, f"{asset.name}：正在自动优化被拒绝的参考图，原图保留")
            try:
                current_image, image_spec = self.settings.choose("image", project.brief)
                if current_image != payload["image_model"] or image_spec.model != payload["image_version"]:
                    raise ValueError("模型配置已变更，请恢复原配置后续跑")
                if "prompt" not in slot:
                    text_spec = self.settings.models[payload["text_model"]]
                    if text_spec.model != payload["text_version"]:
                        raise ValueError("模型配置已变更，请恢复原配置后续跑")
                    index = reference.get("variant_index")
                    original = shot.reference_overrides.get(key) or (asset.reference if index is None else asset.variants[index])
                    context = {"asset": asset.model_dump(include={"id", "kind", "name", "description",
                                                                 "visual_prompt", "invariants"}),
                               "shot": shot.model_dump(include={"visual", "camera", "start_state", "end_state"}),
                               "original_prompt": original.get("prompt") or asset.visual_prompt,
                               "rejection_code": shot.remote.get("error", {}).get("code"),
                               "max_prompt_chars": self.settings.models[payload["image_model"]].max_prompt_chars}
                    from app.server.service.reference_prompt_service import frame_anchor_candidates, frame_sources
                    context["sources"] = frame_sources(project, asset, shot.visual)
                    context["anchor_candidates"] = frame_anchor_candidates(project)
                    if payload.get("quality_repair") and asset.kind == "scene":
                        context["reference_role"] = (
                            "只生成场景环境参考，保留已确认的地点、布景、主要道具和项目风格；"
                            "角色形象由独立人物素材提供，场景图不出现人物、人脸、倒影或人物照片。")
                    prompt = slot.get("text_prompt")
                    if not prompt:
                        prompt = prompts.render("production/reference_repair.md", request=prompts.context(project),
                                                content=json.dumps(context, ensure_ascii=False))
                        slot["text_prompt"] = prompt
                        await run_io(self.save, project)
                    revised, contract = await self.prepare_image_repair(
                        project, asset, slot, prompt, image_spec.max_prompt_chars,
                        model_code=payload["text_model"], script=shot.visual)
                    if revised == context["original_prompt"].strip():
                        slot["unusable"] = True
                        raise ValueError("参考图片自动适配未产生有效修改，请调整素材描述或导入参考图")
                    slot["prompt"] = revised
                    record["reference_contract"] = contract
                    # This generation is adaptation round one; at most one further image repair is allowed.
                    record["auto_repair"] = {"round": 1, "prompt": revised,
                                            "original_prompt": context["original_prompt"], "attempts": []}
                    await run_io(self.save, project)
                prepared.append((reference, slot, asset))
            except Exception as error:
                slot.update(status="blocked", message=self.failure_message(project, error, shot_id=shot.id))
                state["status"] = "blocked"
                await run_io(self.save, project)
                if record.get("status") == "submitting" or not record or isinstance(error, TextSubmissionUnconfirmed):
                    raise
                errors.append(error)

        # Prepare text serially before parallel writes; all image receipts and fees share one lock.
        work = iter(prepared)
        state_lock = asyncio.Lock()
        stopped = asyncio.Event()

        async def generate(reference, slot, asset):
            key, record = reference["key"], slot["image"]
            try:
                await self.image_with_recovery(project, job, asset, record, slot["prompt"],
                                               f"reference_optimization:{slot.get('operation_job_id', job['id'])}:{key}",
                                               repair_model_code=payload["text_model"], state_lock=state_lock)
                async with state_lock:
                    await publish(reference, slot, asset)
            except Exception as error:
                # Signal before waiting for the archive lock so a finishing sibling cannot claim more work.
                if record.get("status") == "submitting" or not record or isinstance(error, TextSubmissionUnconfirmed):
                    stopped.set()
                async with state_lock:
                    slot.update(status="blocked", message=self.failure_message(project, error, shot_id=shot.id))
                    state["status"] = "blocked"
                    await run_io(self.save, project)
                errors.append(error)

        async def publish(reference, slot, asset):
            key, record = reference["key"], slot["image"]
            if self.settings.mode == "real" and not record.get("file"):
                raise ValueError("参考图片自动适配未完成，请导入参考图后继续")
            if self.reference_fingerprint(record) == reference.get("fingerprint"):
                slot["unusable"] = True
                raise ValueError("参考图仍是已拒绝版本；自动优化没有产生新的图片")
            if payload.get("quality_repair"):
                # A new file is insufficient if its exact bytes have already been rejected.
                video_id, _ = self.choose_shot_video_model(project, shot)
                probe = shot.model_copy(update={"reference_overrides": {**shot.reference_overrides, key: record}})
                if any(ref["key"] == key for ref in self.rejected_video_references(project, probe, video_id)):
                    slot["unusable"] = True
                    raise ValueError("参考图仍是已拒绝版本；自动优化没有产生可用的新图片")
            shot.reference_overrides[key] = {**record, "reference_fingerprint": self.reference_fingerprint(record)}
            shot.preflight = {}
            slot["status"] = "ready"
            await run_io(self.save, project)
            await run_io(self.checkpoint, job, f"{asset.name}：新参考图已保存，仅替换此镜头")

        async def worker():
            while not stopped.is_set():
                item = next(work, None)
                if item is None:
                    return
                await generate(*item)

        workers = [asyncio.create_task(worker())
                   for _ in range(min(len(prepared), self.settings.max_inflight_images))]
        if workers:
            try:
                await asyncio.wait(workers)
            except BaseException:
                for task in workers:
                    task.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
                raise
            for task in workers:
                task.result()
        if errors:
            raise errors[0]
        if state.get("status") != "ready":
            state["status"] = "ready"
            await run_io(self.save, project)
