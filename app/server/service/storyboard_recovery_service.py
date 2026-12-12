# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Locate interrupted storyboard requests and authorize one exact paid replay."""
import re
from contextvars import ContextVar

from app.domain import Stage, Submit
from app.domain.errors import TextSubmissionUnconfirmed


storyboard_request = ContextVar("storyboard_request", default=None)
STORYBOARD_GATEWAY_TIMEOUT = "分镜文本请求遇到模型服务网关超时，原稿已保存；请使用本集分镜恢复入口。"
STORYBOARD_SERVICE_UNAVAILABLE = "分镜文本请求遇到模型服务异常，原稿已保存；请使用本集分镜恢复入口。"
STORYBOARD_UNCONFIRMED = "分镜文本请求未返回可确认结果，原稿已保存；请使用本集分镜恢复入口。"
STORYBOARD_REPLAY_CHANGED = "分镜恢复输入已改变，无法重试原请求；本次未提交新请求，原草稿已保留。"


def storyboard_retry_archive(scope):
    recovery = scope["recovery"]
    return f"retry:{recovery['input_key']}:{scope['job_id']}"


def storyboard_replay_pending(project, scope):
    return bool(scope and scope.get("recovery") and storyboard_retry_archive(scope) not in project.text_cache)


def storyboard_failure_message(status):
    if status in {504, 522, 524}:
        return STORYBOARD_GATEWAY_TIMEOUT
    if status in {502, 503, 523}:
        return STORYBOARD_SERVICE_UNAVAILABLE
    return STORYBOARD_UNCONFIRMED


class StoryboardRecoveryOperations:
    def storyboard_text_recovery(self, project, episode):
        """Expose only the current unfinished batch, never older, unrelated receipts."""
        start = len(episode.shots) + 1
        number = episode.script.number
        if start > project.brief.episode_seconds // project.brief.shot_seconds:
            return None
        pending = [(key, cache) for key, cache in project.text_cache.items()
                   if cache.get("status") == "submitting" and
                   cache.get("schema") in {"ShotPlan", "CreativeReview", "NarrationRevision"}]
        for key, cache in sorted(pending, key=lambda item: item[1].get("submitted_at", ""), reverse=True):
            scope = cache.get("storyboard_scope")
            if scope and (scope["episode_number"], scope["start"]) == (number, start):
                return key, cache, scope
        legacy = [(key, cache) for key, cache in pending if not cache.get("storyboard_scope")
                  and cache.get("submitted_at") and cache.get("failure", {}).get("at")]
        if not legacy:
            return None
        draft = episode.storyboard_draft
        for job in sorted(self.jobs(project.id), key=lambda item: item["created_at"], reverse=True):
            if job["stage"] not in {"auto", "storyboard"} or job["status"] not in {"failed", "cancelled"}:
                continue
            events = job.get("events", [])
            if not events or events[-1].get("stage") != "storyboard":
                continue
            selected = next((event["message"] for event in reversed(events)
                             if re.fullmatch(r"处理第 \d+ 集", event["message"])), "")
            if selected != f"处理第 {number} 集":
                continue
            if draft.get("job_id") and draft["job_id"] != job["id"]:
                continue
            candidates = [(key, cache) for key, cache in legacy if
                          job["created_at"] <= cache["submitted_at"] <= cache["failure"]["at"] <= job["updated_at"]]
            if len(candidates) != 1:
                continue
            key, cache = candidates[0]
            range_event = next((event for event in reversed(events)
                                if re.fullmatch(fr"第 {number} 集分镜 {start}[–-]\d+", event["message"])), None)
            end = int(re.split(r"[–-]", range_event["message"])[-1]) if range_event else None
            context_at = next((event["at"] for event in reversed(events)
                               if event["message"] == "开始 storyboard"), job["created_at"])
            return key, cache, {"job_id": job["id"], "episode_number": number, "start": start,
                                 "end": end, "context_at": context_at}
        return None

    def require_storyboard_text_recovery(self, project, numbers):
        for number in numbers:
            if self.storyboard_text_recovery(project, self.episode(project, number)):
                raise TextSubmissionUnconfirmed(STORYBOARD_UNCONFIRMED)

    def queue_storyboard_text_recovery(self, project, number, input_key, paid, key, scope):
        if not paid:
            raise TextSubmissionUnconfirmed("请确认重试该分镜文本可能再次计费")
        self.validate_stage(project, Stage.STORYBOARD, [number])
        job = self.new_job(project, Submit(stage=Stage.STORYBOARD, episode_numbers=[number]), key, [number])
        job["payload"].update(text_recovery={"input_key": input_key, "allow_paid_retry": True},
                              storyboard_recovery={**scope, "input_key": input_key})
        self.storage.save("jobs", job)
        return job

    @staticmethod
    def storyboard_job_history(project, jobs):
        """Project retry lineage onto old failures without changing stored history."""
        by_id = {job["id"]: job for job in jobs}
        recovered = {}
        for job in jobs:
            recovery = job.get("payload", {}).get("storyboard_recovery")
            if not recovery or job["status"] != "succeeded":
                continue
            recovered_by = job["id"]
            scope = recovery
            while scope:
                cache = project.text_cache.get(f"retry:{scope['input_key']}:{job['id']}", {})
                if not cache:
                    break
                origin = by_id.get(scope["job_id"])
                if not origin or origin["id"] in recovered:
                    break
                status = cache.get("failure", {}).get("http_status")
                recovered[origin["id"]] = {"gateway_error": status if status in {502, 503, 504, 522, 523, 524}
                                           else None, "recovered_by": recovered_by}
                job, scope = origin, origin.get("payload", {}).get("storyboard_recovery")
        return [{**job, "storyboard_incident": recovered[job["id"]]} if job["id"] in recovered
                else job for job in jobs]
