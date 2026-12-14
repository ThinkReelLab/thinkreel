# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""制作操作命令，独立于传输协议。

Production operation commands independent of transport protocols.
"""
from typing import Literal
from pydantic import Field, model_validator
from app.domain.values import Schema, Stage
from app.domain.speech import NarrationVoiceOptions


class Submit(Schema):
    stage: Stage
    episode_numbers: list[int] = Field(default_factory=list, max_length=100)
    asset_ids: list[str] | None = Field(default=None, min_length=1, max_length=100)
    variant_index: int | None = Field(default=None, ge=0)
    variant_brief: str | None = Field(default=None, min_length=1, max_length=4000)
    variant_feedback: str | None = Field(default=None, min_length=1, max_length=4000)
    storyboard_operation: Literal["repair"] | None = None
    confirm_after_repair: bool = False
    reexport: Literal[True] | None = None
    repair_rejected_references: Literal[True] | None = None
    stop_after_storyboard: Literal[True] | None = None

    @model_validator(mode="after")
    def storyboard_only(self):
        if self.variant_index is not None:
            if self.stage != Stage.VARIANTS or len(self.asset_ids or []) != 1:
                raise ValueError("重做变体须指定一项素材与一个变体")
        elif self.asset_ids is not None and self.stage != Stage.REFERENCES:
            raise ValueError("限定素材仅适用于参考素材生成")
        if self.variant_brief is not None and (self.variant_index is None or not self.variant_brief.strip()):
            raise ValueError("独立画面要求仅用于重做指定变体")
        if self.variant_feedback is not None and (self.variant_index is None or self.variant_brief
                                                  or not self.variant_feedback.strip()):
            raise ValueError("主图变体修改要求仅用于指定变体，不能与独立画面混用")
        if self.asset_ids and len(set(self.asset_ids)) != len(self.asset_ids):
            raise ValueError("素材 ID 不能重复")
        if self.reexport and self.stage != Stage.EDIT:
            raise ValueError("重新合成仅适用于剪辑导出阶段")
        if self.repair_rejected_references and self.stage not in {Stage.AUTO, Stage.OPTIMIZE, Stage.VIDEO}:
            raise ValueError("自动修复被拒绝的参考图仅适用于视频制作和质检优化")
        if self.stop_after_storyboard and (self.stage != Stage.AUTO or self.repair_rejected_references):
            raise ValueError("仅生成分镜不能同时启动视频制作")
        if self.storyboard_operation and self.stage != Stage.STORYBOARD:
            raise ValueError("分镜调整仅适用于分镜阶段")
        if self.confirm_after_repair and self.storyboard_operation != "repair":
            raise ValueError("自动确认仅适用于分镜修复")
        return self


class Decision(Schema):
    approved: bool
    feedback: str = Field(default="", max_length=4000)
    visual_prompt: str | None = Field(default=None, min_length=1, max_length=8000)
    invariants: str | None = Field(default=None, max_length=4000)
    allow_paid_retry: bool = False
    expected_reference: str | None = Field(default=None, max_length=4000)


class ReferenceOptimization(Schema):
    allow_paid_retry: bool = False
    resume_video: bool = True
    restore_style: bool = False
    reference_key: str | None = Field(default=None, min_length=1, max_length=250)


class SelectScript(Schema):
    candidate_id: str


class ScriptRevision(Schema):
    candidate_id: str
    feedback: str = Field(min_length=1, max_length=4000)
    episode_numbers: list[int] = Field(default_factory=list, max_length=100)
    all_options: bool = False

    @model_validator(mode="after")
    def nonblank(self):
        self.feedback = self.feedback.strip()
        if not self.feedback:
            raise ValueError("请填写剧本修改要求")
        if self.all_options and self.candidate_id:
            raise ValueError("不能同时指定单个方向和全部初稿")
        if not self.all_options and not self.candidate_id:
            raise ValueError("请选择要修改的剧本或方向")
        return self


class Recovery(Schema):
    episode_number: int | None = None
    shot_id: str | None = None
    task_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,150}$")


class CheckVideo(Schema):
    task_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,150}$")


class Cue(Schema):
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def check(self):
        if self.end <= self.start:
            raise ValueError("字幕结束时间必须晚于开始时间")
        return self


class PostProcess(Schema):
    operation: Literal["subtitles", "extract_audio", "normalize_audio", "mix_audio"]
    input_file: str
    audio_file: str | None = None
    cues: list[Cue] = Field(default_factory=list, max_length=10000)
    burn: bool = False
    volume: float = Field(default=0.2, ge=0, le=2, allow_inf_nan=False)


class DialogueReview(Schema):
    # None 重跑本地 ASR；[] 为试听确认无台词。
    # None reruns local ASR; [] confirms by listening that there is no dialogue.
    cues: list[Cue] | None = Field(default=None, max_length=1000)
    review_note: str = Field(default="", max_length=2000)


class Retry(Schema):
    allow_paid_retry: bool = False
    allow_unconfirmed_retry: bool = False
    text_input_keys: list[str] = Field(default_factory=list, max_length=100)


class ImportReference(Schema):
    url: str = Field(max_length=4000)
    allow_paid_retry: bool = False


class BudgetUpdate(Schema):
    budget_cny: float = Field(gt=0, le=100000, allow_inf_nan=False)


class NarrationUpdate(Schema):
    narration: str = Field(max_length=200)

class NarrationVoiceUpdate(NarrationVoiceOptions):
    preserve_original_audio: bool | None = None
    voice_id: str | None = Field(default=None, min_length=1, max_length=100)
    model_code: str | None = Field(default=None, min_length=1, max_length=100)
    regenerate: bool = False

    @model_validator(mode="after")
    def has_change(self):
        if not self.regenerate and not (self.model_fields_set - {"regenerate"}):
            raise ValueError("请提供声线、语速、音调、音量或重新配音要求")
        return self


class ShotNarrationUpdate(NarrationUpdate):
    shot_id: str = Field(min_length=1)


class EpisodeNarrationUpdate(Schema):
    shots: list[ShotNarrationUpdate] = Field(min_length=1, max_length=360)
    subtitles: Literal["zh", "en", "bilingual", "none"] | None = None

    @model_validator(mode="after")
    def unique_shots(self):
        if len({shot.shot_id for shot in self.shots}) != len(self.shots):
            raise ValueError("镜头 ID 不能重复")
        return self
