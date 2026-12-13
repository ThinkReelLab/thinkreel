# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Choose an executable visual treatment for an existing shot."""
import json
import re
from typing import Literal

from pydantic import Field

from app.domain import Schema
from app.prompt.production import TAKE_DIRECTION
from app.server.service.continuous_motion import MOTION_DIRECTION, wants_continuous_motion
from app.server.service.montage_service import MontageStage, explicit_montage_count, validate_montage
from app.server.service.speech_beat_service import shot_remake_direction


class ShotDirectionPlan(Schema):
    method: Literal["video", "montage"]
    reason: str = Field(min_length=1, max_length=300)
    beat: str = Field(min_length=1, max_length=600)
    visual: str = Field(min_length=1, max_length=2400)
    camera: str = Field(min_length=1, max_length=1200)
    stages: list[MontageStage] = Field(default_factory=list, max_length=12)
    montage_motion: Literal["locked", "push", "pull", "drift", "alternate"] = "locked"


def planned_montage(plan, allowed):
    if plan.method != "montage" or len(plan.stages) not in allowed:
        return []
    try:
        return validate_montage([f"{s.form} | {s.background}" for s in plan.stages])
    except ValueError:
        return []


async def direct_shot(service, project, episode, shot, allowed, video_constraints):
    remake = project.video_remake
    direction = shot_remake_direction(project, shot)
    shot_fields = {"beat", "visual", "camera", "start_state", "end_state", "continuity", "duration",
                   "sound", "narration", "speech_plan"}
    adjacent_fields = {"beat", "start_state", "end_state", "continuity"}
    context = {
        "shot": shot.model_dump(include=shot_fields),
        "adjacent_shots": [s.model_dump(include=adjacent_fields | {"order"}) for s in episode.shots
                          if abs(s.order - shot.order) == 1],
        "story": episode.script.synopsis[:1600],
        "style": project.brief.style,
        "references": [service.asset(project, aid).model_dump(
            include={"name", "kind", "description", "form", "invariants", "visual_prompt"}) for aid in shot.asset_ids],
        "previous_direction": remake.get("previous_direction", ""),
        "last_approach": remake.get("previous_treatment", {}),
        "wanted_change": direction,
        "matching_video_capabilities": video_constraints,
        "allowed_montage_stage_counts": allowed,
        "required_montage_stage_count": explicit_montage_count(direction),
    }
    prompt = (
        "你负责重拍一个已经完成的镜头。把观众应看清的动作和故事证据转成可执行的拍摄设计。"
        "优先实现本次自然语言要求；没有补充时，基于现有分镜主动改善最影响理解的动作、节奏或构图。"
        "保留已确认参考身份、镜长、配音或对白、场景和前后镜接点；不扩大修改范围，不编造对原片画面的观察。"
        "选择一条能实现目标的路线。video 用动态视频表现连续动作、表演、空间揭示、视线跟随或新设计的首尾。"
        "根据故事需要选择明确的景别、机位和一条主运镜（例如固定观察、推近揭示、后拉展现尺度、侧向跟拍、"
        "小幅环绕建立空间），说明起始主体位置、触发时刻、运动方向、停点及镜尾留给观众看什么；不堆术语。"
        "montage 只用于需要明确跳过时间、多个外形或状态逐次跳变，且原片首尾都适合原样保留的镜头。"
        "当用户想看到连贯形变、身体表演、修改镜尾动作、换开场或新终态时使用 video。"
        "allowed_montage_stage_counts 为空时只能使用 video；否则按分镜和时间选择其中的段数。"
        "required_montage_stage_count 非空时，必须选择 montage 并逐一给出指定数量的中间形态，首尾不计入。"
        "montage 的每段只写一个可单独生成的瞬间，form 写不同的主体外形和姿态，background 写对应环境变化，"
        "字段不使用竖线、不写分屏。为这些静帧选一种有叙事理由、能实际合成的运镜："
        "locked 构图稳定以便比较，push 渐近强调细节，pull 渐远揭示环境，drift 横移，alternate 交替推拉加重跃迁。"
        "无论选择哪条路线，beat/visual/camera 都输出完整可独立执行的动态视频方案，"
        "以便蒙太奇条件不满足时继续生成；不要求修改对白文本。reason 用一句普通话解释所选拍法如何服务观众理解。\n"
        + json.dumps(context, ensure_ascii=False) + TAKE_DIRECTION
    )
    # Offline mode exercises both routes without claiming a creative model result.
    if shot.id in remake.get("continuous_shots", ()) or wants_continuous_motion(direction):
        prompt += ("\n采用动态视频设计。逐段写出本镜真正可见的动作，visual 尽量在 300 字内，camera 在 100 字内，"
                   "给模型提示词上限留出参考身份、声音与用户要求的空间：" + MOTION_DIRECTION)
    prefers_stages = re.search(r"硬切|时间跃迁|蒙太奇|hard cut|montage", direction or shot.camera, re.I)
    count = min(allowed, key=lambda n: abs(n - 5)) if allowed and prefers_stages else 0
    mock = {
        "method": "montage" if count else "video", "reason": "离线预演：验证拍法选择和生成链路。",
        "beat": shot.beat[:600], "visual": shot.visual[:2400], "camera": shot.camera[:1200],
        "stages": [{"form": f"离线预演主体阶段 {i}", "background": f"离线预演场景阶段 {i}"}
                   for i in range(1, count + 1)],
    }
    return await service.text(project, prompt, ShotDirectionPlan, mock)
