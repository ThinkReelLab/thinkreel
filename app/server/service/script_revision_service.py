# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""修订方向初稿或完整候选，提交结果和历史版本。"""
import json

from app.domain import ScriptCandidate, ScriptResult, Stage, uid
from app.domain.entities import ScriptOptionRevisionResult
from app.storage.errors import Conflict
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.utils.time import now


class ScriptRevisionOperations:
    @staticmethod
    def normalize_script_revision(result, candidate, number):
        """单候选单集的归属由请求决定，模型只负责可编辑的分集内容。

        The request determines candidate and episode ownership; the model edits only episode content.
        """
        if len(result.candidates) != 1:
            raise ValueError("修订必须只返回指定候选的当前集")
        revised = result.candidates[0]
        if len(revised.episodes) != 1 or revised.episodes[0].number != number:
            raise ValueError("修订必须只包含指定集号，不得增加、删除或重编号分集")
        normalized = result.model_copy(deep=True)
        normalized.candidates[0].id = candidate.id
        normalized.candidates[0].title = candidate.title
        normalized.candidates[0].rationale = candidate.rationale
        return normalized

    async def ensure_script_revision(self, project, job, task, result, candidate, number, mock):
        """结构错误最多纠正两轮；已有请求仍由文本缓存防止重复提交。

        Correct structural errors at most twice; text caches still prevent duplicate submissions of
        existing requests.
        """
        for attempt in range(3):
            try:
                normalized = self.normalize_script_revision(result, candidate, number)
            except ValueError as error:
                if attempt == 2:
                    raise ValueError("剧本修改的分集结构经两轮自动纠正仍不符合要求；原稿和已完成分集已保留") from error
                await run_io(self.checkpoint, job,
                             f"第 {number} 集：正在自动纠正剧本修改范围，第 {attempt + 1}/2 轮")
                repair = prompts.render(
                    "production/script_revision_repair.md", task=task,
                    content=result.model_dump_json(), error=str(error), attempt=attempt + 1)
                result = await self.text(project, repair, ScriptResult, mock)
                continue
            if normalized != result:
                await run_io(self.checkpoint, job,
                             f"第 {number} 集：已自动还原候选固定信息，保留剧本正文修改")
            return normalized

    def revision_candidate(self, project, candidate_id):
        if project.selected_script and not self.can_revise_selected_script(project):
            raise Conflict("该剧本已有参考素材或分镜等下游内容；请确认创建剧本新版本以保留旧产物")
        self.unproduced(project)
        if project.selected_script and candidate_id != project.selected_script:
            raise Conflict("当前项目已选中剧本，请修改当前选中的稿件")
        candidate = next((c for c in project.candidates if c.id == candidate_id), None)
        if not candidate:
            raise ValueError("剧本候选不存在")
        self.validate_scripts(project, [candidate])
        return candidate

    @staticmethod
    def can_revise_selected_script(project):
        return not project.assets and not any(
            e.shots or e.output or e.output_history or e.storyboard_draft for e in project.episodes)

    def revise_script(self, id, request, key):
        if not key or len(key) > 150:
            raise ValueError("请提供有效 Idempotency-Key")
        payload = {**request.model_dump(mode="json"), "script_operation": "revise"}
        if not payload["all_options"]:
            del payload["all_options"]
        for existing in self.jobs(id):
            if existing["key"] == key:
                recorded = {k: v for k, v in existing["payload"].items()
                            if k not in {"original", "strategy", "request_context"}}
                if recorded.get("script_operation") == "revise_options":
                    recorded["script_operation"] = "revise"
                if recorded != payload:
                    raise Conflict("同一幂等键不能提交不同任务")
                return existing
        project = self.project(id)
        self.editable(project)
        if request.all_options or (not project.selected_script
                and any(c.id == request.candidate_id for c in project.script_options)):
            if project.selected_script or not project.script_options:
                raise Conflict("只有完整剧本确认前才能修改方向初稿")
            if set(request.episode_numbers) - {1}:
                raise ValueError("方向初稿只包含第 1 集样稿")
            payload["script_operation"] = "revise_options"
            original = [c.model_dump() for c in project.script_options]
            numbers = [1]
        else:
            candidate = self.revision_candidate(project, request.candidate_id)
            numbers = sorted(set(request.episode_numbers or [e.number for e in candidate.episodes]))
            if not set(numbers).issubset({e.number for e in candidate.episodes}):
                raise ValueError("修改集数不属于当前候选剧本")
            original = candidate.model_dump()
        job = {"id": uid(), "revision": 0, "project_id": id, "key": key,
               "payload": {**payload, "original": original,
                           "strategy": self.creative_notes(id), "request_context": prompts.context(project)},
               "stage": Stage.SCRIPT.value,
               "episode_numbers": numbers, "status": "queued", "created_at": now(), "updated_at": now(),
               "cancel_requested": False, "error": "", "events": []}
        self.storage.save("jobs", job)
        return job

    async def execute_script_option_revision(self, project, job):
        if any(item["job_id"] == job["id"] for item in project.script_revisions):
            return
        payload = job["payload"]
        options = project.script_options
        if project.selected_script or [c.model_dump() for c in options] != payload["original"]:
            raise Conflict("方向初稿已改变，请根据当前版本重新提出修改")
        targets = {c.id: c for c in options if payload.get("all_options") or c.id == payload["candidate_id"]}
        context = {
            "revision_id": job["id"], "feedback": payload["feedback"],
            "source": await self.source(project, job),
            "directions": [{"position": i, "editable": c.id in targets, **c.model_dump()}
                           for i, c in enumerate(options, 1)],
            "strategy": payload["strategy"],
        }
        task = prompts.render("production/script_option_revision.md", request=payload["request_context"],
                              content=json.dumps(context, ensure_ascii=False))
        mock = {"candidates": [c.model_copy(deep=True).model_dump() for c in targets.values()]}
        for candidate in mock["candidates"]:
            note = "Offline revision request" if project.brief.content_language == "en" else "离线修订要求"
            candidate["episodes"][0]["script"] += f"\n[{note}] {payload['feedback']}"
        await run_io(self.checkpoint, job, f"按要求修改 {len(targets)} 个方向初稿")
        prompt = task
        for attempt in range(2):
            result = self.completed_script(project, prompt, ScriptOptionRevisionResult)
            if result is None:
                result = await self.text(project, prompt, ScriptOptionRevisionResult, mock)
            revised = {c.id: c for c in result.candidates}
            try:
                if revised.keys() != targets.keys() or len(result.candidates) != len(targets):
                    raise ValueError("只返回指定方向，保留原有 ID，各返回一次")
                if any([e.number for e in c.episodes] != [1] for c in revised.values()):
                    raise ValueError("每个方向只能包含一个第 1 集样稿")
                merged = [revised.get(c.id, c) for c in options]
                if len({c.episodes[0].script.strip() for c in merged}) != len(merged):
                    raise ValueError("各方向须保留不同的首集样稿")
                if merged == options:
                    raise ValueError("返回内容与当前初稿完全相同，请落实本次修改")
                break
            except ValueError as error:
                if attempt:
                    raise ValueError("方向初稿修改未通过检查，原稿已保留。请核对修改范围后再提交。") from error
                prompt = (f"{task}\n\n上次响应未通过检查：{error}\n"
                          f"上次响应：{result.model_dump_json()}\n请纠正后重新返回完整的目标方向。")
        await run_io(self.checkpoint, job, "方向初稿修改完成，上一版已保留，可继续比较和选择")
        changed = {id for id in targets if targets[id] != revised[id]}
        for id in targets:
            if id not in changed:
                continue
            project.script_revisions.append({
                "job_id": job["id"], "candidate_id": id, "operation": "revise_options",
                "feedback": payload["feedback"], "episode_numbers": [1], "created_at": now(),
                "previous": targets[id].model_dump(), "revised": revised[id].model_dump(),
            })
            project.script_alternates.pop(id, None)
        if project.script_choice in changed:
            project.script_choice = None
            project.candidates = []
            project.script_draft = {}
        project.script_options = merged
        await run_io(self.save, project)

    async def execute_script_revision(self, project, job):
        if any(item["job_id"] == job["id"] for item in project.script_revisions):
            return
        payload = job["payload"]
        candidate = self.revision_candidate(project, payload["candidate_id"])
        if candidate.model_dump() != payload["original"]:
            raise Conflict("原候选已改变，请根据当前版本重新提出修改")
        working = candidate.model_copy(deep=True)
        state = project.script_draft if project.script_draft.get("job_id") == job["id"] else {}
        completed = dict(state.get("completed", {}))
        for index, episode in enumerate(working.episodes):
            if str(episode.number) in completed:
                working.episodes[index] = type(episode).model_validate(completed[str(episode.number)])
        notes = payload.get("strategy", [])
        source = await self.source(project, job)
        for index, episode in enumerate(working.episodes):
            number = episode.number
            if number not in job["episode_numbers"] or str(number) in completed:
                continue
            await run_io(self.checkpoint, job, f"按修改要求调整「{candidate.title}」第 {number} 集")
            context = {
                "revision_id": job["id"], "feedback": payload["feedback"],
                "source": source,
                "candidate_id": candidate.id, "title": candidate.title, "rationale": candidate.rationale,
                "current_episode": episode.model_dump(),
                "episode_outline": [{"number": e.number, "synopsis": e.synopsis,
                                     "hook": e.hook, "cliffhanger": e.cliffhanger} for e in working.episodes],
                "neighbors": [e.model_dump() for e in working.episodes[max(0, index - 1):index + 2]],
                "strategy": notes,
            }
            task = prompts.render("production/script_revision.md",
                                  request=payload.get("request_context", prompts.context(project)),
                                  content=json.dumps(context, ensure_ascii=False))
            mock_candidate = ScriptCandidate(id=candidate.id, title=candidate.title,
                                             rationale=candidate.rationale, episodes=[episode.model_copy(deep=True)])
            mock_candidate.episodes[0].script += "\n（离线修订示例）" + payload["feedback"]
            result = self.completed_script(project, task, ScriptResult)
            if result is None:
                result = await self.text(project, task, ScriptResult,
                                         {"candidates": [mock_candidate.model_dump()]})

            def validate(result, number=number):
                if len(result.candidates) != 1:
                    raise ValueError("修订必须只返回指定候选的当前集")
                revised = result.candidates[0]
                if (revised.id, revised.title, revised.rationale, [e.number for e in revised.episodes]) != (
                        candidate.id, candidate.title, candidate.rationale, [number]):
                    raise ValueError("修订改变了候选标识或分集结构")
                return revised.episodes[0]

            result = await self.ensure_script_revision(
                project, job, task, result, candidate, number,
                {"candidates": [mock_candidate.model_dump()]})

            async def prepare_revision(draft, number=number):
                normalized = self.normalize_script_revision(draft, candidate, number)
                if normalized != draft:
                    await run_io(self.checkpoint, job,
                                 f"第 {number} 集：已自动还原候选固定信息，保留审稿优化内容")
                return normalized

            async def publish(draft, round_number, number=number, validate=validate):
                validate(draft)
                project.script_draft = {
                    "operation": "revise", "job_id": job["id"], "candidate_id": candidate.id,
                    "feedback": payload["feedback"], "episode_number": number, "round": round_number,
                    "completed": completed, "candidates": [c.model_dump() for c in draft.candidates],
                }
                await run_io(self.save, project)

            result = await self.refine_creative(project, job, f"用户修订第 {number} 集", task,
                                                result, context, on_draft=publish,
                                                prepare_revision=prepare_revision, require_acceptance=True)
            working.episodes[index] = validate(result)
            completed[str(number)] = working.episodes[index].model_dump()
            project.script_draft["completed"] = dict(completed)
            await run_io(self.save, project)
        self.validate_scripts(project, [working])
        selected = project.selected_script == candidate.id
        await run_io(self.checkpoint, job, "当前剧本已更新；上一版已保留" if selected else
                     "剧本修改完成，等待选择；上一版已保留")
        project.script_revisions.append({"job_id": job["id"], "candidate_id": candidate.id,
                                        "feedback": payload["feedback"], "episode_numbers": job["episode_numbers"],
                                        "created_at": now(), "previous": candidate.model_dump(),
                                        "revised": working.model_dump()})
        project.candidates = [working if c.id == candidate.id else c for c in project.candidates]
        if selected:
            revised_episodes = {e.number: e for e in working.episodes}
            for episode in project.episodes:
                episode.script = revised_episodes[episode.script.number]
        project.script_draft = {}
        await run_io(self.save, project)
