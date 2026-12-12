# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Normalize unambiguous generated shot times before strict domain validation."""
import copy
import math

from app.domain import Cue, ShotPlan
from app.domain.subtitle import canonical_subtitle_cues, pair_subtitle_cues
from app.model.providers.recovery import unique_object
import json


def normalize_storyboard(value, expected, *, voiceover=False, preserve_identity=True):
    """Use the requested layout, never infer offsets from malformed output."""
    value = copy.deepcopy(value)
    shots, layout = value.get("shots"), expected.get("shots")
    if not isinstance(shots, list) or not layout or len(shots) != len(layout):
        raise ValueError("分镜数量与请求不一致")
    if [(s.get("order"), s.get("duration")) for s in shots if isinstance(s, dict)] != [
            (s["order"], s["duration"]) for s in layout]:
        raise ValueError("分镜顺序或时长与请求不一致")
    if preserve_identity and [s.get("id") for s in shots] != [s["id"] for s in layout]:
        raise ValueError("分镜修复不能改变镜头标识")
    for shot, before in zip(shots, layout, strict=True):
        duration = before["duration"]
        # Project storyboards use a fixed shot duration, including later/focused batches.
        offset = (before["order"] - 1) * duration
        windows = []
        for field in ("speech_plan", "speech_beats", "subtitle_cues"):
            entries = shot.get(field) or []
            if not isinstance(entries, list):
                raise ValueError("时间轴须为列表")
            for entry in entries:
                if not isinstance(entry, dict):
                    raise ValueError("时间轴须为对象")
                start, end = entry.get("start"), entry.get("end")
                if any(isinstance(t, bool) or not isinstance(t, (int, float))
                       or not math.isfinite(t) for t in (start, end)):
                    raise ValueError("时间轴须为有限秒数")
                windows.append((entry, start, end))
        narration = shot.get("narration_start", 0)
        if isinstance(narration, bool) or not isinstance(narration, (int, float)) or not math.isfinite(narration):
            raise ValueError("旁白开始时间无效")
        active = bool(shot.get("narration")) or narration != 0
        local = all(0 <= a < b <= duration for _, a, b in windows) and (
            not active or 0 <= narration < duration)
        absolute = all(offset <= a < b <= offset + duration for _, a, b in windows) and (
            not active or offset <= narration < offset + duration)
        if not local:
            if not absolute or not offset:
                raise ValueError("镜内时间与整集时间混用或越界，不能确定性换算")
            if any(shot.get(k) or before.get(k) for k in ("voice", "remote", "clip", "narration_timing")):
                raise ValueError("已制作或实测时间轴不能自动换算")
            for entry, start, end in windows:
                entry.update(start=start - offset, end=end - offset)
            if active:
                shot["narration_start"] = narration - offset
        # A generated single post-production line reserves the remaining shot;
        # its authored short end is not a measured recording. Native windows stay exact.
        lines = shot.get("speech_plan") or []
        if (voiceover and len(lines) == 1 and lines[0].get("source") == "voiceover"
                and lines[0].get("delivery") in {"narration", "off_screen"}
                and lines[0].get("text") == shot.get("narration")
                and lines[0].get("start") == shot.get("narration_start", 0)
                and not any(shot.get(k) or before.get(k) for k in ("voice", "remote", "clip", "narration_timing"))):
            lines[0]["end"] = duration
    result = ShotPlan.model_validate(value)
    if len({s.id for s in result.shots}) != len(result.shots):
        raise ValueError("分镜标识不能重复")
    for shot in result.shots:
        shot.subtitle_cues = canonical_subtitle_cues(shot)
    return result


def parse_storyboard(output):
    content = output.strip()
    if content.startswith("```") and "\n" in content:
        content = content.split("\n", 1)[1].rsplit("```", 1)[0]
    value = json.loads(content, object_pairs_hook=unique_object)
    if not isinstance(value, dict):
        raise ValueError("分镜须为 JSON 对象")
    return value


def protect_storyboard_content(original, result):
    """A format correction cannot remove authored text or change its sound identity."""
    if not original or not isinstance(original.get("shots"), list) or not original["shots"]:
        return
    before = original["shots"]
    after = result.model_dump()["shots"]
    if not all(isinstance(s, dict) and "order" in s for s in before):
        return
    if [s["order"] for s in before] != [s["order"] for s in after]:
        raise ValueError("格式纠正不能删除或移动原有镜头")
    fields = ("id", "beat", "visual", "camera", "start_state", "end_state", "continuity",
              "narration", "sound", "asset_ids", "asset_variants", "audio_source")
    for source, target in zip(before, after, strict=True):
        if any(name in source and source[name] != target.get(name) for name in fields):
            raise ValueError("格式纠正不能改写原分镜、台词或素材绑定")
        for field in ("speech_plan", "speech_beats", "subtitle_cues"):
            entries = source.get(field)
            if not isinstance(entries, list):
                continue
            corrected = target.get(field) or []
            if field == "subtitle_cues":
                # Compare logical captions so representing a bilingual pair on
                # two lines doesn't count as dropping one of the original cues.
                try:
                    entries = [cue.model_dump() for cue in pair_subtitle_cues(
                        [Cue.model_validate(entry) for entry in entries])]
                except ValueError:
                    pass  # If the raw interval cannot be parsed, still protect its text.
            if len(entries) != len(corrected):
                raise ValueError("格式纠正不能增删原有台词、字幕或声音节拍")
            for entry, revised in zip(entries, corrected, strict=True):
                if not isinstance(entry, dict):
                    continue
                if any(name in entry and entry[name] != revised.get(name)
                       for name in ("text", "speaker", "source", "delivery", "alignment")):
                    raise ValueError("格式纠正必须保留字幕台词原文与声音身份")
