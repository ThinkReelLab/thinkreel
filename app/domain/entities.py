# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import Literal

from pydantic import Field, model_validator
from app.domain.speech import NarrationVoiceOptions, ShotVoiceConfig
from app.domain.values import Schema, uid
from app.domain.commands import Cue


class DeliveryOptions(Schema):
    subtitles: Literal["zh", "en", "bilingual", "none"] = "bilingual"
    # Environment audio is independent of dialogue and post-production narration.
    # Keep it in the existing JSON settings so old databases need no new columns.
    ambient_audio: bool = True


class Brief(Schema):
    title: str = Field(min_length=1, max_length=120)
    source: str = Field(min_length=1, max_length=500_000)
    requirements: str = Field(default="", max_length=10000)
    content_language: Literal["zh", "en"] = "zh"
    style: str = Field(default="写实电影，统一服装、光线和色调", max_length=1000)
    episodes: int = Field(default=1, ge=1, le=100)
    episode_seconds: int = Field(default=60, ge=10, le=1800)
    shot_seconds: int = Field(default=10, ge=1, le=3600)
    ratio: Literal["9:16", "16:9", "1:1"] = "9:16"
    resolution: str = Field(default="768P", min_length=1, max_length=40)
    image_size: str | None = Field(default=None, min_length=1, max_length=40)
    variants_per_asset: int = Field(default=2, ge=1, le=8)
    # Legacy persistence/API compatibility only; does not restrict production.
    budget_cny: float = Field(default=100, gt=0, allow_inf_nan=False, deprecated=True)
    model_overrides: dict[str, str] = Field(default_factory=dict)
    voiceover: bool = True
    voice_id: str | None = Field(default=None, min_length=1, max_length=100)
    narration_voice: NarrationVoiceOptions = Field(default_factory=NarrationVoiceOptions)
    preserve_original_audio: bool = True
    native_audio: bool = False
    delivery: DeliveryOptions = Field(default_factory=DeliveryOptions)

    @model_validator(mode="after")
    def check(self):
        if self.episode_seconds % self.shot_seconds:
            raise ValueError("每集时长必须是镜头时长的整数倍")
        if self.native_audio and self.voiceover:
            raise ValueError("原生视频语音与后期配音请选择一种，避免重复人声")
        if set(self.model_overrides) - {"text", "image", "video", "speech"}:
            raise ValueError("模型覆盖仅支持 text/image/video/speech")
        return self


class EpisodeScript(Schema):
    number: int = Field(ge=1)
    title: str = Field(min_length=1)
    synopsis: str = Field(min_length=1)
    script: str = Field(min_length=1)
    hook: str = Field(min_length=1)
    cliffhanger: str = ""


class ScriptCandidate(Schema):
    id: str = Field(default_factory=uid)
    title: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    episodes: list[EpisodeScript] = Field(min_length=1)


class ScriptResult(Schema):
    candidates: list[ScriptCandidate] = Field(min_length=1, max_length=3)


class ScriptOptions(Schema):
    candidates: list[ScriptCandidate] = Field(min_length=3, max_length=3)

    @classmethod
    def model_json_schema(cls, *args, **kwargs):
        # Express this response's scope without narrowing the shared candidate type.
        schema = super().model_json_schema(*args, **kwargs)
        schema["$defs"]["ScriptCandidate"]["properties"]["episodes"]["maxItems"] = 1
        schema["$defs"]["EpisodeScript"]["properties"]["number"]["const"] = 1
        return schema

    @classmethod
    def recover_scope(cls, value):
        """Project only an unambiguous first episode; never invent or renumber content."""
        complete = ScriptResult.model_validate(value)
        selected = []
        for candidate in complete.candidates:
            first = [episode for episode in candidate.episodes if episode.number == 1]
            if len(first) != 1 or len({episode.number for episode in candidate.episodes}) != len(candidate.episodes):
                raise ValueError("初稿必须包含唯一的第 1 集，不能猜测或重编号")
            selected.append({**candidate.model_dump(), "episodes": [first[0].model_dump()]})
        return cls.model_validate({"candidates": selected})

    @model_validator(mode="after")
    def check(self):
        if (len({c.id for c in self.candidates}) != 3
                or any(len(c.episodes) != 1 or c.episodes[0].number != 1 for c in self.candidates)):
            raise ValueError("须返回三个不同编号的首集初稿")
        if len({c.episodes[0].script.strip() for c in self.candidates}) != 3:
            raise ValueError("三个初稿须提供不同的代表场景")
        return self


