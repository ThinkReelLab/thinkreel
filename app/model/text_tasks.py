# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""后台文本任务策略；局部模型副本不改变聊天或其他项目的配置。

Background text-task policy; local model copies do not alter chat or other project
configurations.
"""
from contextlib import contextmanager
from contextvars import ContextVar


current_text_task = ContextVar("production_text_task", default="default")
current_review_checks = ContextVar("production_review_checks", default=0)
SCRIPT_REVIEW_TASKS = {"script_review", "script_recheck", "script_review_recovery"}
SCRIPT_OUTPUT_LIMITS = {"script_options": 8192, "script_review": 12288, "script_recheck": 8192,
                        "script_review_recovery": 16384}


def script_output_limit(spec, task, checks=0):
    return min(spec.script_max_tokens or spec.max_tokens,
               max(SCRIPT_OUTPUT_LIMITS[task], 4096 + checks * 320))


@contextmanager
def text_task(task, *, review_checks=0):
    token = current_text_task.set(task)
    checks_token = current_review_checks.set(review_checks)
    try:
        yield
    finally:
        current_review_checks.reset(checks_token)
        current_text_task.reset(token)


def text_task_spec(spec, schema):
    if schema.__name__ == "ShotPlan":
        effective = spec.model_copy(update={
            "max_tokens": spec.storyboard_max_tokens or spec.max_tokens})
        return effective, {"task": "storyboard", "thinking": effective.thinking,
                           "max_tokens": effective.max_tokens, "model": effective.model,
                           "base_url": effective.base_url, "temperature": effective.temperature}
    task = {"ScriptResult": "script", "ScriptOptions": "script_options",
            "ScriptOptionRevisionResult": "script_options"}.get(
        schema.__name__, current_text_task.get())
    if task == "script_options" or task in SCRIPT_REVIEW_TASKS and schema.__name__ == "CreativeReview":
        # Ordinary review is independent of the creative-writing reasoning allowance.
        # Only send the thinking protocol when this model explicitly configures it.
        updates = {"max_tokens": script_output_limit(spec, task, current_review_checks.get())}
        if spec.thinking is not None or spec.script_thinking is not None:
            updates["thinking"] = "disabled"
        effective = spec.model_copy(update=updates)
        return effective, {"task": task, "thinking": effective.thinking,
                           "max_tokens": effective.max_tokens, "model": effective.model,
                           "base_url": effective.base_url, "temperature": effective.temperature}
    if task != "script":
        return spec, None
    updates = {}
    if spec.script_thinking is not None:
        updates["thinking"] = spec.script_thinking
    if spec.script_max_tokens is not None:
        updates["max_tokens"] = spec.script_max_tokens
    effective = spec.model_copy(update=updates)
    profile = {"task": task, "thinking": effective.thinking, "max_tokens": effective.max_tokens,
               "model": effective.model, "base_url": effective.base_url, "temperature": effective.temperature}
    return effective, profile


def compatible_review_profile(previous, current):
    """Reuse the same paid review across policy changes, keeping provider identity fixed."""
    return (current is not None and current.get("task") in SCRIPT_REVIEW_TASKS
            and (previous is None or all(previous.get(key) == current.get(key)
                                         for key in ("model", "base_url", "temperature"))))


def storyboard_batch_size(spec):
    """Leave space for verbose speech/state fields; never assume twenty shots fit."""
    effective_tokens = getattr(spec, "storyboard_max_tokens", None) or spec.max_tokens
    return max(1, min(8, (effective_tokens - 1024) // 2048))
