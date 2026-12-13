# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""分镜旁白局部修订与配音实测；不重新生成画面或整批分镜。

Local storyboard narration revision and measured audio duration without regenerating visuals or
entire storyboard batches.
"""
import logging
import math
import hashlib
import json

from app.domain.errors import Pending, TextSubmissionUnconfirmed
from app.domain.narration import (
    AUDIO_TOLERANCE_SECONDS, TOKENS, estimate_narration, narration_budget, needs_voice, revision_seconds,
    voice_window,
)
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.server.service.reference_service import StoryboardReferencePending
from app.server.service.storyboard_capability_service import ReferenceCapabilityError
from app.server.service.video_recovery_service import REFERENCE_REPLACEMENT_REQUIRED
from app.utils.public_errors import DEFAULT_MESSAGE, public_error

logger = logging.getLogger(__name__)


class NarrationOperations:
    NARRATION_REPAIR_VERSION = 4

    def narration_repair_fingerprint(self, project, shot):
        content = {"voice": self.voice_fingerprint(project, shot), "window": float(voice_window(shot)),
                   "measured_seconds": shot.voice.get("seconds")}
        return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()

    async def repair_narration_timing(self, project, episode, targets, job, confirmed_failed_ids=(),
                                      *, allow_completed=False):
        """先修复实测超时；失败输入留断点，未知提交不重发，画面复查仍独立执行。"""
        changed = set()
        for shot in targets:
            window = voice_window(shot)
            failed_retry = (shot.id in confirmed_failed_ids and shot.remote.get("status") == "failed"
                            and shot.remote.get("checked_at"))
            completed_audio = allow_completed and shot.clip and (
                not shot.remote or shot.remote.get("status") == "succeeded")
            if (not needs_voice(shot, project.brief) or (shot.clip and not completed_audio)
                    or (shot.remote and not failed_retry and not completed_audio)
                    or any(line.source == "native" for line in (shot.speech_plan or []))
                    or shot.voice.get("status") in {"submitting", "failed"}):
                continue
            if (shot.voice.get("input_fingerprint")
                    and shot.voice["input_fingerprint"] != self.voice_fingerprint(project, shot)):
                continue
            measured = shot.voice.get("seconds")
            if measured is not None and math.isfinite(measured) and measured > 0:
                needs_repair = measured > window + AUDIO_TOLERANCE_SECONDS
            else:
                needs_repair = (shot.voice.get("duration_status") == "over"
                                or estimate_narration(shot.narration, window)["estimate_status"] == "over")
            if not needs_repair:
                continue
            if shot.narration_timing.get("revision_status") == "submitting" and not shot.narration_timing.get(
                    "automatic_repair"):
                raise TextSubmissionUnconfirmed("原旁白修订结果待核实；核实前不会另起修订")
            for key, cache in project.text_cache.items():
                index = cache.get("billing", {}).get("entry_index")
                if (cache.get("status") == "submitting" and isinstance(index, int)
                        and 0 <= index < len(project.ledger)
                        and project.ledger[index].get("purpose") == "text:NarrationRevision"):
                    scope = cache.get("scope")
                    if not scope:
                        owners = [(e.script.number, s.id) for e in project.episodes for s in e.shots
                                  if s.narration_timing.get("automatic_repair", {}).get("pending_input_key") == key]
                        if len(owners) == 1:
                            scope = {"episode_number": owners[0][0], "shot_id": owners[0][1]}
                    if scope and (scope.get("episode_number"), scope.get("shot_id")) != (
                            episode.script.number, shot.id):
                        continue
                    # Unscoped legacy requests cannot safely be attributed to a different shot.
                    raise TextSubmissionUnconfirmed("已有旁白修订结果待核实；核实前不会另起付费修订")
            initial_prompt = prompts.narration_revision_prompt(project, episode, shot)
            initial_keys = {hashlib.sha256((p + prompts.NarrationRevision.__name__).encode()).hexdigest()
                            for p in prompts.legacy_prompt_variants(initial_prompt, prompts.NarrationRevision)}
            if any(key in initial_keys and cache.get("status") == "submitting"
                   for key, cache in project.text_cache.items()):
                raise TextSubmissionUnconfirmed("原旁白修订调用待核实；核实前不会重复付费提交")
            fingerprint = self.narration_repair_fingerprint(project, shot)
            state = shot.narration_timing.get("automatic_repair", {})
            if (state.get("input_fingerprint") != fingerprint
                    or state.get("version") != self.NARRATION_REPAIR_VERSION):
                previous = dict(state)
                state = {"version": self.NARRATION_REPAIR_VERSION,
                         "input_fingerprint": fingerprint, "attempts": 0, "feedback": ""}
                # A strategy upgrade may retry known rejected output, but must first consume
                # a complete receipt left between receiving and applying the last revision.
                if previous.get("input_fingerprint") == fingerprint:
                    state["feedback"] = previous.get("feedback", "")
                    state["pending_input_key"] = previous.get("pending_input_key")
                    # Older validation rejected usable text solely because the original
                    # paragraph had more pauses. Recover only the exact last rejected
                    # response belonging to this shot and unchanged repair input.
                    rejected = previous.get("feedback", "").partition("上一版：")[2]
                    if rejected and not state["pending_input_key"]:
                        for key, cache in reversed(list(project.text_cache.items())):
                            if (cache.get("status") == "ready"
                                    and cache.get("scope") == {"episode_number": episode.script.number,
                                                              "shot_id": shot.id}
                                    and cache.get("result", {}).get("narration", "").strip() == rejected):
                                state["pending_input_key"] = key
                                break
                if previous:
                    shot.narration_timing["previous_repair"] = previous
                shot.narration_timing["automatic_repair"] = state
            pending = state.get("pending_input_key")
            if pending and project.text_cache.get(pending, {}).get("status") == "submitting":
                raise TextSubmissionUnconfirmed("旁白修订结果待核实；核实前不会重复提交")
            while state["attempts"] < 2:
                original, old_voice = shot.narration, dict(shot.voice)
                shot.narration_timing.setdefault("original_narration", original)
                shot.narration_timing.setdefault("original_voice", old_voice)
                target = window * 0.8
                budget = narration_budget(original, target, old_voice.get("seconds"))
                limit = budget["max_units"]
                prompt = prompts.narration_revision_prompt(
                    project, episode, shot, target, feedback=state["feedback"])
                receipt = state.get("pending_input_key")
                reusable = project.text_cache.get(receipt, {}).get("status") in {"received", "ready", "invalid"}
                if not reusable:
                    state["pending_input_key"] = hashlib.sha256(
                        (prompt + prompts.NarrationRevision.__name__).encode()).hexdigest()
                await run_io(self.save, project)
                await run_io(self.checkpoint, job,
                             f"第 {episode.script.number} 集镜头 {shot.order}：按实测语速压缩旁白并复测")
                tokens = list(TOKENS.finditer(original))
                mock = original[:tokens[min(limit, len(tokens)) - 1].end()] if tokens else original
                try:
                    result = (await self.cached_text_result(project, receipt, prompts.NarrationRevision)
                              if reusable else await self.text(
                                  project, prompt, prompts.NarrationRevision, {"narration": mock}))
                except (Pending, TextSubmissionUnconfirmed):
                    raise
                except Exception as error:
                    self.failure_message(project, error, shot_id=shot.id, stage="narration_revision")
                    # Unknown provider outcomes remain pending; received failures are not blindly retried.
                    state.update(attempts=2, feedback="旁白修订失败，原文与调用结果已保留")
                    shot.narration_timing.update(revision_status="review", revision_note=state["feedback"])
                    await run_io(self.save, project)
                    break
                state.update(attempts=state["attempts"] + (0 if reusable else 1), pending_input_key=None)
                revised = result.narration.strip()
                revised_estimate = estimate_narration(revised, window)
                matching_audio = old_voice.get("input_fingerprint") == self.voice_fingerprint(project, shot)
                predicted = revision_seconds(original, revised, old_voice.get("seconds") if matching_audio else None)
                # The prompt's unit budget is a compression target, not evidence of
                # overflow. Evaluate pauses in the returned text, then measure TTS.
                # Keep headroom; measured audio remains the final acceptance gate.
                if not revised or revised == original or predicted > window * 0.95:
                    state["feedback"] = (
                        f"上一版为 {revised_estimate['spoken_units']} 发音单位，"
                        f"保守时长 {predicted:.2f} 秒；请压至 {limit} 单位、{target:.2f} 秒以内，"
                        "保留关键事实，删除重复修饰，不返回原文。上一版：" + revised)
                    shot.narration_timing.update(
                        revision_status="review",
                        revision_note=f"返回的旁白仍超长或未改变，尚未应用；系统正在按 {limit} 单位上限重新压缩。")
                    await run_io(self.save, project)
                    continue
                shot.narration = revised
                changed.add(shot.id)
                self.sync_voice_plan(shot)
                shot.narration_timing = {
                    **revised_estimate,
                    "original_narration": shot.narration_timing.get("original_narration", original),
                    "original_voice": shot.narration_timing.get("original_voice", old_voice),
                    "revision_status": "revised", "revision_round": state["attempts"],
                    "automatic_repair": state}
                shot.voice = {}
                shot.preflight = {}
                episode.preflight = {}
                if episode.output:
                    self.mark_export_pending(episode)
                await run_io(self.save, project)
                try:
                    await self.prepare_voice_timing(project, shot)
                except Exception as error:
                    shot.narration_timing["audio_issue"] = {
                        "fingerprint": self.voice_fingerprint(project, shot),
                        "message": self.failure_message(project, error, shot_id=shot.id, stage="voice")}
                    state["input_fingerprint"] = self.narration_repair_fingerprint(project, shot)
                    state["feedback"] = f"新配音实测 {shot.voice.get('seconds', '未知')} 秒，可用 {window:.2f} 秒"
                    await run_io(self.save, project)
                    if shot.voice.get("duration_status") == "over" and shot.voice.get("status") == "ready":
                        continue
                    # A transport/media failure is not evidence that the revised text needs shortening.
                    state["attempts"] = 2
                    await run_io(self.save, project)
                    break
                shot.narration_timing.pop("audio_issue", None)
                state["status"] = "repaired"
                await run_io(self.save, project)
                break
            if state["attempts"] >= 2 and (
                    shot.voice.get("duration_status") == "over"
                    or shot.narration_timing.get("revision_status") == "review"):
                shot.narration_timing.update(
                    revision_status="review",
                    revision_note="本轮旁白自动压缩未通过验收，原文与配音已保留。"
                                  "请修改本镜旁白后继续；重复点击不会重复调用同一失败输入。")
                state["status"] = "needs_edit"
                await run_io(self.save, project)
        return changed

    def require_narration_repairs_ready(self, targets):
        """Stop exhausted audio repairs before paying to revise unrelated visual fields."""
        blocked = [s for s in targets
                   if (s.voice.get("duration_status") == "over"
                       or s.narration_timing.get("revision_status") == "review"
                       and estimate_narration(s.narration, voice_window(s))["estimate_status"] == "over")
                   and s.narration_timing.get("automatic_repair", {}).get("version") == self.NARRATION_REPAIR_VERSION
                   and s.narration_timing["automatic_repair"].get("attempts", 0) >= 2]
        if blocked:
            raise ValueError("镜头 " + "、".join(str(s.order) for s in blocked)
                             + " 的旁白自动压缩仍未通过验收；已保留修改进度，请修改对应旁白后继续")

    def require_narration_text_results(self, project, episode, targets, *, allow_completed=False):
        """Check every selected episode before spending on the first one's audio."""
        eligible = [s for s in targets if needs_voice(s, project.brief)
                    and (not s.clip and not s.remote or allow_completed and s.clip
                         and (not s.remote or s.remote.get("status") == "succeeded"))
                    and not any(line.source == "native" for line in (s.speech_plan or []))]
        if not eligible:
            return []
        # Catch narration requests before generating any other audio in this selection.
        ids = {s.id for s in eligible}
        for cache in project.text_cache.values():
            index = cache.get("billing", {}).get("entry_index")
            if (cache.get("status") == "submitting" and isinstance(index, int)
                    and 0 <= index < len(project.ledger)
                    and project.ledger[index].get("purpose") == "text:NarrationRevision"):
                scope = cache.get("scope")
                if not scope or (scope.get("episode_number") == episode.script.number
                                 and scope.get("shot_id") in ids):
                    raise TextSubmissionUnconfirmed("已有旁白修订结果待核实；核实前不会另起付费配音")
        for shot in eligible:
            if shot.voice.get("status") == "submitting":
                raise TextSubmissionUnconfirmed("配音提交结果待核实；核实前不会另起付费配音")
            if (shot.narration_timing.get("revision_status") == "submitting"
                    or project.text_cache.get(shot.narration_timing.get(
                        "automatic_repair", {}).get("pending_input_key"), {}).get("status") == "submitting"):
                raise TextSubmissionUnconfirmed("原旁白修订结果待核实；核实前不会另起付费配音")
        return eligible

    async def prepare_narrations(self, project, episode, targets, job):
        """Prepare narration before video checks; known overflow stays inside the repair loop."""
        self.require_quality_text_results(project, episode, targets)
        eligible = self.require_narration_text_results(project, episode, targets)
        # A saved visual patch must be applied against its original narration first.
        key = self.quality_text_key(project, episode)
        if project.text_cache.get(key, {}).get("status") in {"received", "ready"}:
            return
        for shot in targets:
            self.refresh_shot_voice_identity(project, episode, shot)
        for shot in eligible:
            shot.narration_timing["preparation_status"] = "preparing"
            await run_io(self.save, project)
            await run_io(self.checkpoint, job,
                         f"第 {episode.script.number} 集镜头 {shot.order}：提前准备旁白与配音")
            try:
                # Compress obvious overflow before spending on its first recording.
                await self.repair_narration_timing(project, episode, [shot], job)
                self.require_narration_repairs_ready([shot])
                try:
                    await self.prepare_voice_timing(project, shot)
                except ValueError:
                    if shot.voice.get("status") != "ready" or shot.voice.get("duration_status") != "over":
                        raise
                    # Measured overflow can occur even when the text estimate fits.
                    await self.repair_narration_timing(project, episode, [shot], job)
                    self.require_narration_repairs_ready([shot])
                    await self.prepare_voice_timing(project, shot)
            except TextSubmissionUnconfirmed:
                shot.narration_timing["preparation_status"] = "review"
                await run_io(self.save, project)
                raise
            except ValueError:
                shot.narration_timing["preparation_status"] = "review"
                await run_io(self.save, project)
                if shot.narration_timing.get("automatic_repair", {}).get("status") != "needs_edit":
                    raise
                await run_io(self.checkpoint, job,
                             f"镜头 {shot.order} 旁白仍需调整，原稿已保留；继续准备其他镜头")
                continue
            except Exception:
                shot.narration_timing["preparation_status"] = "review"
                await run_io(self.save, project)
                raise
            shot.narration_timing["preparation_status"] = "ready"
            shot.narration_timing.pop("audio_issue", None)
            await run_io(self.save, project)

    async def optimize_quality(self, project, job, numbers):
        """显式优化入口；局部修复声音及未提交分镜，复查通过后继续。

        Explicit optimization entry point; locally repair audio and unsubmitted storyboards, then
        continue after rechecks pass.
        """
        job = {**job, "_quality_structural_repair": True}
        replaced_references = set()
        reference_waits = {}
        for number in numbers:
            episode = self.episode(project, number)
            self.require_narration_text_results(project, episode, episode.shots, allow_completed=True)
            targets = [s for s in episode.shots if not s.clip and not s.remote]
            await self.recover_reference_quality_patch(project, episode, targets, job)
            try:
                if await self.recover_quality_gate(project, episode, targets, job):
                    replaced_references.add(number)
            except StoryboardReferencePending as error:
                reference_waits[number] = error
            self.require_quality_text_results(project, episode, targets, allow_stalled_shots=True)
        batch_done = []
        for number in numbers:
            if number in reference_waits:
                continue  # Video preflight still processes independent shots in this episode.
            episode = self.episode(project, number)
            stalled = self.quality_stalled_shot_ids(project, episode)
            targets = [s for s in episode.shots if not s.clip and not s.remote and s.id not in stalled]
            if (number in replaced_references
                    or episode.storyboard_draft.get("quality_optimization", {}).get("status") == "reference_recheck"):
                recheck = self.storyboard_quality_pending(project, episode, targets)
                if recheck:
                    await self.production_preflight(project, job, [(episode, recheck)], strict=False)
            blocked = set(await self.check_preflight_references(project, episode, targets, job))
            targets = [s for s in targets if s.id not in blocked]
            needs_preflight_repair = any(s.preflight.get("status") == "blocked"
                                         and s.preflight.get("issues") for s in targets)
            try:
                self.validate_storyboard_capabilities(project, targets)
            except ReferenceCapabilityError:
                await self.prepare_reference_capabilities(project, episode, targets, job)
            if any(not s.request for s in targets):
                await self.prepare_reference_capabilities(project, episode, targets, job)
            if episode.output.get("quality_status") == "review" and any(
                    issue.get("kind") != "visual" for issue in episode.output.get("quality_issues", [])):
                self.mark_export_pending(episode)
            for shot in episode.shots:
                if shot.dialogue_check.get("status") == "review":
                    previous = dict(shot.dialogue_check)
                    shot.dialogue_check = {}
                    await self.audit_native_dialogue(project, shot)
                    if previous != shot.dialogue_check:
                        self.mark_export_pending(episode)
            # Explicit optimization may repair separately mixed narration after video
            # generation. Native dialogue and authored postproduction remain unchanged.
            audio_targets = [s for s in episode.shots if s.clip and not episode.postproduction
                             and needs_voice(s, project.brief)]
            await self.repair_narration_timing(project, episode, audio_targets, job, allow_completed=True)
            self.require_narration_repairs_ready(audio_targets)
            for shot in targets:
                if shot.request:
                    await self.prepare_shot_video_model(project, shot, job)
            await run_io(self.save, project)
            if needs_preflight_repair:
                try:
                    await self.optimize_episode_preflight(project, episode, job, shot_ids=[s.id for s in targets])
                except StoryboardReferencePending as error:
                    reference_waits[number] = error
                else:
                    batch_done.append(number)
            else:
                await self.repair_narration_timing(project, episode, targets, job)
                self.require_narration_repairs_ready(targets)
                for shot in targets:
                    if shot.preflight.get("status") == "blocked":
                        shot.preflight = {}
                if not blocked:
                    episode.preflight = {}
                await run_io(self.save, project)
        await self.execute({**job, "stage": "auto", "episode_numbers": numbers,
                            "_quality_batch_done": batch_done})
        latest = await run_io(self.project, project.id)
        self.require_quality_recovery_finished(latest, job, numbers)
        for number, error in reference_waits.items():
            if any(self.storyboard_reference_repairs(latest, shot) for shot in self.episode(latest, number).shots):
                raise error

    def require_quality_recovery_finished(self, project, job, numbers, shot_ids=None):
        """未收敛回队自动继续；达到上限明确失败，不能伪装制作完成。

        Requeue unconverged work automatically; fail explicitly at the limit rather than claiming
        production is complete.
        """
        pending, reference_blocked = False, False
        errors = []
        for number in numbers:
            episode = self.episode(project, number)
            state = episode.storyboard_draft.get("quality_optimization", {})
            blocked = [s for s in episode.shots if (not shot_ids or s.id in shot_ids)
                       and not s.clip and not s.remote and s.preflight.get("status") == "blocked"]
            reference_blocked |= any(s.preflight.get("reference_block") for s in blocked)
            targets = [s for s in blocked if not s.preflight.get("reference_block")]
            stalled = self.quality_stalled_shot_ids(project, episode)
            if stalled_shot := next((s for s in targets if s.id in stalled), None):
                errors.append(stalled_shot.preflight.get("optimization", {}).get("message")
                              or self.quality_pause_message(state))
            elif targets and state.get("status") == "paused" and state.get("job_id") == job["id"]:
                if state.get("rounds", 0) >= self.QUALITY_REPAIR_TOTAL_ROUNDS:
                    errors.append("自动优化达到本任务轮数上限，未通过的镜头和修复依据已保存；任务尚未完成")
                elif any(s.preflight.get("technical_issues") for s in targets):
                    pending = True
                else:
                    messages = (public_error(issue) for s in targets for issue in s.preflight.get("issues", []))
                    errors.append(next((message for message in messages if message != DEFAULT_MESSAGE),
                                       "生成前问题尚未解决"))
        if pending:
            raise Pending("自动优化正在继续，修复进度已保存，无需再次点击")
        if reference_blocked:
            raise ValueError(REFERENCE_REPLACEMENT_REQUIRED)
        if errors:
            raise ValueError(errors[0])

    def voice_fingerprint(self, project, shot):
        model_id, spec = self.narration_spec(project.brief, shot)
        content = {"narration": shot.narration, "model_id": model_id, "model": spec.model,
                   "voice_id": spec.voice_id,
                   "voice_setting": spec.voice_setting.model_dump(),
                   "audio_setting": spec.audio_setting.model_dump(),
                   **({"language": spec.speech_language, "instructions": spec.speech_instructions}
                      if spec.provider in {"qwen-tts", "cosyvoice"} else {})}
        return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    async def revise_narrations(self, project, episode, job):
        await self.prepare_narrations(project, episode, episode.shots, job)

    async def measure_voice(self, project, shot):
        path = await self.media.path_async(shot.voice["file"])
        seconds = await self.media.duration(path)
        over = seconds > voice_window(shot) + AUDIO_TOLERANCE_SECONDS
        shot.voice.update(status="ready", seconds=seconds, duration_status="over" if over else "fits")
        shot.narration_timing.update(actual_seconds=seconds, actual_status="over" if over else "fits")
        await run_io(self.save, project)
        return over