class ScriptOptionRevisionResult(ScriptResult):
    """Only the targeted direction drafts, each with its first episode."""

    candidates: list[ScriptCandidate] = Field(min_length=1, max_length=4)

    @classmethod
    def model_json_schema(cls, *args, **kwargs):
        schema = super().model_json_schema(*args, **kwargs)
        schema["$defs"]["ScriptCandidate"]["properties"]["episodes"]["maxItems"] = 1
        schema["$defs"]["EpisodeScript"]["properties"]["number"]["const"] = 1
        return schema


class AssetForm(Schema):
    identity: str = Field(min_length=1, max_length=100)
    stage: Literal["start", "transition", "target", "interrupted"]
    silhouette: str = Field(min_length=1, max_length=220)


class AssetSpec(Schema):
    id: str = Field(default_factory=uid)
    kind: Literal["character", "scene", "metaphor", "theme"]
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    visual_prompt: str = Field(min_length=1, max_length=900)
    invariants: str = Field(min_length=1)
    form: AssetForm | None = None
    cast: list[str] = Field(default_factory=list, max_length=12)
    # Empty means shared or unknown (including projects created before episode scoping).
    episode_numbers: list[int] = Field(default_factory=list, max_length=100)


class Discovery(Schema):
    assets: list[AssetSpec] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_forms(self):
        subjects = {asset.id for asset in self.assets if asset.kind == "character"}
        groups = {}
        for asset in self.assets:
            if asset.cast and (asset.kind == "character" or len(set(asset.cast)) != len(asset.cast)
                               or len(asset.cast) < 2 or not set(asset.cast) <= subjects):
                raise ValueError("群像素材须按画面顺序引用至少两个不同的现有角色素材 ID")
            if not asset.form:
                continue
            form = asset.form
            stages = groups.setdefault(form.identity, {})
            if form.stage in stages or form.silhouette.strip() in stages.values():
                raise ValueError("同一主体各演变阶段须分别提供不同的可见轮廓")
            stages[form.stage] = form.silhouette.strip()
        for stages in groups.values():
            if "start" not in stages or len({"target", "interrupted"} & stages.keys()) != 1:
                raise ValueError("关键形态演变须分别提供起始参考和终态参考（或剧情指定的中止形态）")
        return self


class Asset(AssetSpec):
    # The discovery model has a tighter budget than manual edits.
    visual_prompt: str = Field(min_length=1, max_length=8000)
    invariants: str = Field(default="", max_length=4000)
    reference: dict = Field(default_factory=dict)
    approved: bool = False
    feedback: str = ""
    variants: list[dict] = Field(default_factory=list)
    preparation: dict = Field(default_factory=dict)


class SpeechLine(Schema):
    text: str = Field(min_length=1, max_length=1000)
    # 角色素材 id；旁白固定使用 narrator。
    # Character asset ID; narration always uses narrator.
    speaker: str = Field(min_length=1)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    source: Literal["native", "voiceover"]
    delivery: Literal["on_screen", "off_screen", "narration"]

    @model_validator(mode="after")
    def check_window(self):
        if self.end <= self.start or not self.text.strip():
            raise ValueError("台词须非空且结束时间晚于开始时间")
        return self


class SpeechBeat(Schema):
    """画面同步的计划节拍；不替换已确认台词或冒充逐词实测。

    Planned beats synchronized with visuals; neither replace confirmed dialogue nor claim measured
    word-level timing.
    """
    text: str = Field(min_length=1, max_length=1000)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    alignment: Literal["estimated"] = "estimated"

    @model_validator(mode="after")
    def check_window(self):
        if self.end <= self.start:
            raise ValueError("旁白节拍结束时间须晚于开始时间")
        return self


