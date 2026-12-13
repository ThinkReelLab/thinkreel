# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Verify disputed blockers once per actual input before another repair."""
import hashlib
import json

from app.domain.quality import QualityVerification
from app.domain.errors import TextSubmissionUnconfirmed
from app.model.providers.text_output import TextOutputError
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.server.service.reference_service import StoryboardReferencePending, VISUAL_REFERENCE_REPAIR_REQUIRED


class QualityVerificationOperations:
    QUALITY_VERIFICATION_VERSION = 1

    def require_quality_verification_results(self, project, episode):
        record = episode.storyboard_draft.get("quality_verification", {})
        key = record.get("pending_input_key")
        if key and project.text_cache.get(key, {}).get("status") in {"submitting", "invalid"}:
            raise TextSubmissionUnconfirmed(
                "自动优化文本结果待核实；技术阻塞核查尚未收到完整结果，核实前不会再次付费提交")
        if (key and project.text_cache.get(key, {}).get("status") in {"ready", "received"}
                and record.get("fingerprint") != self.quality_optimization_fingerprint(project, episode)):
            raise TextSubmissionUnconfirmed("自动优化文本结果待核实；核查后分镜已改变，旧核查不能直接放行")

    async def recover_quality_gate(self, project, episode, targets, job):
        #region debug-point quality-deadlock-gate
        import os
        if os.environ.get("THINKREEL_DEBUG_QUALITY_DEADLOCK"):
            try:
                import httpx
                httpx.post(os.environ["THINKREEL_DEBUG_QUALITY_DEADLOCK"], json={
                    "sessionId": "quality-deadlock", "hypothesisId": "C",
                    "runId": os.environ.get("THINKREEL_DEBUG_RUN", "pre"),
                    "message": "quality recovery gate",
                    "data": {"status": episode.storyboard_draft.get("quality_optimization", {}).get("status"),
                             "targets": [s.id for s in targets],
                             "blocked": [s.id for s in targets if s.preflight.get("status") == "blocked"],
                             "verification": episode.storyboard_draft.get("quality_verification", {})}},
                    timeout=1)
            except Exception:
                pass
        #endregion
        self.require_quality_text_results(project, episode, targets, allow_stalled_shots=True)
        self.require_narration_text_results(project, episode, targets)
        # Received/unknown repair results own their original input until recovered.
        key = self.quality_text_key(project, episode)
        verification_key = episode.storyboard_draft.get("quality_verification", {}).get("pending_input_key")
        if project.text_cache.get(key, {}).get("status") in {"received", "ready", "submitting", "invalid"}:
            return
        if project.text_cache.get(verification_key, {}).get("status") not in {"received", "ready"}:
            was_stalled = episode.storyboard_draft.get("quality_optimization", {}).get("status") == "needs_edit"
            stale = [(shot, aid) for shot in targets
                     for aid in self.superseded_mixed_reference_assets(project, shot)]
            if stale:
                for shot, aid in stale:
                    self.retire_mixed_reference_directions(episode, shot, aid)
                state = episode.storyboard_draft["quality_optimization"]
                state.update(status="reference_recheck",
                             fingerprint=self.quality_optimization_fingerprint(project, episode))
                await run_io(self.save, project)
                await run_io(self.checkpoint, job, "旧审稿引用了不再使用的参考图，已改用实际选图证据复查分镜")
            if any(self.storyboard_reference_repairs(project, shot) for shot in targets):
                if await self.repair_storyboard_reference_quality(project, episode, targets, job):
                    return True
                if was_stalled:
                    raise StoryboardReferencePending(VISUAL_REFERENCE_REPAIR_REQUIRED)
                return bool(stale)
            if stale:
                return True
        if not any(project.text_cache.get(pending, {}).get("status") in
                   {"received", "ready", "submitting", "invalid"} for pending in (key, verification_key)):
            changed = []
            for shot in targets:
                if self.restore_authored_speech_identity(project, episode, shot):
                    changed.append(shot.id)
            if changed:
                state = episode.storyboard_draft.setdefault("quality_optimization", {})
                state.update(status="repairing", message="已按确认稿恢复画外声音身份，重新配音并复查",
                             fingerprint=self.quality_optimization_fingerprint(project, episode))
                state.pop("convergence", None)
                state.pop("stalled_scope", None)
                # Rebuild requirements from the new plan; old failed wording is not a current verdict.
                state["directions"] = []
                state["rounds"] = 0
                await run_io(self.save, project)
                await run_io(self.checkpoint, job, "已按确认稿恢复画外童声身份；旧配音留档，继续重新配音与技术检查")
        if episode.storyboard_draft.get("quality_optimization", {}).get("status") == "needs_edit":
            await self.verify_quality_blockers(project, episode, targets, job)

    @staticmethod
    def quality_issue_identity(issue):
        payload = {key: issue.get(key) for key in ("category", "location", "evidence", "cut_conflict")}
        if issue.get("reference_asset_id"):
            payload["reference_asset_id"] = issue["reference_asset_id"]
        return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def verified_quality_issues(self, project, episode, issues):
        issues = [issue for issue in issues if not self.accepted_reference_issue(project, episode, issue)]
        record = episode.storyboard_draft.get("quality_verification", {})
        if (record.get("version") != self.QUALITY_VERIFICATION_VERSION
                or record.get("fingerprint") != self.quality_optimization_fingerprint(project, episode)):
            return issues
        dismissed = {check["issue_id"] for check in record.get("checks", []) if check["status"] == "dismissed"}
        return [issue for issue in issues if self.quality_issue_identity(issue) not in dismissed]

    async def verify_quality_blockers(self, project, episode, targets, job):
        """Reconcile a stalled/no-op repair; unknown submissions remain protected by text()."""
        self.require_quality_verification_results(project, episode)
        targets = [s for s in targets if s.preflight.get("status") == "blocked"
                   and not s.preflight.get("reference_block")]
        if not targets:
            return False
        issues = {self.quality_issue_identity(issue): issue for s in targets
                  for issue in s.preflight.get("technical_issues", [])}
        if not issues:
            return False
        fingerprint = self.quality_optimization_fingerprint(project, episode)
        record = episode.storyboard_draft.get("quality_verification", {})
        previous = (record.get("checks", []) if record.get("version") == self.QUALITY_VERIFICATION_VERSION
                    and record.get("fingerprint") == fingerprint else [])
        checked = {check["issue_id"] for check in previous}
        if record.get("fingerprint") == fingerprint and record.get("version") == self.QUALITY_VERIFICATION_VERSION:
            checked.update(record.get("attempted_issue_ids", []))
        pending = {key: issue for key, issue in issues.items() if key not in checked}
        if pending:
            allowed = {s.id for s in targets}
            context_ids = set(allowed)
            for issue in pending.values():
                context_ids.update(self.quality_issue_shot_ids(episode, issue))
            for index, shot in enumerate(episode.shots):
                if shot.id in allowed:
                    context_ids.update(s.id for s in episode.shots[max(0, index - 1):index + 2])
            current = {s.id: s for s in episode.shots if s.id in context_ids}
            content = {
                "version": self.QUALITY_VERIFICATION_VERSION,
                "confirmed_script": episode.script.model_dump(),
                "current_shots": [s.model_dump(include=self.QUALITY_PLAN_FIELDS | {"sound"})
                                  for s in current.values()],
                "editable_shot_ids": sorted(allowed),
                "reference_constraints": self.quality_reference_constraints(project, episode.shots, allowed),
                "issues": [{"issue_id": key, **{name: issue.get(name)
                            for name in ("category", "location", "evidence", "cut_conflict")}}
                           for key, issue in pending.items()],
            }
            prompt = prompts.render("production/quality_verification.md",
                                    content=json.dumps(content, ensure_ascii=False, sort_keys=True))
            key = hashlib.sha256((prompt + QualityVerification.__name__).encode()).hexdigest()
            episode.storyboard_draft["quality_verification"] = {
                "version": self.QUALITY_VERIFICATION_VERSION, "fingerprint": fingerprint, "checks": previous,
                "attempted_issue_ids": sorted(checked), "pending_input_key": key,
                "pending_shot_ids": sorted(allowed), "job_id": job["id"]}
            await run_io(self.save, project)
            await run_io(self.checkpoint, job, "正在核查未收敛问题的当前证据，区分真实冲突与过期审稿意见")
            try:
                result = await self.text(project, prompt, QualityVerification, {"checks": []})
            except TextOutputError:
                episode.storyboard_draft["quality_verification"].update(
                    pending_input_key=None, attempted_issue_ids=sorted(checked | pending.keys()))
                await run_io(self.save, project)
                return False
            counts = {key: sum(check.issue_id == key for check in result.checks) for key in pending}
            valid = []
            for check in result.checks:
                if check.issue_id not in pending or counts[check.issue_id] != 1:
                    continue
                grounded = True
                cited = set()
                for evidence in check.evidence:
                    shot = current.get(evidence.shot_id)
                    if shot is None:
                        grounded = False
                        break
                    value = shot.model_dump()[evidence.field]
                    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                    if evidence.quote not in text:
                        grounded = False
                        break
                    cited.add(shot.id)
                implicated = self.quality_issue_shot_ids(episode, pending[check.issue_id])
                if (not grounded or not cited.intersection(allowed)
                        or not (implicated & allowed).issubset(cited)
                        or pending[check.issue_id].get("category") == "continuity"
                        and not implicated.issubset(cited)):
                    continue
                valid.append(check.model_dump())
            previous += valid
            episode.storyboard_draft["quality_verification"] = {
                "version": self.QUALITY_VERIFICATION_VERSION, "fingerprint": fingerprint, "checks": previous,
                "attempted_issue_ids": sorted(checked | pending.keys())}
            await run_io(self.save_note, project.id, "quality", {
                "scope": f"第 {episode.script.number} 集技术阻塞证据核查",
                "fingerprint": fingerprint, "checks": valid})
            await run_io(self.save, project)
        dismissed = {c["issue_id"] for c in previous if c["status"] == "dismissed"}
        changed = False
        for shot in targets:
            preflight = shot.preflight
            original = preflight.get("technical_issues", [])
            removed = [issue for issue in original if self.quality_issue_identity(issue) in dismissed]
            if not removed:
                continue
            changed = True
            preflight.pop("stall_fingerprint", None)
            preflight["technical_issues"] = [issue for issue in original
                                            if self.quality_issue_identity(issue) not in dismissed]
            prefixes = [f"{issue['location']}：{issue['evidence']}" for issue in removed]
            preflight["issues"] = [message for message in preflight.get("issues", [])
                                   if not any(message.startswith(prefix) for prefix in prefixes)]
            preflight.setdefault("warnings", []).append("过期或误判的技术意见已按当前字段核实，不再阻断制作")
            if not preflight["issues"] and shot.request:
                # A verdict removes only the disputed text gate, not audio/reference validation.
                if preflight.get("checked_fingerprint") == self.preflight_fingerprint(project, episode, shot):
                    self.validate_plan(project, episode.shots)
                    self.validate_storyboard_capabilities(project, episode.shots)
                    self.validate_storyboard_speech(project, episode, episode.shots)
                    preflight.update(status="passed", fingerprint=preflight["checked_fingerprint"])
                    preflight.pop("optimization", None)
                    preflight.pop("remedies", None)
        if changed:
            state = episode.storyboard_draft.setdefault("quality_optimization", {})
            state["directions"] = self.build_quality_directions(
                episode, [issue for shot in targets for issue in shot.preflight.get("technical_issues", [])],
                {shot.id for shot in targets})
            state.update(status="repairing", message="已核实当前问题，继续修复剩余真实冲突")
            state.pop("stalled_scope", None)
            state.pop("convergence", None)
            await run_io(self.save, project)
            await run_io(self.checkpoint, job, "已撤销有当前字段证据的误判或过期阻塞；其余技术检查继续保留")
        return changed
