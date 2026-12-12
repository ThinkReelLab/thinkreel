# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Update project requirements without invalidating generated artifacts."""
import re
from app.domain import Brief


class ProjectEditOperations:
    def update_project(self, id, changes):
        allowed = {"title", "source", "requirements", "style", "episodes", "episode_seconds",
                   "shot_seconds", "ratio", "image_size", "native_audio", "voiceover",
                   "content_language"}
        if not changes or set(changes) - allowed:
            raise ValueError("请提供明确的项目修改字段")
        project = self.project(id)
        values = {**project.brief.model_dump(), **changes}
        requested_seconds = values["episode_seconds"]
        if {"episode_seconds", "shot_seconds"} & changes.keys():
            seconds = values["shot_seconds"]
            if isinstance(seconds, int) and 1 <= seconds <= 3600:
                values["episode_seconds"] = ((requested_seconds + seconds - 1) // seconds) * seconds
        candidate = Brief.model_validate(values)
        if "shot_seconds" in changes and "requirements" not in changes:
            # Synchronize old explicit timing hints so later cloning cannot restore the old value.
            candidate.requirements = re.sub(
                r"((?:每(?:个)?镜(?:头)?|单镜(?:头)?)\s*(?:时长)?\s*(?:为|是|[:：])?\s*)\d+(\s*秒)",
                lambda match: f"{match[1]}{candidate.shot_seconds}{match[2]}", candidate.requirements)
            candidate.requirements = re.sub(
                r"((?:each shot|per shot)\s*(?::|is|lasts)?\s*)\d+(\s*(?:seconds?|s)\b)",
                lambda match: f"{match[1]}{candidate.shot_seconds}{match[2]}",
                candidate.requirements, flags=re.I)
            candidate.requirements = re.sub(
                r"\d+(\s*(?:seconds?|s)\s*(?:each|per shot)\b)",
                lambda match: f"{candidate.shot_seconds}{match[1]}",
                candidate.requirements, flags=re.I)
            candidate.requirements = re.sub(
                r"\d+(\s*(?:个?镜(?:头)?|shots?)\s*[×x*]\s*)\d+(\s*(?:秒|seconds?|s))",
                lambda match: f"{candidate.episode_seconds // candidate.shot_seconds}"
                              f"{match[1]}{candidate.shot_seconds}{match[2]}",
                candidate.requirements, flags=re.I)
        changed = {key: {"before": getattr(project.brief, key), "after": getattr(candidate, key)}
                   for key in allowed if getattr(project.brief, key) != getattr(candidate, key)}
        if not changed:
            return project, {"status": "unchanged", "changes": {}, "versioned": False}
        self.editable(project)
        structural = bool(set(changed) - {"title"})
        generated = bool(project.script_options or project.candidates or project.selected_script
                         or project.episodes or project.assets or project.text_cache)
        versioned = structural and generated
        if structural:
            self.settings.validate_brief(candidate)
        if versioned:
            if candidate.title == project.brief.title:
                suffix = " (Revised)" if candidate.content_language == "en" else "（调整版）"
                candidate.title = candidate.title[:120 - len(suffix)] + suffix
            # The explicit edit outranks duration hints inherited in old requirements.
            updated = self.create(candidate, resolve_requirements=False)
            strategy = self.latest_strategy(id)
            if strategy:
                self.save_note(updated.id, "strategy", strategy["content"])
            self.save_note(updated.id, "project_revision", {
                "source_project_id": id, "changes": changed,
                "notice": "同题材调整版；原项目的剧本、素材、成片和费用保留。"})
        else:
            project.brief = candidate
            self.save(project)
            updated = project
        return updated, {"status": "versioned" if versioned else "updated",
                         "versioned": versioned, "changes": changed,
                         "requested_episode_seconds": requested_seconds,
                         "episode_seconds": candidate.episode_seconds,
                         "shot_seconds": candidate.shot_seconds,
                         "notice": ("已建立同题材调整版，原项目内容和费用保留；"
                                    "调整版尚未重新生成内容，请按新的制作要求继续创作。"
                                    if versioned else "已修改当前项目。")
                         + (f"每集时长已对齐到 {candidate.episode_seconds} 秒。"
                            if requested_seconds != candidate.episode_seconds else "")}