class Shot(Schema):
    id: str = Field(default_factory=uid)
    order: int = Field(ge=1)
    duration: int = Field(ge=1, le=3600)
    beat: str = Field(min_length=1)
    visual: str = Field(min_length=1)
    camera: str = Field(min_length=1)
    start_state: str = ""
    end_state: str = ""
    continuity: Literal["cut", "continue"] = "cut"
    narration: str = ""
    # None 为历史分镜，[] 明确表示无台词。生成与合成共享同一份已确认计划。
    # None indicates legacy storyboards; [] explicitly indicates no dialogue. Generation and
    # composition share the same confirmed plan.
    speech_plan: list[SpeechLine] | None = None
    speech_beats: list[SpeechBeat] = Field(default_factory=list, max_length=200)
    # Authored on-screen text has its own timeline and never becomes spoken dialogue.
    subtitle_cues: list[Cue] = Field(default_factory=list, max_length=200)
    dialogue_check: dict = Field(default_factory=dict)
    # 合成时的逐镜来源；inherit 保留项目默认，不改变视频生成请求。
    # Per-shot audio source during composition; inherit retains project defaults without changing
    # video generation requests.
    audio_source: Literal["inherit", "native", "voiceover", "native_then_voiceover", "silence"] = "inherit"
    narration_start: float = Field(default=0, ge=0, allow_inf_nan=False)
    narration_timing: dict = Field(default_factory=dict)
    sound: str = ""
    asset_ids: list[str] = Field(min_length=1)
    asset_variants: dict[str, int] = Field(default_factory=dict)
    # Explicit replacement applies only to this shot; shared assets and completed footage remain intact.
    reference_overrides: dict[str, dict] = Field(default_factory=dict)
    reference_optimization: dict = Field(default_factory=dict)
    video_prompt: str = ""
    request: dict = Field(default_factory=dict)
    remote: dict = Field(default_factory=dict)
    clip: dict = Field(default_factory=dict)
    voice: dict = Field(default_factory=dict)
    voice_config: ShotVoiceConfig | None = None
    voice_history: list[dict] = Field(default_factory=list)
    preflight: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_audio_timing(self):
        if self.narration_start >= self.duration:
            raise ValueError("旁白开始时间必须位于当前镜头内")
        return self


class ShotPlan(Schema):
    shots: list[Shot] = Field(min_length=1, max_length=360)


class Episode(Schema):
    script: EpisodeScript
    shots: list[Shot] = Field(default_factory=list)
    storyboard_draft: dict = Field(default_factory=dict)
    storyboard_revisions: list[dict] = Field(default_factory=list)
    storyboard_approved: bool = False
    preflight: dict = Field(default_factory=dict)
    output: dict = Field(default_factory=dict)
    postproduction: dict = Field(default_factory=dict)
    output_history: list[dict] = Field(default_factory=list)


class Project(Schema):
    id: str = Field(default_factory=uid)
    brief: Brief
    mode: Literal["mock", "real"] = "mock"
    revision: int = 0
    candidates: list[ScriptCandidate] = Field(default_factory=list)
    script_options: list[ScriptCandidate] = Field(default_factory=list)
    script_choice: str | None = None
    script_alternates: dict = Field(default_factory=dict)
    script_draft: dict = Field(default_factory=dict)
    script_quality: dict = Field(default_factory=dict)
    script_revisions: list[dict] = Field(default_factory=list)
    selected_script: str | None = None
    assets: list[Asset] = Field(default_factory=list)
    episodes: list[Episode] = Field(default_factory=list)
    # 已核算费用 + 未确认请求的保守预留；结算以追加账本调整，不改写原记录。
    # Settled costs plus conservative pending reservations; reconcile through append-only adjustments.
    reserved_cny: float = 0
    ledger: list[dict] = Field(default_factory=list)
    text_cache: dict = Field(default_factory=dict)
    video_remake: dict = Field(default_factory=dict)
    video_reference_rejections: list[dict] = Field(default_factory=list)
