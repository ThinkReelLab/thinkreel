# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""项目操作与制作服务入口；阶段执行和模型调用分别维护。

Project operations and production service entry point; maintain stage execution and model calls
separately.
"""
from app.server.service.generation_service import GenerationOperations
from app.server.service.production_stages import StageOperations
from app.server.service.narration_service import NarrationOperations
from app.server.service.narration_voice_service import NarrationVoiceOperations
from app.server.service.video_recovery_service import VideoRecoveryOperations
from app.server.service.reference_service import ReferenceOperations
from app.server.service.creative_quality_service import CreativeQualityOperations
from app.server.service.production_preflight_service import ProductionPreflightOperations
from app.server.service.subtitle_service import SubtitleOperations
from app.server.service.model_selection_service import ModelSelectionOperations
from app.server.service.video_remake_service import VideoRemakeOperations
from app.server.service.montage_service import remake_requires_original_job
from app.server.service.editing_service import EditingOperations
from app.domain.narration import estimate_narration, needs_voice, voice_window
from app.media.transcription import NativeTranscriber
from app.server.service.audio_export_service import AudioExportOperations
from app.server.service.speech_plan_service import SpeechPlanOperations
from app.server.service.script_revision_service import ScriptRevisionOperations
from app.server.service.image_recovery_service import ImageRecoveryOperations
from app.server.service.storyboard_capability_service import StoryboardCapabilityOperations
from app.server.service.storyboard_plan_service import StoryboardPlanOperations
from app.server.service.storyboard_recovery_service import StoryboardRecoveryOperations
from app.server.service.visual_review_service import VisualReviewOperations
from app.server.service.reference_prompt_service import ReferencePromptOperations
from app.server.service.reference_script_service import ReferenceScriptOperations
from app.server.service.variant_service import VariantOperations
from app.server.service.project_edit_service import ProjectEditOperations
from app.server.service.production_revision_service import ProductionRevisionOperations
from app.domain.errors import Pending as Pending
from datetime import datetime, timezone
import json
from copy import deepcopy

from app.domain import Brief, Episode, Project, ScriptCandidate, Stage, EpisodeNarrationUpdate, uid
from app.domain.asset_visuals import appearance_revision, variant_master_source, variants_complete
from app.domain.production_scope import scoped_assets, shot_assets
from app.media.processor import MediaProcessor
from app.storage.local_store import Conflict
from app.server.service.media_service import MediaRegistry
from app.server.service.cast_reference import (
    CAST_COMPARISON_VERSION, CAST_REFRESH_REASON, CAST_REVIEW_REQUIRED, CAST_VISION_REQUIRED,
    cast_confirmation_key, cast_reference_state, cast_refresh_block, cast_refresh_targets,
    cast_sources,
)
from app.storage.production_store import production_store


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def artifact_changes(previous, current):
    """只保留变动的制作字段，避免每次保存镜头时复制全剧和文本缓存。

    Retain only changed production fields to avoid copying the whole script and text cache on every
    shot save.
    """
    changes, removed = {}, []

    def walk(old, new, path):
        if old == new:
            return
        if isinstance(old, dict) and isinstance(new, dict):
            for key in new:
                target = path + [key]
                if key not in old:
                    changes["/".join(target)] = new[key]
                else:
                    walk(old[key], new[key], target)
            removed.extend("/".join(path + [key]) for key in old if key not in new)
        elif isinstance(old, list) and isinstance(new, list):
            for index, value in enumerate(new):
                target = path + [str(index)]
                if index < len(old):
                    walk(old[index], value, target)
                else:
                    changes["/".join(target)] = value
            removed.extend("/".join(path + [str(i)]) for i in range(len(old) - 1, len(new) - 1, -1))
        else:
            changes["/".join(path)] = new

    excluded = {"text_cache", "ledger", "revision", "reserved_cny"}
    walk({k: v for k, v in previous.items() if k not in excluded},
         {k: v for k, v in current.items() if k not in excluded}, [])
    return {"changes": changes, "removed": removed}


class ProductionService(GenerationOperations, StageOperations, ProductionRevisionOperations, StoryboardRecoveryOperations, VariantOperations, NarrationOperations, NarrationVoiceOperations, VideoRecoveryOperations, ReferenceOperations,
                        CreativeQualityOperations, ProductionPreflightOperations, SubtitleOperations, AudioExportOperations,
                        SpeechPlanOperations, ScriptRevisionOperations, StoryboardCapabilityOperations, ImageRecoveryOperations,
                        StoryboardPlanOperations, ModelSelectionOperations, VideoRemakeOperations, EditingOperations,
                        VisualReviewOperations, ReferencePromptOperations, ReferenceScriptOperations, ProjectEditOperations):
    def __init__(self, storage, settings):
        self.storage = production_store(storage, settings)
        self.settings = settings
        root = (settings.persistence.media_path or settings.data_dir / "media")
        self.media = MediaProcessor(root)
        self.media.registry = MediaRegistry(self.media.root, self.storage, settings.persistence.media)
        self.transcriber = NativeTranscriber(settings.data_dir / "models/whisper")

    def list_projects(self):
        return self.storage.project_summaries()

    def clone(self, id):
        brief = self.project(id).brief.model_copy(deep=True)
        brief.title = brief.title[:110] + "（新版本）"
        return self.create(brief)

    def notes(self, id):
        self.project(id)
        return self.storage.query("production_notes", filters={"project_id": id})

    def latest_strategy(self, id, before=None):
        notes = self.storage.query("production_notes", filters={"project_id": id, "kind": "strategy"})
        if before:
            notes = [n for n in notes if n.get("created_at", "") <= before]
        return max(notes, key=lambda n: (n.get("created_at", ""), n["id"])) if notes else None

    def script_strategy_changed(self, id):
        """比较实际剧本任务开始时的完整策略；空跑任务不能成为新基线。

        Compare the complete strategy at actual script-task start; empty tasks cannot establish a new
        baseline.
        """
        jobs = [j for j in self.jobs(id)
                if j["stage"] in {Stage.SCRIPT.value, Stage.AUTO.value}
                and j.get("payload", {}).get("script_operation") not in {"revise", "revise_options"}]
        generating = [j for j in jobs if any(
            "编写第" in e.get("message", "") or "编写三个剧本初稿" in e.get("message", "")
            for e in j.get("events", []))]
        baseline = min(generating or jobs, key=lambda j: (j["created_at"], j["id"])) if jobs else None
        if not baseline:
            return False
        latest = self.latest_strategy(id)
        original = self.latest_strategy(id, baseline["created_at"])
        return bool(latest) and latest.get("content") != (original.get("content") if original else None)

    def new_script_version(self, id, *, direction=""):
        """继承制作要求和最新完整策略，旧产物与费用留在原项目。

        Inherit production requirements and the latest complete strategy; old artifacts and costs remain
        in the original project.
        """
        strategy = self.latest_strategy(id)
        project = self.clone(id)
        if direction:
            content = {"revision_direction": direction}
            if strategy:
                content["previous_strategy"] = strategy["content"]
            self.save_note(project.id, "strategy", content)
        elif strategy:
            self.save_note(project.id, "strategy", strategy["content"])
        return project

    def submit_script_direction(self, id, direction, key):
        """Use the existing selected-direction pipeline without asking for sample pitches."""
        from app.domain import EpisodeScript, Submit

        project = self.project(id)
        direction = direction.strip()
        if not key or len(key) > 150:
            raise ValueError("请提供有效 Idempotency-Key")
        if not direction or len(direction) > 4000:
            raise ValueError("请填写不超过 4000 字的剧本方向")
        for existing in self.jobs(id):
            if existing["key"] == key:
                if existing["payload"].get("fixed_script_direction") != direction:
                    raise Conflict("同一幂等键不能提交不同剧本方向")
                return existing
        self.editable(project)
        if (project.selected_script or project.candidates or project.script_choice
                or project.script_draft or project.assets or project.episodes
                or any(c.get("status") in {"submitting", "received", "invalid"}
                       for c in project.text_cache.values() if c.get("schema") in
                       {"ScriptOptions", "ScriptResult", "EpisodeScript", "CreativeReview"})):
            raise Conflict("当前已有已选方向、完整稿或待恢复文本；请修订当前稿或恢复原任务")
        option = ScriptCandidate(id=uid(), title=project.brief.title, rationale=direction,
                                 episodes=[EpisodeScript(number=1, title=project.brief.title,
                                                         synopsis=direction, script=direction,
                                                         hook=project.brief.title)])
        project.script_options.append(option)
        project.script_choice = option.id
        job = self.new_job(project, Submit(stage=Stage.SCRIPT), key, [])
        job["payload"]["script_choice"] = option.id
        job["payload"]["fixed_script_direction"] = direction
        self.save(project, [("jobs", job, None)])
        return job

    def creative_notes(self, id, before=None):
        """最近一份内容策略供后台创作使用；限制长度，保留显式截断标记。

        Use the latest content strategy for background creation; bound its length and retain an explicit
        truncation marker.
        """
        note = self.latest_strategy(id, before)
        if not note:
            return []
        content = note.get("content")
        content = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        return [{"id": note["id"], "content": content[:8000], "truncated": len(content) > 8000}]

    async def import_reference(self, id, asset_id, url, allow_paid_retry=False):
        project = self.project(id)
        self.editable(project)
        self.reference_editable(project)
        self.check_asset_reset(self.asset(project, asset_id), allow_paid_retry)
        self.reset_reference_planning(project, self.asset(project, asset_id), allow_paid_retry)
        reference = await self.media.download(url, ".png")
        project = self.project(id)
        self.editable(project)
        self.reference_editable(project)
        asset = self.asset(project, asset_id)
        self.apply_imported_reference(project, asset, reference, allow_paid_retry)
        self.save(project)
        return project

    def project(self, id):
        project = Project.model_validate(self.storage.get("projects", id))
        pending = self.script_text_request(project)
        if pending and project.text_cache[pending[0]]["status"] == "submitting":
            try:
                origin = self.storage.get("jobs", pending[1].get("job_id", ""))
            except KeyError:
                origin = {}
            if project.text_cache[pending[0]].get("failure") or origin.get("status") in {"failed", "cancelled"}:
                project.script_draft = pending[1]
                project.script_draft.update(
                    pending_input_key=pending[0], quality_status="needs_repair",
                    quality_message="审稿未返回完整结果，最后有效修订已保留；请使用本集审稿恢复入口。")
        for episode in project.episodes:
            optimization = episode.storyboard_draft.get("quality_optimization", {})
            if optimization.get("status") in {"paused", "needs_edit"}:
                optimization["message"] = self.quality_pause_message(optimization)
            self.quality_text_key(project, episode)
        return project

    def save(self, project, extra_writes=()):
        expected = project.revision
        next_revision = expected + 1
        body = project.model_dump()
        body["revision"] = next_revision
        if hasattr(self.storage, "commit"):
            # 制作修订与中间产物清单同事务保存；供应商请求和账本也在快照内。
            # Save production revisions and intermediate artifact manifests in one transaction; snapshots also
            # include provider requests and ledgers.
            previous = self.storage.get("projects", project.id)
            snapshot = {"id": f"{project.id}:{next_revision}", "revision": 0,
                        "project_id": project.id, "project_revision": next_revision,
                        "base_revision": expected, "created_at": now(),
                        "content": artifact_changes(previous, body)}
            writes = [("projects", body, expected), ("artifacts", snapshot, None), *extra_writes]
            try:
                self.storage.get("artifacts", f"{project.id}:{expected}")
            except KeyError:
                # 旧版本项目第一次修订时补上基线，后续增量有完整起点。
                # Add a baseline on the first revision of legacy projects to give later increments a complete
                # starting point.
                baseline = {"id": f"{project.id}:{expected}", "revision": 0,
                            "project_id": project.id, "project_revision": expected,
                            "base_revision": None, "created_at": now(), "content": artifact_changes({}, previous)}
                writes.append(("artifacts", baseline, None))
            self.storage.commit(writes)
        else:
            if extra_writes:
                raise ValueError("恢复任务需要事务存储")
            self.storage.save("projects", body, expected)
        project.revision = next_revision

    def artifacts(self, id):
        """按项目返回不可变增量修订，初始快照加变更路径可追溯中间产物。

        Return immutable incremental revisions per project; the initial snapshot and changed paths trace
        intermediate artifacts.
        """
        self.project(id)
        return sorted(self.storage.query("artifacts", filters={"project_id": id}),
                      key=lambda a: a.get("project_revision", 0))

    def save_note(self, id, kind, content):
        self.project(id)
        note = {"id": uid(), "revision": 0, "project_id": id,
                "kind": kind, "content": content, "created_at": now()}
        self.storage.save("production_notes", note)
        return note

    def create(self, brief: Brief, *, resolve_requirements=True):
        from app.server.service.brief_service import resolve_brief
        brief = resolve_brief(brief) if resolve_requirements else brief
        self.settings.validate_brief(brief)
        project = Project(brief=brief, mode=self.settings.mode)
        body = project.model_dump()
        if hasattr(self.storage, "commit"):
            snapshot = {"id": f"{project.id}:0", "revision": 0, "project_id": project.id,
                        "project_revision": 0, "base_revision": None,
                        "created_at": now(), "content": artifact_changes({}, body)}
            self.storage.commit([("projects", body, None), ("artifacts", snapshot, None)])
        else:
            self.storage.save("projects", body)
        return project

    def jobs(self, project_id=None):
        return (self.storage.query("jobs", filters={"project_id": project_id}) if project_id
                else self.storage.list("jobs"))

    def pending_jobs(self):
        return self.storage.query("jobs", filters={"status": "queued"})

    def running_jobs(self):
        return self.storage.query("jobs", filters={"status": "running"})

    def editable(self, project):
        if any(j["status"] in {"queued", "running"} for j in self.jobs(project.id)):
            raise Conflict("项目有任务执行中，请等待完成或取消任务")

    @staticmethod
    def unproduced(project):
        if any(s.remote or s.clip or s.voice for e in project.episodes for s in e.shots):
            raise Conflict("项目已进入视频制作；修改剧本或素材请复制为新项目，以保存已生成作品")

    @staticmethod
    def reference_editable(project, asset_ids=None):
        # Storyboard review can produce narration before any video is submitted.
        produced = [e for e in project.episodes if any(s.remote or s.clip for s in e.shots)]
        if produced and asset_ids:
            # Only explicitly disjoint assets can be changed after another episode was filmed.
            related = [a for a in project.assets if a.id in asset_ids]
            forms = {a.form.identity for a in related if a.form}
            linked = {a.id for a in project.assets if set(a.cast).intersection(asset_ids)
                      or a.form and a.form.identity in forms}
            if all(a.episode_numbers and e.script.number not in a.episode_numbers
                   for a in related for e in produced) and not any(
                       shot_assets(s).intersection(set(asset_ids) | linked) for e in produced for s in e.shots):
                return
        if produced:
            raise Conflict("项目已进入视频制作；修改素材请复制为新项目，以保存已生成作品")

    def select_script(self, id, candidate_id):
        return self.request_script_selection(id, candidate_id)[0]

    def request_script_selection(self, id, candidate_id, key=None):
        from app.domain import Submit

        project = self.project(id)
        if key:
            if len(key) > 150:
                raise ValueError("请提供 1–150 字符的幂等键")
            for job in self.jobs(id):
                if job["key"] == key:
                    if job.get("payload", {}).get("script_choice") != candidate_id:
                        raise Conflict("同一幂等键不能选择不同剧本")
                    return project, job
        self.editable(project)
        self.unproduced(project)
        if project.script_options and not project.selected_script:
            if not any(c.id == candidate_id for c in project.script_options):
                raise ValueError("剧本初稿不存在")
            if project.script_choice != candidate_id:
                if project.script_choice:
                    project.script_alternates[project.script_choice] = {
                        "candidates": [c.model_dump() for c in project.candidates],
                        "draft": project.script_draft}
                restored = project.script_alternates.pop(candidate_id, {})
                project.candidates = [ScriptCandidate.model_validate(c)
                                      for c in restored.get("candidates", [])]
                project.script_draft = restored.get("draft", {})
                project.script_choice = candidate_id
            if self.script_text_request(project):
                # Restore the draft and expose its original request before charging for another attempt.
                self.save(project)
                return project, None
            job = self.new_job(project, Submit(stage=Stage.SCRIPT), key or uid(), [])
            job["payload"]["script_choice"] = candidate_id
            self.save(project, [("jobs", job, None)])
            return project, job
        candidate = next((s for s in project.candidates if s.id == candidate_id), None)
        if not candidate:
            raise ValueError("剧本候选不存在")
        self.validate_scripts(project, [candidate])
        project.selected_script = candidate_id
        project.script_draft = {}
        project.episodes = [Episode(script=e) for e in candidate.episodes]
        project.assets = []
        self.save(project)
        return project, None

    def import_script(self, id, candidate):
        project = self.project(id)
        self.editable(project)
        self.unproduced(project)
        self.validate_scripts(project, [candidate])
        project.candidates = [candidate]
        project.script_options = []
        project.script_choice = None
        project.script_alternates = {}
        project.script_draft = {}
        self.save(project)
        return self.select_script(id, candidate.id)

    @staticmethod
    def validate_scripts(project, candidates):
        ids = [c.id for c in candidates]
        if len(set(ids)) != len(ids):
            raise ValueError("候选剧本 id 必须唯一")
        for candidate in candidates:
            if [e.number for e in candidate.episodes] != list(range(1, project.brief.episodes + 1)):
                raise ValueError("剧本集数或连续编号不符合项目要求")

    def decide_asset(self, id, asset_id, decision):
        project = self.project(id)
        self.editable(project)
        self.reference_editable(project, [asset_id] if decision.approved else None)
        asset = self.asset(project, asset_id)
        self.apply_asset_decision(project, asset, decision)
        self.save(project)
        return project

    def confirm_assets(self, id, asset_ids):
        """Validate the entire batch before applying decisions and saving once."""
        from app.domain import Decision
        if not asset_ids or len(asset_ids) > 100 or len(set(asset_ids)) != len(asset_ids):
            raise ValueError("请提供 1–100 个不重复的素材 ID")
        project = self.project(id)
        self.editable(project)
        self.reference_editable(project, asset_ids)
        assets = [self.asset(project, asset_id) for asset_id in asset_ids]
        if any(asset.reference.get("status") != "ready" for asset in assets):
            raise ValueError("请先生成或导入可用的关键参考素材")
        pending = [asset for asset in assets if not asset.approved]
        flagged = [asset.name for asset in pending if asset.reference.get("visual_review", {}).get("status") == "review"]
        if flagged:
            raise ValueError("视觉审阅发现问题的参考素材请单独处理：" + "、".join(flagged[:3]))
        for asset in pending:
            self.apply_asset_decision(project, asset, Decision(approved=True))
        if pending:
            self.save(project)
        return project, len(pending)

    def revise_reference(self, id, asset_id, decision, key):
        """Save the edit and its scoped generation job in the same transaction."""
        from app.domain.commands import Submit
        if decision.approved:
            raise ValueError("重新生成素材需要修改要求")
        request = Submit(stage=Stage.REFERENCES, asset_ids=[asset_id])
        payload = request.model_dump(mode="json", exclude_none=True)
        for existing in self.jobs(id):
            if existing["key"] == key:
                if existing["payload"] != payload:
                    raise Conflict("同一幂等键不能提交不同任务")
                return self.project(id), existing
        if not key or len(key) > 150:
            raise ValueError("请提供 1–150 字符的 Idempotency-Key")
        project = self.project(id)
        self.editable(project)
        self.validate_stage(project, Stage.REFERENCES, [])
        asset = self.asset(project, asset_id)
        self.apply_asset_decision(project, asset, decision)
        job = self.new_job(project, request, key, [e.script.number for e in project.episodes])
        self.save(project, [("jobs", job, None)])
        return project, job

    def refresh_cast_reference(self, id, asset_id, key):
        from app.domain import Submit

        project = self.project(id)
        request = Submit(stage=Stage.REFERENCES, asset_ids=[asset_id])
        if not any(job["key"] == key for job in self.jobs(id)):
            asset = self.asset(project, asset_id)
            if (asset.cast and cast_reference_state(project, asset) == "unverified"
                    and (asset.reference.get("visual_review") or {}).get("status") == "review"
                    and all(member.approved for member in cast_sources(project, asset).values())):
                # An explicit rebuild can replace a completed rejected image. AUTO
                # still stops for a decision instead of repeatedly spending on it.
                return self.revise_reference(
                    id, asset_id, Decision(approved=False), key)[1]
            if not asset.cast or asset.id not in {a.id for a in cast_refresh_targets(project)}:
                raise Conflict("群像当前无法按最新版更新，请检查角色原图是否都已确认，或处理已提交的群像任务")
        return self.submit(id, request, key)

    def recheck_cast_reference(self, id, asset_id, key, *, expected_reference):
        from app.domain import Submit

        request = Submit(stage=Stage.REFERENCES, asset_ids=[asset_id])
        if any(job["key"] == key for job in self.jobs(id)):
            return self.submit(id, request, key)
        if not key or len(key) > 150:
            raise ValueError("请提供 1–150 字符的 Idempotency-Key")
        project = self.project(id)
        self.editable(project)
        self.validate_stage(project, Stage.REFERENCES, [])
        asset = self.asset(project, asset_id)
        record = asset.reference
        if not expected_reference or expected_reference != (record.get("sha256") or record.get("file")):
            raise Conflict("参考图版本已变更，请查看当前图片后再确认")
        if (not asset.cast or asset.approved or cast_reference_state(project, asset) != "unverified"
                or not all(member.approved for member in cast_sources(project, asset).values())):
            raise Conflict("群像当前无法单独复核，请检查是否仍使用已确认的最新版角色原图")
        if record["visual_review"].get("comparison_version") == CAST_COMPARISON_VERSION:
            raise Conflict("当前群像已完成独立复核，请按画面差异修改或重建")
        if project.mode != "mock" and not self.settings.choose("text", project.brief)[1].supports_vision:
            raise Conflict(CAST_VISION_REQUIRED)
        asset.preparation.setdefault("cast_review_history", []).append({
            "file": record.get("file"), "review": record.pop("visual_review")})
        job = self.new_job(project, request, key, [e.script.number for e in project.episodes])
        self.save(project, [("jobs", job, None)])
        return job

    def repair_reference_review(self, id, asset_id, key, *, expected_reference):
        from app.domain import Submit
        from app.server.service.reference_visual_repair import can_repair_reference

        project = self.project(id)
        request = Submit(stage=Stage.REFERENCES, asset_ids=[asset_id])
        if not any(job["key"] == key for job in self.jobs(id)):
            asset = self.asset(project, asset_id)
            record = asset.reference
            if not expected_reference or expected_reference != (record.get("sha256") or record.get("file")):
                raise Conflict("参考图版本已变更，请查看当前图片")
            if not can_repair_reference(asset):
                raise Conflict("这张图没有新的可自动修复项，请修改画面描述或导入替换图")
        return self.submit(id, request, key)

    def apply_asset_decision(self, project, asset, decision):
        if decision.approved and (not asset.reference or asset.reference.get("status") != "ready"):
            raise ValueError("请先生成或导入可用的关键参考素材")
        if decision.approved:
            current = asset.reference
            expected = decision.expected_reference
            if asset.cast and expected and expected.startswith("cast:"):
                if expected != cast_confirmation_key(project, asset):
                    raise Conflict("群像或角色原图版本已变更，请查看当前素材后再确认")
                current["cast_manual_approval"] = expected
            elif expected is not None and expected != (
                    current.get("sha256") or current.get("file") or current.get("url")):
                raise Conflict("参考图版本已变更，请查看当前图片后再确认")
            else:
                self.require_cast_reference(project, asset)
            if not asset.cast:
                if source := variant_master_source(current):
                    asset.preparation["accepted_reference"] = source
        if not decision.approved:
            self.check_asset_reset(asset, decision.allow_paid_retry)
            self.reset_reference_planning(project, asset, decision.allow_paid_retry)
            asset.preparation.pop("reference_frame", None)
            previous_appearance = appearance_revision(asset) or asset.preparation.get("reference_revision_input", "")
            if (decision.feedback.strip() or decision.visual_prompt is not None or decision.invariants is not None
                    or previous_appearance):
                asset.preparation["reference_revision_input"] = previous_appearance
            asset.preparation.pop("appearance_override", None)
            asset.preparation.pop("accepted_reference", None)
            asset.preparation.pop("cast_refresh", None)
            if asset.reference.get("status") == "ready":
                asset.preparation.setdefault("reference_history", []).append({
                    "reason": "用户提交参考图修改", "reference": deepcopy(asset.reference),
                    "variants": deepcopy(asset.variants)})
            if decision.visual_prompt is not None:
                if not decision.visual_prompt.strip():
                    raise ValueError("请填写素材画面描述")
                asset.visual_prompt = decision.visual_prompt.strip()
            if decision.invariants is not None:
                asset.invariants = decision.invariants.strip()
        asset.approved = decision.approved
        if not decision.approved:
            asset.feedback = decision.feedback
            asset.reference = {}
            asset.variants = []
            self.invalidate_reference_storyboards(project, asset)

    def invalidate_reference_storyboards(self, project, asset):
        variant_resets = {asset.id, *(group.id for group in project.assets if asset.id in group.cast)}
        related_ids = set(variant_resets)
        if asset.form:
            related_ids.update(a.id for a in project.assets if a.form and a.form.identity == asset.form.identity)
        names = {asset.name, *([asset.form.identity] if asset.form else [])}
        affected = []
        for episode in project.episodes:
            def matches(shot):
                text = "\n".join(shot.get(key, "") or "" for key in
                                 ("visual", "beat", "start_state", "end_state")).casefold()
                return related_ids.intersection(shot.get("asset_ids") or ()) or any(
                    len(name.strip()) > 1 and name.casefold() in text for name in names)

            targets = [shot for shot in episode.shots if matches(shot.model_dump())]
            draft_targets = any(matches(s) for s in episode.storyboard_draft.get("shots", []))
            if targets or draft_targets:
                affected.append((episode, targets))
        self.require_storyboard_text_recovery(project, [e.script.number for e, _ in affected])
        for episode, _ in affected:
            self.require_quality_verification_results(project, episode)
            self.require_reference_recheck_safe(project, episode)
        for episode, targets in affected:
            for shot in targets:
                # Bindings to changed assets fall back to the current master; rebuilding
                # the variants later cannot silently select an unrelated new angle.
                shot.asset_variants = {aid: index for aid, index in shot.asset_variants.items()
                                       if aid not in variant_resets}
                shot.reference_overrides = {key: value for key, value in shot.reference_overrides.items()
                                            if key.split(":", 1)[0] not in related_ids}
                shot.video_prompt, shot.request, shot.preflight = "", {}, {}
            episode.storyboard_approved = False
            episode.preflight = {}
            # Retain saved shots and draft text. Only the review against old inputs expires.
            for key in ("quality_optimization", "quality_verification", "repair_job_id",
                        "reference_recovery_job_id"):
                episode.storyboard_draft.pop(key, None)

    def require_reference_recheck_safe(self, project, episode):
        state = episode.storyboard_draft.get("quality_optimization", {})
        key = self.quality_text_key(project, episode)
        if (key and project.text_cache.get(key, {}).get("status") in
                {"submitting", "invalid", "received", "ready"}):
            from app.domain.errors import TextSubmissionUnconfirmed
            raise TextSubmissionUnconfirmed("自动优化文本结果待核实；请先恢复原分镜修订，避免丢失已提交的结果")

    @staticmethod
    def check_asset_reset(asset, allow_paid_retry):
        if any(record.get("status") == "submitting" for record in [asset.reference, *asset.variants]):
            if not allow_paid_retry:
                raise Conflict("图片原请求结果待核实；请核实后勾选允许重置，重新生成可能重复付费")

    def import_asset(self, id, asset_id, url, allow_paid_retry=False):
        project = self.project(id)
        self.editable(project)
        self.reference_editable(project)
        from urllib.parse import urlparse
        if urlparse(url).scheme != "https":
            raise ValueError("参考素材须为可由供应商访问的 HTTPS 图片 URL")
        asset = self.asset(project, asset_id)
        self.apply_imported_reference(project, asset, {"url": url}, allow_paid_retry)
        self.save(project)
        return project

    def apply_imported_reference(self, project, asset, reference, allow_paid_retry):
        self.check_asset_reset(asset, allow_paid_retry)
        self.reset_reference_planning(project, asset, allow_paid_retry)
        self.invalidate_reference_storyboards(project, asset)
        if asset.reference.get("status") == "ready":
            asset.preparation.setdefault("reference_history", []).append({
                "reason": "用户导入参考图", "reference": deepcopy(asset.reference),
                "variants": deepcopy(asset.variants)})
        asset.reference = {**reference, "status": "ready", "imported": True}
        asset.preparation.pop("accepted_reference", None)
        asset.preparation.pop("cast_refresh", None)
        asset.approved = False
        asset.variants = []

    @staticmethod
    def asset(project, asset_id):
        for asset in project.assets:
            if asset.id == asset_id:
                return asset
        raise ValueError("素材不存在")

    @staticmethod
    def require_cast_reference(project, asset):
        state = cast_reference_state(project, asset)
        if state == "current":
            return
        if state == "sources":
            cast_sources(project, asset)
        raise Conflict(CAST_REVIEW_REQUIRED)

    @staticmethod
    def episode(project, number):
        for episode in project.episodes:
            if episode.script.number == number:
                return episode
        raise ValueError("分集不存在")

    def decide_storyboard(self, id, number, decision):
        project = self.project(id)
        self.editable(project)
        episode = self.episode(project, number)
        # Approval changes only the confirmation flag. Early narration remains
        # intact; rejecting the draft would delete shots and must retain the guard.
        if any(s.remote or s.clip or (s.voice and not decision.approved) for s in episode.shots):
            raise Conflict("该集已进入视频制作，修改整体分镜请创建新版本")
        self.validate_plan(project, episode.shots)
        if decision.approved:
            self.validate_storyboard_capabilities(project, episode.shots)
            _, spec = self.settings.choose("video", project.brief)
            for shot in episode.shots:
                self.compile_speech_prompt(project, shot, spec, shot.video_prompt)
        episode.storyboard_approved = decision.approved
        episode.storyboard_draft = {}
        if not decision.approved:
            episode.shots = []
        self.save(project)
        return project

    def request_storyboard_confirmation(self, id, number, key):
        """用户确认后自动修复技术冲突，合格分镜立即确认。

        After user confirmation, automatically repair technical conflicts and immediately confirm valid
        storyboards.
        """
        from app.domain import Decision, Submit

        if not key or len(key) > 150:
            raise ValueError("请提供 1–150 字符的 Idempotency-Key")
        request = Submit(stage=Stage.STORYBOARD, episode_numbers=[number],
                         storyboard_operation="repair", confirm_after_repair=True)
        payload = request.model_dump(mode="json", exclude_none=True)
        for job in self.jobs(id):
            if job["key"] == key:
                if job["payload"] != payload:
                    raise Conflict("同一幂等键不能提交不同任务")
                return self.project(id), job
        project = self.project(id)
        self.editable(project)
        episode = self.episode(project, number)
        if any(s.remote or s.clip for s in episode.shots):
            raise Conflict("该集已进入视频制作，修改整体分镜请创建新版本")
        self.validate_plan(project, episode.shots)
        # 模型配置不可用不属于可通过修改内容修复的问题。
        # Unavailable model configuration cannot be fixed by editing content.
        self.settings.choose("video", project.brief)
        if self.storyboard_readiness(project, episode)["status"] == "blocked":
            if any(s.voice for s in episode.shots):
                raise Conflict("该集已有配音，整体修订会改变已制作内容；请使用镜头局部修订或创建新版本")
            return project, self.submit(id, request, key)
        if not self.storyboard_quality_ready(project, episode):
            return project, self.submit(id, request, key)
        return self.decide_storyboard(id, number, Decision(approved=True)), None

    def replace_storyboard(self, id, number, plan):
        project = self.project(id)
        self.editable(project)
        episode = self.episode(project, number)
        if any(s.remote or s.clip or s.voice for s in episode.shots):
            raise Conflict("该集已进入视频制作，修改整体分镜请创建新版本")
        self.validate_plan(project, plan.shots)
        self.validate_storyboard_capabilities(project, plan.shots)
        self.validate_storyboard_speech(project, episode, plan.shots)
        for shot in plan.shots:
            shot.video_prompt, shot.request, shot.remote, shot.clip, shot.voice = "", {}, {}, {}, {}
            shot.dialogue_check, shot.preflight = {}, {}
            shot.narration_timing = estimate_narration(shot.narration, voice_window(shot))
        episode.shots = plan.shots
        episode.storyboard_draft = {}
        episode.storyboard_approved = False
        self.save(project)
        return project

    @staticmethod
    def validate_plan(project, shots, start=1, count=None, previous=None):
        count = count or project.brief.episode_seconds // project.brief.shot_seconds
        if len(shots) != count or [s.order for s in shots] != list(range(start, start + count)):
            raise ValueError("分镜数量或顺序不符合项目目标时长")
        if len({s.id for s in shots}) != len(shots):
            raise ValueError("镜头 id 必须唯一")
        assets = {a.id: a for a in project.assets if a.approved}
        for index_in_plan, shot in enumerate(shots):
            if shot.continuity == "continue":
                if shot.order == 1:
                    raise ValueError("首镜不能延续上一镜，请将 continuity 设为 cut")
                if not shot.start_state or not shot.end_state:
                    raise ValueError("连续动作镜头必须填写起止状态")
                preceding = shots[index_in_plan - 1] if index_in_plan else previous
                if preceding is not None:
                    if shot.start_state != preceding.end_state or set(shot.asset_ids) != set(preceding.asset_ids):
                        raise ValueError(
                            "连续动作镜头必须承接上一镜结束状态并保持素材一致；"
                            f"镜头 {preceding.order}（{preceding.id}）→镜头 {shot.order}（{shot.id}）："
                            f"前镜 end_state={preceding.end_state!r}，后镜 start_state={shot.start_state!r}；"
                            f"前镜 asset_ids={sorted(preceding.asset_ids)!r}，"
                            f"后镜 asset_ids={sorted(shot.asset_ids)!r}。"
                            "保留 continue 时统一两端原值；前镜不可修改时后镜必须承接其原值，"
                            "或将可修改的后镜改为有依据的 cut 并同步修订画面。")
            if shot.duration != project.brief.shot_seconds:
                raise ValueError("分镜时长不符合模型支持范围")
            if not set(shot.asset_ids).issubset(assets):
                raise ValueError("分镜引用了未确认或不存在的素材")
            for aid in shot.asset_ids:
                if assets[aid].cast:
                    ProductionService.require_cast_reference(project, assets[aid])
            if set(shot.asset_variants) - set(shot.asset_ids):
                raise ValueError("变体选择必须属于镜头引用素材")
            for aid, index in shot.asset_variants.items():
                asset = assets[aid]
                if index < 0 or index >= len(asset.variants) or asset.variants[index].get("status") != "ready":
                    raise ValueError("镜头选择的素材变体不存在或未生成")

    def validate_stage(self, project, stage, numbers, *, image_ids=None):
        if stage in {Stage.AUTO, Stage.OPTIMIZE}:
            if numbers:
                for number in numbers:
                    self.episode(project, number)
            return
        if stage == Stage.SCRIPT:
            if project.selected_script:
                raise ValueError("剧本已选择；重写请复制为新项目")
            return
        if not project.selected_script:
            raise ValueError("请先选择或导入剧本")
        if stage == Stage.DISCOVER:
            self.unproduced(project)
            return
        if not project.assets:
            raise ValueError("请先挖掘角色、场景与隐喻素材")
        if stage == Stage.REFERENCES:
            self.reference_editable(project, image_ids)
            return
        assets = ([a for a in project.assets if not image_ids or a.id in image_ids]
                  if stage == Stage.VARIANTS else scoped_assets(project, numbers))
        if not all(a.approved for a in assets):
            raise ValueError("所有关键素材必须逐项确认后才能继续")
        for asset in assets:
            self.require_cast_reference(project, asset)
        if stage == Stage.VARIANTS:
            self.reference_editable(project, image_ids)
            return
        if stage == Stage.STORYBOARD and self.pending_variant_assets(project, numbers):
            raise ValueError("请先生成全量变体素材")
        for number in numbers:
            episode = self.episode(project, number)
            if stage == Stage.STORYBOARD:
                if any(s.remote or s.clip for s in episode.shots):
                    raise ValueError("已生成镜头不能重做分镜")
                continue
            self.validate_plan(project, episode.shots)
            if not episode.storyboard_approved:
                raise ValueError(f"第 {number} 集分镜尚未确认")
            if stage in {Stage.VIDEO, Stage.VOICE, Stage.EDIT} and not all(s.request for s in episode.shots):
                raise ValueError("请先生成可执行视频提示词")
            if stage == Stage.EDIT and not all(s.clip for s in episode.shots):
                raise ValueError("请先完成所有镜头视频")
            if stage == Stage.VOICE and not project.brief.voiceover:
                raise ValueError("项目未启用配音")

    def submit(self, id, request, idempotency_key):
        if request.stage == Stage.POSTPROCESS:
            raise ValueError("后处理请使用 postprocess 接口")
        project = self.project(id)
        payload = request.model_dump(mode="json", exclude_none=True)
        if not idempotency_key or len(idempotency_key) > 150:
            raise ValueError("请提供 1–150 字符的 Idempotency-Key")
        for existing in self.jobs(id):
            if existing["key"] == idempotency_key:
                if existing["payload"] != payload:
                    raise Conflict("同一幂等键不能提交不同任务")
                return existing
        self.editable(project)
        numbers = request.episode_numbers or [e.script.number for e in project.episodes]
        if len(set(numbers)) != len(numbers):
            raise ValueError("分集编号不能重复")
        remake = project.video_remake
        if (request.stage == Stage.VIDEO and remake_requires_original_job(remake)
                and any(not shot.clip and shot.id in remake["shot_ids"]
                        for episode in project.episodes if episode.script.number in numbers
                        for shot in episode.shots)):
            raise Conflict("请在任务记录继续本镜头的原重做任务。")
        if request.stage == Stage.EDIT and any(self.unadopted_shot_revision(project, n) for n in numbers):
            raise Conflict("请先对照原片并采用镜头候选，再合成成片")
        if request.stop_after_storyboard:
            targets = {a.id for a in cast_refresh_targets(project)}
            if not project.selected_script or not project.assets or any(
                    a.id not in targets and (not a.approved or a.reference.get("status") != "ready")
                    for a in scoped_assets(project, numbers)):
                raise ValueError("请先确认全部参考素材，再生成分镜")
            next_stage, reason = self.next_action(project, numbers)
            if next_stage not in {Stage.VARIANTS, Stage.STORYBOARD} and reason != CAST_REFRESH_REASON:
                raise ValueError("所选分集没有待生成的分镜")
            count = project.brief.episode_seconds // project.brief.shot_seconds
            numbers = [n for n in numbers if len(self.episode(project, n).shots) != count] or numbers
        if request.stage in {Stage.SCRIPT, Stage.DISCOVER, Stage.REFERENCES, Stage.VARIANTS} and request.episode_numbers:
            raise ValueError("此阶段属于全剧制作，不支持限定分集")
        if request.variant_index is not None:
            asset, _, _ = self.check_variant_rebuild(project, request.asset_ids[0], request.variant_index)
            self.require_variant_master(asset, request.variant_brief)
            if request.variant_brief:
                from app.server.service.reference_prompt_service import variant_image_prompt
                _, spec = self.settings.choose("image", project.brief)
                variant_image_prompt(asset, request.variant_index, spec, variant_brief=request.variant_brief.strip())
            job = self.new_job(project, request, idempotency_key, [])
            self.storage.save("jobs", job)
            return job
        if request.stage == Stage.EDIT and numbers and all(self.episode(project, n).postproduction for n in numbers):
            if any(not self.episode(project, n).shots or not all(
                    s.clip.get("file") for s in self.episode(project, n).shots) for n in numbers):
                raise ValueError("请先完成本集视频片段")
            job = self.new_job(project, request, idempotency_key, numbers)
            self.save(project, extra_writes=[("jobs", job, None)])
            return job
        if not request.stop_after_storyboard and request.stage in {
                Stage.AUTO, Stage.OPTIMIZE, Stage.VIDEO, Stage.VOICE, Stage.EDIT}:
            for number in numbers:
                episode = self.episode(project, number)
                targets = [s for s in episode.shots if not s.clip]
                if request.stage in {Stage.AUTO, Stage.VIDEO} and any(
                        s.remote.get("task_id") and s.remote.get("status") in {"submitted", "succeeded"}
                        and not s.clip for s in targets):
                    stalled = self.quality_stalled_shot_ids(project, episode)
                    targets = [s for s in targets if s.id not in stalled]
                self.require_quality_text_results(
                    project, episode, targets,
                    allow_local_recovery=request.stage in {Stage.AUTO, Stage.OPTIMIZE, Stage.VIDEO},
                    allow_stalled_shots=request.stage in {Stage.AUTO, Stage.VIDEO, Stage.OPTIMIZE})
        if request.stage in {Stage.AUTO, Stage.STORYBOARD}:
            self.require_storyboard_text_recovery(project, numbers)
        self.validate_stage(project, request.stage, numbers, image_ids=request.asset_ids)
        for asset_id in request.asset_ids or []:
            self.asset(project, asset_id)
        if request.storyboard_operation:
            for number in numbers:
                episode = self.episode(project, number)
                self.validate_plan(project, episode.shots)
                if any(s.remote or s.clip for s in episode.shots):
                    raise ValueError("已进入视频制作的分镜不能调整声音方案")
                if any(s.voice for s in episode.shots) and (
                        not request.confirm_after_repair
                        or self.storyboard_readiness(project, episode)["status"] != "passed"):
                    raise ValueError("该集已有配音，整体修订会改变已制作内容；请使用镜头局部修订或创建新版本")
        job = self.new_job(project, request, idempotency_key, numbers)
        self.storage.save("jobs", job)
        return job

    @staticmethod
    def new_job(project, request, key, numbers):
        return {"id": uid(), "revision": 0, "project_id": project.id, "key": key,
               "payload": request.model_dump(mode="json", exclude_none=True),
               "stage": request.stage.value, "episode_numbers": numbers,
               "status": "queued", "created_at": now(), "updated_at": now(),
               "cancel_requested": False, "error": "", "events": []}

    def submit_post(self, id, request, key):
        project = self.project(id)
        if not key or len(key) > 150:
            raise ValueError("请提供有效 Idempotency-Key")
        payload = request.model_dump(mode="json")
        for existing in self.jobs(id):
            if existing["key"] == key:
                if existing["payload"] != payload:
                    raise Conflict("同一幂等键不能提交不同任务")
                return existing
        self.editable(project)
        # 提交阶段只校验路径；实际云恢复由异步媒体执行阶段负责。
        # Submission validates paths only; asynchronous media execution handles actual cloud recovery.
        self.media.local_path(request.input_file)
        job = {"id": uid(), "revision": 0, "project_id": id, "key": key, "payload": payload,
               "stage": Stage.POSTPROCESS.value, "episode_numbers": [], "status": "queued",
               "created_at": now(), "updated_at": now(), "cancel_requested": False, "error": "", "events": []}
        self.storage.save("jobs", job)
        return job

    def update_budget(self, id, budget):
        project = self.project(id)
        self.editable(project)
        project.brief.budget_cny = budget
        self.save(project)
        return project

    def update_narration(self, id, number, shot_id, narration):
        return self.update_episode_narration(id, number, EpisodeNarrationUpdate(
            shots=[{"shot_id": shot_id, "narration": narration}]))

    def update_episode_narration(self, id, number, request):
        """Validate the whole edit before saving once; never change generated video requests."""
        request = EpisodeNarrationUpdate.model_validate(request)
        project = self.project(id)
        self.editable(project)
        episode = self.episode(project, number)
        if project.brief.native_audio:
            raise ValueError("原声项目不能直接覆盖声音计划；请先确认原声与后期旁白的安排")
        by_id = {s.id: s for s in episode.shots}
        changes = []
        for update in request.shots:
            shot = by_id.get(update.shot_id)
            if shot is None:
                raise ValueError(f"镜头不存在：{update.shot_id}")
            if shot.voice.get("status") == "submitting":
                raise ValueError("配音提交结果待核实，请先核实后再修改旁白")
            if shot.audio_source in {"native", "native_then_voiceover"} or any(
                    line.source == "native" for line in shot.speech_plan or []):
                raise ValueError("已确认原生对白不可自动覆盖，请先确认声音安排")
            draft = shot.model_copy(deep=True)
            draft.narration = update.narration
            if draft.audio_source == "silence" or not project.brief.voiceover:
                draft.audio_source = "voiceover"
            self.sync_voice_plan(draft)
            draft.narration_timing = estimate_narration(draft.narration, voice_window(draft))
            if shot.narration != draft.narration or shot.audio_source != draft.audio_source:
                draft.narration_timing.update(
                    original_narration=shot.narration_timing.get("original_narration", shot.narration),
                    original_voice=shot.narration_timing.get("original_voice", dict(shot.voice)),
                    revision_status="edited")
                draft.voice = {}
                changes.append((shot, draft))
        settings_changed = not project.brief.voiceover or (
            request.subtitles is not None and request.subtitles != project.brief.delivery.subtitles)
        if changes or settings_changed:
            project.brief.voiceover = True
            if request.subtitles is not None:
                project.brief.delivery.subtitles = request.subtitles
            for shot, draft in changes:
                shot.narration, shot.voice = draft.narration, draft.voice
                shot.audio_source, shot.speech_plan = draft.audio_source, draft.speech_plan
                shot.speech_beats, shot.narration_timing = draft.speech_beats, draft.narration_timing
            # Subtitle mode is project-wide, so other exports must also be regenerated.
            for item in project.episodes if settings_changed else [episode]:
                for shot in item.shots:
                    shot.preflight = {}
                item.preflight = {}
                self.mark_export_pending(item)
            self.save(project)
        return project

    @staticmethod
    def mark_export_pending(episode):
        """Keep the previous preview downloadable until the updated export succeeds."""
        if episode.output:
            episode.output["reexport_required"] = True
            episode.output["quality_status"] = "review"
            issues = [issue for issue in episode.output.get("quality_issues", [])
                      if issue.get("kind") != "pending_edit"]
            episode.output["quality_issues"] = issues + [{
                "kind": "pending_edit", "blocking": False,
                "message": "这是修改前的成片；旁白或字幕已更新，等待重新合成。"}]

    def save_job(self, job):
        revision = job["revision"]
        job["revision"] += 1
        job["updated_at"] = now()
        self.storage.save("jobs", job, revision)

    def cancel(self, id):
        for attempt in range(3):
            job = self.storage.get("jobs", id)
            if job["status"] not in {"queued", "running"} or job["cancel_requested"]:
                return job
            job["cancel_requested"] = True
            if job["status"] == "queued":
                job["status"] = "cancelled"
            try:
                self.save_job(job)
                return job
            except Conflict:
                if attempt == 2:
                    raise

    def cancel_project_jobs(self, id):
        """停止项目尚未结束的工作，保留已完成内容、请求状态与账本。

        Stop unfinished project work while retaining completed content, request states and ledgers.
        """
        self.project(id)
        cancelled = []
        for job in self.jobs(id):
            if job["status"] in {"queued", "running"}:
                for attempt in range(3):
                    try:
                        cancelled.append(self.cancel(job["id"]))
                        break
                    except Conflict:
                        if attempt == 2:
                            raise
        return cancelled

    def retry(self, id, allow_paid_retry=False, text_input_keys=()):
        job = self.storage.get("jobs", id)
        if job["status"] not in {"failed", "cancelled"}:
            raise ValueError("只有失败或取消的任务可重试")
        project = self.project(job["project_id"])
        self.editable(project)
        selected = set(text_input_keys)
        if selected and not allow_paid_retry:
            raise ValueError("请明确确认重试可能再次计费")
        if allow_paid_retry:
            # Generic task retries cannot authorize unrelated provider requests.
            if not selected:
                raise ValueError("请指定需重试的文本请求；参考素材或镜头请使用各自恢复入口")
            for key in selected:
                if project.text_cache.get(key, {}).get("status") not in {"submitting", "invalid"}:
                    raise ValueError("所选文本请求不是待恢复状态")
                if any(e.storyboard_draft.get(name, {}).get("pending_input_key") == key
                       for e in project.episodes for name in ("quality_optimization", "quality_verification")):
                    raise ValueError("分镜优化文本请使用本集文本恢复入口")
                pending_script = self.script_text_request(project)
                if pending_script and pending_script[0] == key:
                    raise ValueError("剧本审稿文本请使用本集审稿恢复入口")
            for key in selected:
                cache = project.text_cache.pop(key)
                project.text_cache[f"retry:{key}:{uid()}"] = {
                    **cache, "status": "superseded", "previous_status": cache["status"],
                    "original_key": key, "retry_authorized_at": now(), "retry_job_id": job["id"]}
        payload = job.get("payload", {})
        if payload.get("variant_index") is not None:
            self.check_variant_rebuild(project, payload["asset_ids"][0], payload["variant_index"], job["id"])
        elif job["stage"] != Stage.POSTPROCESS:
            self.validate_stage(project, Stage(job["stage"]), job["episode_numbers"], image_ids=payload.get("asset_ids"))
            if job["stage"] in {Stage.AUTO, Stage.STORYBOARD} and not payload.get("storyboard_recovery"):
                self.require_storyboard_text_recovery(project, job["episode_numbers"] or
                                                      [e.script.number for e in project.episodes])
        job["status"], job["cancel_requested"], job["error"] = "queued", False, ""
        if selected:
            revision = job["revision"]
            job["revision"] += 1
            job["updated_at"] = now()
            self.save(project, [("jobs", job, revision)])
        else:
            self.save_job(job)
        return job

    def text_recoveries(self, project):
        """Expose request identity and scope, without exposing raw model responses."""
        values = []
        pending = self.script_text_request(project)
        if pending:
            key, state = pending
            cache = project.text_cache[key]
            values.append({"input_key": key, "episode_number": state["episode_number"],
                           "operation": "script", "status": cache["status"],
                           "model": cache.get("model"), "submitted_at": cache.get("submitted_at"),
                           "requires_paid_retry": cache["status"] in {"submitting", "invalid"}})
        for episode in project.episodes:
            storyboard_pending = self.storyboard_text_recovery(project, episode)
            if storyboard_pending:
                key, cache, scope = storyboard_pending
                values.append({"input_key": key, "episode_number": episode.script.number,
                               "operation": "storyboard", "job_id": scope["job_id"],
                               "start": scope["start"], "end": scope["end"],
                               "http_status": cache.get("failure", {}).get("http_status"),
                               "status": "submitting", "requires_paid_retry": True})
            for name in ("quality_optimization", "quality_verification"):
                state = episode.storyboard_draft.get(name, {})
                key = (self.quality_text_key(project, episode) if name == "quality_optimization"
                       else state.get("pending_input_key"))
                cache = project.text_cache.get(key, {})
                if key and cache.get("status") in {"submitting", "invalid", "received", "ready"}:
                    changed = (cache["status"] in {"received", "ready"} and
                               state.get("fingerprint") != self.quality_optimization_fingerprint(project, episode))
                    values.append({"input_key": key, "episode_number": episode.script.number,
                                   "status": cache["status"], "model": cache.get("model"),
                                   "submitted_at": cache.get("submitted_at"),
                                   "content_changed": changed,
                                   "requires_paid_retry": changed or cache["status"] in {"submitting", "invalid"}})
        return values

    def script_text_request(self, project):
        """Locate the script checkpoint owned by an unfinished request, including legacy snapshots."""
        if project.selected_script:
            return None
        candidates = []
        artifacts = None
        revised_at = {item["candidate_id"]: item["created_at"] for item in project.script_revisions
                      if item.get("operation") == "revise_options"}
        for key, cache in project.text_cache.items():
            if cache.get("status") not in {"submitting", "invalid", "received"}:
                continue
            if cache.get("schema") not in {"CreativeReview", "ScriptRevision", "ScriptResult",
                                          "ScriptOptions", "EpisodeScript"}:
                continue
            state = cache.get("script_checkpoint")
            if state is None and cache.get("submitted_at") and (
                    (cache.get("profile") or {}).get("task") in {
                        "script", "script_review", "script_recheck", "script_review_recovery"}
                    or cache.get("schema") in {"ScriptRevision", "ScriptResult", "ScriptOptions"}):
                if artifacts is None:
                    artifacts = sorted(self.storage.query("artifacts", filters={"project_id": project.id}),
                                       key=lambda a: a.get("project_revision", 0))
                state = {}
                seeds = {}
                for artifact in artifacts:
                    if artifact.get("created_at", "") > cache["submitted_at"]:
                        break
                    content = artifact.get("content", {})
                    for path, value in content.get("changes", {}).items():
                        parts = path.split("/")
                        if parts[0] != "script_draft":
                            continue
                        if len(parts) == 1:
                            state = deepcopy(value)
                            continue
                        target = state
                        for part in parts[1:-1]:
                            target = target[int(part)] if isinstance(target, list) else target.setdefault(part, {})
                        part = parts[-1]
                        if isinstance(target, list):
                            index = int(part)
                            if index == len(target):
                                target.append(deepcopy(value))
                            else:
                                target[index] = deepcopy(value)
                        else:
                            target[part] = deepcopy(value)
                    for path in content.get("removed", []):
                        parts = path.split("/")
                        if parts[0] != "script_draft":
                            continue
                        if len(parts) == 1:
                            state = {}
                            continue
                        target = state
                        for part in parts[1:-1]:
                            target = target[int(part)] if isinstance(target, list) else target[part]
                        if isinstance(target, list):
                            target.pop(int(parts[-1]))
                        else:
                            target.pop(parts[-1], None)
                    if state.get("candidates") and state.get("round") == 0 and state.get("job_id"):
                        seeds.setdefault(state["job_id"], deepcopy(state))
                if state.get("candidates") and not state.get("review_resume"):
                    seed = seeds.get(state.get("job_id"))
                    if seed:
                        state["review_resume"] = {
                            "job_id": seed["job_id"], "candidates": seed["candidates"],
                            "unresolved_issues": seed.get("unresolved_issues", []),
                            "resolved_issues": seed.get("resolved_issues", [])}
            if not state or state.get("operation") == "revise":
                continue
            operation = state.get("operation")
            if (operation in {"expand", "polish"} and state.get("candidate_id") in revised_at
                    and cache.get("submitted_at", "") <= revised_at[state["candidate_id"]]):
                continue
            generating = operation in {"options", "expand"}
            if not generating and not state.get("candidates"):
                continue
            if operation in {"expand", "polish"} and state.get("candidate_id") != project.script_choice:
                continue
            if operation == "options" and project.script_options:
                continue
            if project.script_choice and operation not in {"expand", "polish"}:
                continue
            number = state.get("episode_number")
            if number != (len(project.candidates[0].episodes) + 1 if project.candidates else 1):
                continue
            candidates.append((cache.get("submitted_at", ""), key, state))
        if not candidates:
            return None
        _, key, state = max(candidates, key=lambda value: (value[0], value[1]))
        return key, deepcopy(state)

    def recover_script_text(self, project, number, input_key, allow_paid_retry, idempotency_key):
        from app.domain import Submit
        from app.domain.errors import TextSubmissionUnconfirmed
        pending = self.script_text_request(project)
        if not pending or pending[0] != input_key or pending[1]["episode_number"] != number:
            raise Conflict("原剧本请求已改变，请刷新后查看恢复状态")
        cache = project.text_cache[input_key]
        if cache["status"] in {"submitting", "invalid"} and not allow_paid_retry:
            raise TextSubmissionUnconfirmed("审稿结果待核实；请明确确认重试可能再次计费")
        # Episodes only exist after a candidate is selected; recover the script stage itself.
        request = Submit(stage=Stage.SCRIPT)
        self.validate_stage(project, request.stage, [])
        job = self.new_job(project, request, idempotency_key, [])
        job["payload"]["text_recovery"] = {"input_key": input_key, "allow_paid_retry": allow_paid_retry}
        job["payload"]["script_episode_number"] = number
        if project.script_choice:
            job["payload"]["script_choice"] = project.script_choice
        try:
            origin = self.storage.get("jobs", pending[1]["job_id"])
        except KeyError:
            origin = {}
        if origin.get("project_id") == project.id:
            job["payload"]["script_context_at"] = origin["created_at"]
        generating = pending[1].get("operation") in {"options", "expand"}
        if cache["status"] in {"submitting", "invalid"}:
            project.text_cache[f"retry:{input_key}:{job['id']}"] = {
                **cache, "status": "superseded", "previous_status": cache["status"],
                "original_key": input_key, "retry_authorized_at": now(), "retry_job_id": job["id"]}
            del project.text_cache[input_key]
            project.script_draft = pending[1]
            if not generating:
                project.script_draft["task_key"] = project.script_draft.get("review_resume", {}).get("task_key")
            project.script_draft.pop("review_resume", None)
            project.script_draft.pop("pending_input_key", None)
            project.script_draft.update(quality_status="needs_repair",
                                       quality_message="已授权恢复本集审稿，保留最后有效修订并重新验收。")
        else:
            # Received responses must be consumed through the original cached chain.
            project.script_draft = pending[1]
            seed = project.script_draft.get("review_resume")
            if not seed and not generating:
                raise Conflict("缺少原审稿起点，原响应保留，请先核实请求")
            if seed:
                seed["job_id"] = job["id"]
            project.script_draft["job_id"] = job["id"]
        self.save(project, [("jobs", job, None)])
        return job

    def recover_quality_text(self, id, number, input_key, allow_paid_retry, idempotency_key):
        """Archive only the authorized request and queue its episode in the same transaction."""
        from app.domain import Submit
        recovery_identity = {"input_key": input_key, "allow_paid_retry": allow_paid_retry}
        if not idempotency_key or len(idempotency_key) > 150:
            raise ValueError("请提供 1–150 字符的 Idempotency-Key")
        for existing in self.jobs(id):
            if existing["key"] == idempotency_key:
                same_scope = (existing["episode_numbers"] == [number] or
                              existing["stage"] == Stage.SCRIPT.value
                              and existing["payload"].get("script_episode_number") == number)
                if (existing["payload"].get("text_recovery") != recovery_identity
                        or not same_scope):
                    raise Conflict("同一幂等键不能提交不同任务")
                return existing
        project = self.project(id)
        self.editable(project)
        if not project.selected_script:
            return self.recover_script_text(project, number, input_key, allow_paid_retry, idempotency_key)
        episode = self.episode(project, number)
        storyboard_pending = self.storyboard_text_recovery(project, episode)
        if storyboard_pending and storyboard_pending[0] == input_key:
            return self.queue_storyboard_text_recovery(
                project, number, input_key, allow_paid_retry, idempotency_key, storyboard_pending[2])
        state = episode.storyboard_draft.get("quality_optimization", {})
        verification = episode.storyboard_draft.get("quality_verification", {})
        if verification.get("pending_input_key") == input_key:
            state = verification
        elif self.quality_text_key(project, episode) != input_key:
            raise Conflict("原文本请求已改变，请刷新后查看恢复状态")
        cache = project.text_cache.get(input_key, {})
        status = cache.get("status")
        if status not in {"submitting", "invalid", "received", "ready"}:
            raise ValueError("没有可恢复的文本请求")
        changed = (status in {"received", "ready"} and
                   state.get("fingerprint") != self.quality_optimization_fingerprint(project, episode))
        if (changed or status in {"submitting", "invalid"}) and not allow_paid_retry:
            from app.domain.errors import TextSubmissionUnconfirmed
            raise TextSubmissionUnconfirmed("原文本结果待核实；需明确确认可能再次计费后重试该请求")
        request = Submit(stage=Stage.AUTO, episode_numbers=[number])
        payload = request.model_dump(mode="json", exclude_none=True)
        try:
            origin = self.storage.get("jobs", state.get("job_id", ""))
        except KeyError:
            origin = {}
        origin_payload = origin.get("payload", {})
        if origin_payload.get("video_operation") == "retry":
            if (origin.get("project_id") != id or origin.get("episode_numbers") != [number]
                    or len(origin_payload.get("shot_ids", [])) != 1
                    or not origin_payload.get("allow_paid_retry")):
                raise Conflict("原镜头重试范围或授权缺失，原文本请求保留")
            request = Submit(stage=Stage.VIDEO, episode_numbers=[number])
            payload = {k: v for k, v in origin_payload.items() if k not in {"retry_started", "text_recovery"}}
        payload["text_recovery"] = recovery_identity
        self.validate_stage(project, request.stage, [number])
        job = self.new_job(project, request, idempotency_key, [number])
        job["payload"] = payload
        if changed or status in {"submitting", "invalid"}:
            archive = {**cache, "status": "superseded", "previous_status": status,
                       "original_key": input_key, "retry_authorized_at": now(), "retry_job_id": job["id"]}
            project.text_cache[f"retry:{input_key}:{job['id']}"] = archive
            del project.text_cache[input_key]
            state.pop("pending_input_key", None)
            state.pop("pending_shot_ids", None)
            state["status"] = "paused"
            state["message"] = "文本恢复已授权，系统将继续修订并复查；已完成内容保留。"
        self.save(project, [("jobs", job, None)])
        return job

    def recover_video(self, id, recovery):
        project = self.project(id)
        self.editable(project)
        if recovery.episode_number is None or not recovery.shot_id:
            raise ValueError("补录视频任务需要 episode_number 和 shot_id")
        episode = self.episode(project, recovery.episode_number)
        shot = next((s for s in episode.shots if s.id == recovery.shot_id), None)
        if not shot or shot.remote.get("status") != "submitting":
            raise ValueError("该镜头没有待核实的提交")
        shot.remote.update(task_id=recovery.task_id, status="submitted")
        self.save(project)
        return project

    def checkpoint(self, job, message, stage=None, *, reference_report=None):
        latest = self.storage.get("jobs", job["id"])
        if latest["cancel_requested"]:
            raise InterruptedError("用户取消；已完成的镜头已保留")
        if stage is None:
            stage = next((e["stage"] for e in reversed(latest["events"]) if e.get("stage")), None)
        event = {"at": now(), "message": message}
        if reference_report:
            event["reference_report"] = reference_report
        if stage is not None:
            event["stage"] = stage
        latest["events"].append(event)
        latest["events"] = latest["events"][-200:]
        self.save_job(latest)

    def voice_actionable(self, project, shot):
        issue = shot.narration_timing.get("audio_issue", {})
        return issue.get("fingerprint") != self.voice_fingerprint(project, shot) \
            and shot.voice.get("status") != "submitting"

    def export_ready(self, project, episode):
        issue = episode.preflight.get("export_issue", {})
        return (not episode.output or episode.output.get("reexport_required")) and all(s.clip for s in episode.shots) \
            and issue.get("fingerprint") != self.export_fingerprint(project, episode)

    @staticmethod
    def pending_variant_assets(project, numbers):
        if not project.episodes:
            return [a for a in project.assets if not variants_complete(a, project.brief.variants_per_asset)]
        count = project.brief.episode_seconds // project.brief.shot_seconds
        incomplete = [e.script.number for e in project.episodes if (not numbers or e.script.number in numbers)
                      and len(e.shots) != count]
        # For an explicitly scoped episode the director can use approved masters
        # and any available angles. Full-library generation remains an explicit stage.
        subset = numbers and set(numbers) < {e.script.number for e in project.episodes}
        required = {a.id for a in scoped_assets(project, incomplete)} if incomplete and not subset else set()
        by_id = {a.id: a for a in project.assets}
        for episode in project.episodes:
            if numbers and episode.script.number not in numbers:
                continue
            for shot in episode.shots:
                for aid, index in shot.asset_variants.items():
                    if aid in by_id and 0 <= index < project.brief.variants_per_asset:
                        variants = by_id[aid].variants
                        if index >= len(variants) or variants[index].get("status") != "ready":
                            required.add(aid)
        return [a for a in project.assets if a.id in required
                and not variants_complete(a, project.brief.variants_per_asset)]

    def next_action(self, project, numbers=None):
        if not project.selected_script:
            if project.script_options:
                return ((Stage.SCRIPT, "继续精修已选剧本") if project.script_choice
                        else (None, "请选择一个初稿，选择后只精修这一份"))
            complete = project.candidates and all(len(c.episodes) == project.brief.episodes for c in project.candidates)
            return (None, "请先选择剧本方案") if complete else (Stage.SCRIPT, "整理长文并编写剧本")
        if not project.assets:
            return Stage.DISCOVER, "挖掘角色、场景与主题素材"
        assets = scoped_assets(project, numbers)
        ids = {a.id for a in assets}
        cast_work = [a for a in cast_refresh_targets(project) if a.id in ids]
        if cast_work:
            try:
                self.reference_editable(project, [a.id for a in cast_work])
            except Conflict as error:
                return None, str(error)
            return Stage.REFERENCES, CAST_REFRESH_REASON
        missing = [a for a in assets if a.reference.get("status") != "ready"]
        if any(not cast_refresh_block(a) for a in missing):
            return Stage.REFERENCES, "生成待完成的关键参考素材"
        if missing:
            return None, cast_refresh_block(missing[0])
        if any(not a.approved and a.reference.get("visual_review_required")
               and not a.reference.get("visual_review") for a in assets):
            return Stage.REFERENCES, "继续检查已保存的参考素材"
        if not all(a.approved for a in assets):
            return None, "请逐项审阅并确认关键参考素材"
        if any(cast_reference_state(project, a) != "current" for a in assets if a.cast):
            return None, CAST_REVIEW_REQUIRED
        if self.pending_variant_assets(project, numbers):
            return Stage.VARIANTS, "生成全量变体"
        episodes = [self.episode(project, n) for n in numbers] if numbers else project.episodes
        count = project.brief.episode_seconds // project.brief.shot_seconds
        if any(len(e.shots) != count for e in episodes):
            return Stage.STORYBOARD, "设计所选分集的分镜与节奏"
        if not all(e.storyboard_approved for e in episodes):
            return None, "请审阅并确认所选分集的分镜"
        if any(not s.request for e in episodes for s in e.shots):
            return Stage.PROMPTS, "生成可执行视频提示词"
        if any(needs_voice(s, project.brief) and (s.voice.get("status") != "ready"
                                           or "duration_status" not in s.voice)
               and self.voice_actionable(project, s) for e in episodes for s in e.shots):
            return Stage.VOICE, "先生成并实测配音，避免视频生成后发现超时"
        if any(not s.clip and not s.remote.get("poll_issue")
               and (s.remote or s.preflight.get("status") != "blocked")
               for e in episodes for s in e.shots):
            return Stage.VIDEO, "先检查配音、人物参考与镜头可执行性，再生成视频"
        if any(self.export_ready(project, e) and not self.unadopted_shot_revision(project, e.script.number)
               for e in episodes):
            return Stage.EDIT, "局部处理声音字幕并合成可用分集；异常保留待优化状态"
        if any(self.unadopted_shot_revision(project, e.script.number) and all(s.clip for s in e.shots)
               for e in episodes):
            return None, "候选片段已完成，可对照原片后采用"
        if any(not e.output or e.output.get("quality_status") == "review" for e in episodes):
            if all(e.output for e in episodes) and all(e.output.get("quality_issues") and all(
                    issue.get("kind") == "visual" for issue in e.output["quality_issues"])
                   for e in episodes if e.output.get("quality_status") == "review") and any(
                    e.output.get("quality_status") == "review" for e in episodes):
                return None, "成片抽帧发现画面问题；请按镜头提示局部修改或重做，原成片可继续播放与下载"
            if any(not s.clip and s.remote.get("poll_issue") for e in episodes for s in e.shots):
                return None, "部分视频任务状态未核实；请在镜头处理面板查询原任务，已完成片段保留"
            if any(not s.clip and (s.remote.get("status") in {"failed", "submitting"}
                                   or s.preflight.get("reference_block"))
                   for e in episodes for s in e.shots):
                return None, "其他可执行镜头已处理；请在镜头处理面板解决失败或待核实的镜头，已完成片段保留"
            if any(self.quality_stalled_shot_ids(project, e) for e in episodes):
                return None, "自动优化未取得有效进展，已停止重复提交；请调整对应镜头方案，已完成内容保留"
            if any(e.storyboard_draft.get("quality_optimization", {}).get("status") in {"needs_edit", "paused"}
                   for e in episodes):
                return None, "其他可执行制作已完成；修复进度已保存，可继续自动优化剩余镜头"
            return None, "其他可执行制作已完成；部分镜头、声音或字幕待优化，可选择「优化并继续」"
        return None, "所选分集制作已完成"
