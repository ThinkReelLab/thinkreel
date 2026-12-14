# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Validate generated storyboard structure and correct it before publishing."""
import json
import hashlib

from app.domain import ShotPlan
from app.domain.asset_visuals import asset_prompt_context
from app.domain.production_scope import planning_assets, shot_assets
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.model.providers.partial import storyboard_prefix
from app.model.providers.text_output import TextOutputError
from app.model.text_tasks import storyboard_batch_size
from app.server.service.storyboard_timing import normalize_storyboard, parse_storyboard, protect_storyboard_content
from app.server.service.budget_service import settle


class StoryboardPlanOperations:
    async def shot_plan_text(self, project, prompt, mock_value, *, preserve_identity=True):
        """Recover complete known responses; bounded corrections reuse their own cache."""
        current_prompt = prompt
        original_content = None
        original_output = None
        for round_number in range(3):
            try:
                result = await self.text(project, current_prompt, ShotPlan, mock_value)
            except TextOutputError as error:
                if error.finish_reason == "length":
                    raise
                if original_output is None:
                    original_output = error.output
                    try:
                        original_content = parse_storyboard(error.output)
                    except (ValueError, RecursionError):
                        pass
                try:
                    result = normalize_storyboard(parse_storyboard(error.output), mock_value,
                                                  voiceover=project.brief.voiceover,
                                                  preserve_identity=preserve_identity)
                    protect_storyboard_content(original_content, result)
                except (ValueError, TypeError, KeyError, RecursionError) as local_error:
                    # Derive feedback from the receipt, never from provider/cache exception
                    # decoration: a restart must produce the same correction input key.
                    feedback = str(local_error)
                    result = None
                if result is not None:
                    # Retain the paid raw receipt, its usage and billing as well as the recovery.
                    for key, cache in list(project.text_cache.items()):
                        if (cache.get("status") in {"invalid", "received"}
                                and cache.get("schema") in {None, "ShotPlan"}
                                and cache.get("result", {}).get("output") == error.output):
                            settle(project, cache.get("billing"), cache.get("usage"))
                            # Archive through the existing result payload envelope so large
                            # receipts do not overflow the bounded operation metadata column.
                            archive_key = "recovered:" + key
                            project.text_cache[archive_key] = {
                                **cache, "status": "superseded", "original_key": key}
                            cache.update(status="ready", raw_result_key=archive_key,
                                         result=result.model_dump(), recovery="shot-local-timeline-v1")
                    await run_io(self.save, project)
                    return result
                if round_number == 2:
                    raise TextOutputError(
                        "分镜格式经两轮纠正仍未通过，响应与用量已保存；请查看具体分镜约束：" + str(error),
                        error.output, error.usage, error.finish_reason) from error
                # Original prompt + exact saved response produce a stable correction identity.
                current_prompt = prompts.render(
                    "production/storyboard_format_repair.md", task=prompt,
                    content=original_output, issues=feedback,
                    layout=json.dumps([{"order": s["order"], "duration": s["duration"],
                                        **({"id": s["id"]} if preserve_identity else {})}
                                       for s in mock_value["shots"]], ensure_ascii=False))
            else:
                try:
                    normalized = normalize_storyboard(result.model_dump(), mock_value,
                                                      voiceover=project.brief.voiceover,
                                                      preserve_identity=preserve_identity)
                    protect_storyboard_content(original_content, normalized)
                    return normalized
                except ValueError as error:
                    # Only known returned content can trigger correction, never transport or
                    # unknown-submission exceptions from text().
                    if round_number == 2:
                        raise TextOutputError("分镜时间轴经两轮纠正仍未通过：" + str(error),
                                              result.model_dump_json(), {}) from error
                    if original_output is None:
                        original_output = result.model_dump_json()
                        original_content = result.model_dump()
                    current_prompt = prompts.render(
                        "production/storyboard_format_repair.md", task=prompt,
                        content=original_output, issues=str(error),
                        layout=json.dumps([{"order": s["order"], "duration": s["duration"],
                                            **({"id": s["id"]} if preserve_identity else {})}
                                           for s in mock_value["shots"]], ensure_ascii=False))
        raise AssertionError("unreachable")

    async def storyboard_text(self, project, episode, job, start, remaining, notes, constraints, mock_factory):
        """Reuse the old batch before changing its range; retain only complete prefix objects."""
        _, spec = self.settings.choose("text", project.brief)
        size = min(storyboard_batch_size(spec), remaining)
        # Match persisted requests from the previous twenty-shot batching policy, too.
        for candidate in dict.fromkeys([min(20, remaining), size]):
            prompt = prompts.storyboard_prompt(
                project, episode, start, candidate, notes=notes, video_constraints=constraints)
            keys = {hashlib.sha256((value + ShotPlan.__name__).encode()).hexdigest()
                    for value in prompts.legacy_prompt_variants(prompt, ShotPlan)}
            if any(key in keys or cache.get("input_key") in keys
                   for key, cache in project.text_cache.items()):
                size = candidate
                break
        while True:
            prompt = prompts.storyboard_prompt(
                project, episode, start, size, notes=notes, video_constraints=constraints)
            try:
                result = await self.shot_plan_text(project, prompt, mock_factory(size), preserve_identity=False)
                return result, prompt, size
            except TextOutputError as error:
                if error.finish_reason != "length":
                    raise
                prefix = storyboard_prefix(error.output, start, size, project.brief.shot_seconds)
                if prefix is not None:
                    await run_io(self.checkpoint, job, f"第 {episode.script.number} 集："
                                 f"已复用截断响应中的 {len(prefix.shots)} 个完整镜头，"
                                 "未完成镜头将分批设计")
                    # Keep the raw invalid cache and its original billing. The prefix must still pass
                    # the usual structure, capability, speech and creative checks before publication.
                    prompt = prompts.storyboard_prompt(
                        project, episode, start, len(prefix.shots), notes=notes,
                        video_constraints=constraints)
                    return prefix, prompt, len(prefix.shots)
                if size == 1:
                    raise
                size = max(1, size // 2)
                await run_io(self.checkpoint, job, f"第 {episode.script.number} 集："
                             f"分镜响应截断，改为每批 {size} 个镜头；原响应与用量已保存")

    async def ensure_storyboard_plan(self, project, episode, job, result, task, start=None, count=None):
        original = result.model_copy(deep=True)
        start = start if start is not None else original.shots[0].order if original.shots else 1
        count = len(original.shots) if count is None else count
        previous = next((s for s in episode.shots if s.order == start - 1), None)
        allowed = {"visual", "camera", "beat", "sound", "start_state", "end_state",
                   "continuity", "asset_ids", "asset_variants"}
        feedback = ""
        # A repair of a complete storyboard may intentionally bind a different approved
        # asset. Only constrain new drafting, whose catalog is scoped in its prompt.
        assets = (planning_assets(project, episode)
                  if len(episode.shots) < project.brief.episode_seconds // project.brief.shot_seconds
                  else project.assets)
        available = {a.id for a in assets}
        for round_number in range(3):
            try:
                if any(shot_assets(s) - available for s in result.shots):
                    raise ValueError("分镜引用了本集范围以外的素材或说话人，请使用本集可用素材")
                if [(s.id, s.order, s.duration) for s in result.shots] != [
                        (s.id, s.order, s.duration) for s in original.shots]:
                    raise ValueError("分镜结构修复不能改变镜头标识、顺序或时长")
                for before, after in zip(original.shots, result.shots, strict=True):
                    if before.model_dump(exclude=allowed) != after.model_dump(exclude=allowed):
                        raise ValueError("分镜结构修复不能改变台词、声音计划或制作结果")
                self.validate_plan(project, result.shots, start, count, previous=previous,
                                   drafting=job.get("stage") == "storyboard" and not episode.storyboard_approved)
                return result
            except ValueError as error:
                feedback = str(error)
            if round_number == 2:
                raise ValueError("分镜结构经两轮自动纠正仍未通过，已完成内容已保留：" + feedback)
            await run_io(self.checkpoint, job, f"第 {episode.script.number} 集："
                         f"正在修正分镜结构与跨镜衔接，第 {round_number + 1} 轮")
            prompt = prompts.render(
                "production/storyboard_plan_repair.md", task=task,
                content=result.model_dump_json(), issues=feedback,
                previous=previous.model_dump_json() if previous else "无上一镜",
                assets=json.dumps([asset_prompt_context(
                    a, fields=("id", "kind", "name", "description", "invariants", "form", "variants"))
                    for a in assets if a.approved], ensure_ascii=False))
            result = await self.shot_plan_text(project, prompt, original.model_dump())
        return result
