# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""旁白画面节拍计划；保留音频和完整声音计划，句间时间明确标为估算。

Narration visual beat plan retaining audio and the full speech plan; explicitly label
inter-sentence timing as estimated.
"""
import re
import math

from app.domain.entities import SpeechBeat
from app.domain.commands import Cue
from app.domain.narration import estimate_narration
from app.domain.subtitle import SpeechTimelineError, canonical_subtitle_cues


def beat_window(shot):
    cue = shot.narration_timing.get("cue", {})
    try:
        start = float(cue.get("start", shot.narration_start))
        end = float(cue.get("end", shot.duration))
    except (AttributeError, TypeError, ValueError) as error:
        raise SpeechTimelineError(f"镜头 {shot.order} 当前配音时间窗无效，无法编排旁白节拍") from error
    if not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end <= shot.duration:
        raise SpeechTimelineError(f"镜头 {shot.order} 当前配音时间窗无效，无法编排旁白节拍")
    return start, end


def validate_speech_beats(shot):
    if not shot.speech_beats:
        return
    if shot.speech_plan and any(line.source == "native" for line in shot.speech_plan):
        raise ValueError("原生对白使用已确认 speech_plan，不可另行改写旁白节拍")
    if "".join(beat.text for beat in shot.speech_beats) != shot.narration:
        raise ValueError("旁白节拍须按原文和标点完整连接，不能删改或新增台词")
    start, end = beat_window(shot)
    previous = start
    for beat in shot.speech_beats:
        if beat.start < previous - 0.001 or beat.end > end + 0.001 or beat.end <= beat.start:
            raise ValueError(f"旁白节拍须有序、不重叠，且位于现有配音 {start:g}–{end:g} 秒内；"
                             "不能扩大有声时间窗，请调整 visual 切镜和动作时刻匹配现有配音")
        previous = beat.end
    if abs(shot.speech_beats[0].start - start) > 0.001 or abs(previous - end) > 0.001:
        raise ValueError("旁白节拍须覆盖当前配音时间窗的起止")


def ensure_speech_beats(shot):
    """初始化或因配音实测窗口变化重新分配；有效的模型计划原样保留。

    Initialize or reallocate after measured narration windows change; retain valid model plans
    unchanged.
    """
    if shot.speech_plan and any(line.source == "native" for line in shot.speech_plan):
        return
    if not shot.narration.strip():
        # Silent storyboard responses sometimes put authored captions in the
        # speech-beat field. Move them losslessly, never drop or voice the text.
        if shot.speech_plan in (None, []) and not (shot.voice or shot.remote or shot.clip):
            if shot.speech_beats:
                captions = canonical_subtitle_cues(
                    shot, cues=[Cue(text=b.text, start=b.start, end=b.end) for b in shot.speech_beats])
                if shot.subtitle_cues and canonical_subtitle_cues(shot) != captions:
                    raise SpeechTimelineError(f"镜头 {shot.order} 存在两份不同的静默字幕时间轴，需确认字幕原稿")
                shot.subtitle_cues = captions
            shot.speech_beats = []
        return
    if shot.speech_beats:
        try:
            validate_speech_beats(shot)
            return
        except ValueError:
            pass
    parts = re.findall(r"[^。！？.!?；;：:]+[。！？.!?；;：:]*|[。！？.!?；;：:]+", shot.narration)
    if "".join(parts) != shot.narration:
        parts = [shot.narration]
    weights = [max(estimate_narration(part, shot.duration)["estimated_seconds"], 0.1) for part in parts]
    start, end = beat_window(shot)
    cursor, cumulative, total = start, 0, sum(weights)
    beats = []
    for index, (part, weight) in enumerate(zip(parts, weights, strict=True)):
        cumulative += weight
        stop = end if index == len(parts) - 1 else round(start + (end - start) * cumulative / total, 6)
        beats.append(SpeechBeat(text=part, start=cursor, end=stop))
        cursor = stop
    shot.speech_beats = beats


def shot_remake_direction(project, shot):
    remake = getattr(project, "video_remake", {})
    if shot.id not in remake.get("shot_ids", ()):
        return ""
    selection = remake.get("selection", {})
    direction = selection.get("visual_direction", "")
    note = selection.get("shot_notes", {}).get(shot.id)
    return f"{direction}\n本镜补充（本镜细节以此为准）：{note}" if note else direction


def canonical_video_prompt(project, shot):
    """已修复分镜的确定性执行稿，杜绝独立提示词改写动作和起止状态。

    Deterministic execution draft of repaired storyboards; independent prompts must not rewrite
    actions or start/end states.
    """
    from app.server.service.storyboard_capability_service import camera_image_text, image_instruction_text
    from app.server.service.continuous_motion import MOTION_DIRECTION, motion_target, motion_target_instruction

    sections = [image_instruction_text(shot.visual, project.assets),
                "运镜：" + camera_image_text(shot, project.assets)]
    if shot.start_state:
        sections.append("起始状态：" + image_instruction_text(shot.start_state, project.assets))
    if shot.end_state:
        sections.append("结束状态：" + image_instruction_text(shot.end_state, project.assets))
    # Story explanations and quoted dialogue stay in the storyboard and audio
    # plan. Compile only the actual image, movement and state into video input.
    sections.append("衔接：" + shot.continuity)
    if shot.sound:
        sections.append("环境声：" + shot.sound)
    if shot.speech_beats:
        sections.append("画面同步节拍（后期旁白，不生成人声；句间时间为估算）："
                        + "；".join(f"第{i}段 {b.start:g}–{b.end:g}秒"
                                   for i, b in enumerate(shot.speech_beats, 1)))
    direction = shot_remake_direction(project, shot)
    remake = getattr(project, "video_remake", {})
    continuous = shot.id in remake.get("continuous_shots", ())
    staged = (shot.camera.startswith("分段蒙太奇：") or
              (shot.id in remake.get("shot_ids", ()) and remake.get("auto_plan", {}).get("method") == "video"))
    if continuous:
        sections.insert(0, "本镜必须呈现连续的动态变化，以下原则优先于旧分镜中的快切或定格。不生成字幕文字。" + MOTION_DIRECTION)
        if target := motion_target(project, shot):
            sections.insert(1, motion_target_instruction(target))
    else:
        sections.append(("按本次镜头修改要求执行镜内时序与机位；仅在明确要求时使用时间跳切，不分屏，不生成字幕文字。"
                         if direction or staged else "连续拍摄，同一时空与机位，不镜内切景或分屏，不生成字幕文字。")
                        + "按已确认动作阶段表演，固定机位仍保持自然呼吸、视线与重心变化；"
                        "按分镜的起幅、触发和收幅看清关键证据，区分摄影机与画内运动，"
                        "不要另加运镜、裁掉主体关键部分或用风格改变指定景别。"
                        "结束状态按分镜明确指定的时点到达；如规定镜尾停留，维持自然微动作，不用静帧冻结。"
                        "未规定时结束状态在镜尾到达，不淡入淡出或切黑。")
    sections.append(project.brief.style)
    if direction:
        sections.append("本次镜头修改要求（优先于旧版动作细节、节奏和运镜；保留参考身份、时长、声音及前后镜衔接）：\n"
                        + image_instruction_text(direction, project.assets))
    return "\n".join(sections)
