# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""制作接口 DTO；接口约束复用 domain，职责与路由实现分离。

Production API DTO; reuse domain constraints and separate responsibilities from route
implementation.
"""
from typing import Literal

from pydantic import Field

from app import domain
from app.server.request.base import ApiRequest
from app.domain.editing import EpisodeEdit as Editing, AudioTrack as Track, EditGeneration as Generation


class Brief(domain.Brief, ApiRequest):
    pass


class BudgetUpdate(domain.BudgetUpdate, ApiRequest):
    pass


class Decision(domain.Decision, ApiRequest):
    pass


class ImportReference(domain.ImportReference, ApiRequest):
    pass


class VideoReference(ImportReference):
    reference_key: str | None = Field(default=None, min_length=1, max_length=250)


class ReferenceOptimization(domain.ReferenceOptimization, ApiRequest):
    pass


class NarrationUpdate(domain.NarrationUpdate, ApiRequest):
    pass


class EpisodeNarrationUpdate(domain.EpisodeNarrationUpdate, ApiRequest):
    pass


class NarrationVoiceUpdate(domain.NarrationVoiceUpdate, ApiRequest):
    pass


class Recovery(domain.Recovery, ApiRequest):
    pass


class CheckVideo(domain.CheckVideo, ApiRequest):
    pass


class Retry(domain.Retry, ApiRequest):
    pass


class MontagePlanRequest(ApiRequest):
    direction: str = Field(default="", max_length=4000)


class SelectScript(domain.SelectScript, ApiRequest):
    pass


class ScriptRevision(domain.ScriptRevision, ApiRequest):
    pass


class Submit(domain.Submit, ApiRequest):
    pass


class EpisodeScript(domain.EpisodeScript, ApiRequest):
    pass


class ScriptCandidate(domain.ScriptCandidate, ApiRequest):
    episodes: list[EpisodeScript] = Field(min_length=1, description="完整分集剧本，编号须连续")


class SpeechLine(domain.SpeechLine, ApiRequest):
    source: Literal["native", "voiceover"] = Field(
        description="台词声音来源 native/voiceover")
    delivery: Literal["on_screen", "off_screen", "narration"] = Field(
        description="台词形式 on_screen/off_screen/narration")


class Cue(domain.Cue, ApiRequest):
    pass


class Shot(domain.Shot, ApiRequest):
    speech_plan: list[SpeechLine] | None = None
    subtitle_cues: list[Cue] = Field(default_factory=list, max_length=200,
                                    description="独立画面字幕，每项 Start/End 为镜内秒数，Text 不参与配音")


class ShotPlan(domain.ShotPlan, ApiRequest):
    shots: list[Shot] = Field(min_length=1, max_length=360, description="按 Order 排序的完整分镜列表")


class DialogueReview(domain.DialogueReview, ApiRequest):
    cues: list[Cue] | None = Field(default=None, max_length=1000)


class PostProcess(domain.PostProcess, ApiRequest):
    cues: list[Cue] = Field(default_factory=list, max_length=10000, description="字幕开始、结束秒数及正文")


class AudioTrack(Track, ApiRequest):
    pass


class EpisodeEdit(Editing, ApiRequest):
    tracks: list[AudioTrack] = Field(default_factory=list, max_length=16)
    cues: list[Cue] = Field(default_factory=list, max_length=2000)


class EditGeneration(Generation, ApiRequest):
    pass


class ProductionNote(ApiRequest):
    kind: str = Field(pattern=r"^(strategy|prompt_review|quality|publishing|analytics)$",
                      description="strategy/prompt_review/quality/publishing/analytics")
    content: str = Field(min_length=1, max_length=100000, description="策划、提示词评审、质检、发布或复盘正文")
