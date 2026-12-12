# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""模型规格：供应商连接、价格及可选择能力。

Model specifications: provider connections, prices and selectable capabilities.
"""
import math
from typing import Literal
from urllib.parse import urlparse
from pydantic import Field, model_validator
from app.domain.values import Schema


class VoiceSettings(Schema):
    speed: float = Field(default=1, ge=0.5, le=2)
    vol: float = Field(default=1, gt=0, le=10)
    pitch: int = Field(default=0, ge=-12, le=12)


class AudioSettings(Schema):
    sample_rate: int = Field(default=32000, gt=0)
    bitrate: int = Field(default=128000, gt=0)
    format: Literal["mp3", "wav", "flac"] = "mp3"
    channel: Literal[1, 2] = 1


class BillingSettings(Schema):
    """CNY rates, scoped to the configured supplier and model version."""
    host: str
    model_version: str
    input_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    output_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    cached_input_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    output_by_resolution: dict[str, float] = Field(default_factory=dict)
    speech_per_thousand: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    off_peak_multiplier: float = Field(default=1, gt=0, le=1)
    free_failed_video: bool = False

    @model_validator(mode="after")
    def check(self):
        if any(not math.isfinite(v) or v <= 0 for v in self.output_by_resolution.values()):
            raise ValueError("视频 token 单价必须为正数")
        if (self.input_per_million is None) != (self.output_per_million is None):
            raise ValueError("文本输入和输出单价必须同时配置")
        return self


class ModelSpec(Schema):
    kind: Literal["text", "image", "video", "speech"]
    provider: Literal["openai", "glm", "seedream", "seedance", "minimax", "minimax-image", "minimax-video", "wan", "qwen-tts", "cosyvoice"]
    model: str
    display_version: str | None = Field(default=None, min_length=1)
    base_url: str
    key_env: str
    unit_price: float = Field(ge=0, allow_inf_nan=False)
    billing: BillingSettings | None = None
    unit_prices_by_resolution: dict[str, float] = Field(default_factory=dict)
    silent_unit_prices_by_resolution: dict[str, float] = Field(default_factory=dict)
    max_tokens: int = Field(default=8192, ge=1024, le=393216)
    max_prompt_chars: int = Field(default=1000, ge=100)
    image_size: str | None = Field(default=None, min_length=1)
    sizes_by_ratio: dict[Literal["9:16", "16:9", "1:1"], str] = Field(default_factory=dict)
    size_profiles: dict[str, dict[Literal["9:16", "16:9", "1:1"], str]] = Field(default_factory=dict)
    aspect_ratios: list[Literal["9:16", "16:9", "1:1"]] = Field(
        default_factory=lambda: ["9:16", "16:9", "1:1"], min_length=1)
    max_reference_images: int | None = Field(default=None, ge=0, le=14)
    durations: list[int] = Field(default_factory=lambda: [5, 10], min_length=1)
    resolutions: list[str] = Field(default_factory=lambda: ["720p"], min_length=1)
    reference_mode: Literal["first_frame", "reference_images"] = "first_frame"
    native_audio: bool = False
    voice_id: str = "male-qn-qingse"
    voice_ids: list[str] = Field(default_factory=list)
    voice_names: dict[str, str] = Field(default_factory=dict)
    voice_setting: VoiceSettings = Field(default_factory=VoiceSettings)
    audio_setting: AudioSettings = Field(default_factory=AudioSettings)
    max_speech_chars: int = Field(default=9999, ge=1, le=100000)
    speech_language: str = "Auto"
    speech_instructions: str = Field(default="", max_length=1000)
    required_env: list[str] = Field(default_factory=list)
    model_env: str = ""
    temperature: float = Field(default=0.3, ge=0, le=2)
    thinking: Literal["enabled", "disabled"] | None = None
    script_thinking: Literal["enabled", "disabled"] | None = None
    script_max_tokens: int | None = Field(default=None, ge=1024, le=393216)
    storyboard_max_tokens: int | None = Field(default=None, ge=1024, le=393216)
    supports_vision: bool = False

    @model_validator(mode="after")
    def check(self):
        url = urlparse(self.base_url)
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.query:
            raise ValueError("模型 base_url 必须是无凭证的 HTTPS 地址")
        supported = {"text": {"openai"}, "image": {"glm", "seedream", "minimax-image"},
                     "video": {"seedance", "minimax-video", "wan"}, "speech": {"minimax", "qwen-tts", "cosyvoice"}}
        if self.provider not in supported[self.kind]:
            raise ValueError("模型能力与适配协议不匹配")
        # Match the resolved endpoint and API model, not the configured catalog ID.
        # https://api-docs.deepseek.com/guides/vision/
        if ("supports_vision" not in self.model_fields_set and self.kind == "text"
                and url.hostname == "api.deepseek.com"
                and self.model in {"deepseek-flash", "deepseek-v4-flash", "deepseek-v4-flash-vision-exp"}):
            self.supports_vision = True
        if self.supports_vision and self.kind != "text":
            raise ValueError("视觉审阅能力仅用于支持图片输入的文本模型")
        if self.billing:
            rates = self.billing
            if (rates.input_per_million is not None and self.kind != "text"
                    or rates.speech_per_thousand is not None and self.kind != "speech"
                    or rates.output_by_resolution and (self.kind != "video" or self.provider != "seedance")
                    or rates.free_failed_video and self.provider != "seedance"):
                raise ValueError("用量计费字段与模型能力不匹配")
            if (self.kind == "text" and rates.input_per_million is None
                    or self.kind == "speech" and rates.speech_per_thousand is None
                    or self.kind == "video" and not rates.output_by_resolution):
                raise ValueError("用量计费必须配置对应能力的单价")
            if any(resolution not in self.resolutions for resolution in rates.output_by_resolution):
                raise ValueError("视频 token 单价必须对应支持的分辨率")
        if self.provider == "qwen-tts":
            if self.model != "qwen3-tts-flash" or self.max_speech_chars > 600:
                raise ValueError("Qwen HTTP 适配器支持 qwen3-tts-flash，单段最多 600 字符")
            if self.speech_language not in {"Auto", "Chinese", "English", "German", "Italian", "Portuguese",
                                            "Spanish", "Japanese", "Korean", "French", "Russian"} \
                    or self.speech_instructions:
                raise ValueError("Qwen3-TTS Flash 的语种不支持或填写了未支持的指令参数")
            if self.audio_setting.format != "wav" or self.audio_setting.sample_rate != 24000 \
                    or self.audio_setting.channel != 1 or self.voice_setting != VoiceSettings():
                raise ValueError("Qwen3-TTS 固定 24kHz 单声道 WAV，不支持 speed/vol/pitch 覆盖")
        if self.provider == "cosyvoice":
            if self.model != "cosyvoice-v3-flash" or self.audio_setting.format == "flac" \
                    or self.audio_setting.sample_rate not in {8000, 12000, 16000, 22050, 24000, 44100, 48000} \
                    or self.audio_setting.channel != 1 or self.voice_setting.vol > 2:
                raise ValueError("CosyVoice HTTP 模型、采样率、格式或音量配置不支持")
            if sum(2 if "\u3400" <= c <= "\u9fff" else 1 for c in self.speech_instructions) > 100:
                raise ValueError("CosyVoice 指令超过 100 计费字符")
        if self.kind != "text" and (self.script_thinking is not None or self.script_max_tokens is not None):
            raise ValueError("剧本推理配置仅适用于文本模型")
        if self.kind != "text" and self.storyboard_max_tokens is not None:
            raise ValueError("分镜输出配置仅适用于文本模型")
        if self.provider == "glm" and not self.image_size and not self.sizes_by_ratio:
            raise ValueError("GLM 图片模型需配置 image_size 或 sizes_by_ratio")
        if self.provider == "seedream" and not self.image_size:
            raise ValueError("Seedream 图片模型需配置 image_size")
        if any(not size.strip() for size in self.sizes_by_ratio.values()):
            raise ValueError("图片画幅尺寸不能为空")
        if self.max_reference_images is None:
            # 旧配置升级的默认值；调用适配器只读取统一能力字段。
            # Defaults for upgrading legacy configuration; call adapters read only unified capability fields.
            self.max_reference_images = {"glm": 0, "seedream": 4, "minimax-image": 1,
                                         "seedance": 4, "minimax-video": 3, "wan": 1}.get(self.provider, 0)
        if self.provider == "wan":
            capabilities = {"wan2.6-i2v-flash": ("first_frame", 1, 15, 1500),
                            "wan2.6-r2v-flash": ("reference_images", 5, 10, 1500),
                            "wan2.7-r2v": ("reference_images", 5, 15, 5000),
                            "wan2.7-r2v-2026-06-12": ("reference_images", 5, 15, 5000)}
            if self.model not in capabilities:
                raise ValueError("万相适配器尚未支持此模型协议")
            mode, count, seconds, chars = capabilities[self.model]
            if (self.reference_mode != mode or not 1 <= self.max_reference_images <= count
                    or any(not 2 <= d <= seconds for d in self.durations)
                    or any(r not in {"720p", "1080p"} for r in self.resolutions)
                    or self.max_prompt_chars > chars):
                raise ValueError("万相参考模式、数量、时长、分辨率或提示词限制与官方协议不符")
            if self.model.startswith("wan2.7") and self.silent_unit_prices_by_resolution:
                raise ValueError("万相 2.7 未提供无声视频折扣")
        if self.provider == "minimax-image" and self.max_reference_images > 1:
            raise ValueError("MiniMax 图片协议最多接受一个人物参考")
        if self.provider == "seedream" and self.image_size == "2K" and not self.size_profiles:
            self.size_profiles = {"2K": {"9:16": "1536x2732", "16:9": "2732x1536", "1:1": "2048x2048"}}
        if any(not 1 <= duration <= 3600 for duration in self.durations):
            raise ValueError("镜头时长必须为 1–3600 秒")
        if any(not value.strip() for value in self.resolutions):
            raise ValueError("分辨率不能为空")
        if (self.unit_prices_by_resolution or self.silent_unit_prices_by_resolution) and self.kind != "video":
            raise ValueError("分辨率单价仅适用于视频模型")
        for resolution, price in list(self.unit_prices_by_resolution.items()) + list(self.silent_unit_prices_by_resolution.items()):
            if resolution not in self.resolutions or not math.isfinite(price) or price <= 0:
                raise ValueError("分辨率单价必须对应模型支持的分辨率且为正数")
        if self.voice_ids and self.voice_id not in self.voice_ids:
            raise ValueError("默认音色必须包含在 voice_ids 中")
        if any(key not in (self.voice_ids or [self.voice_id]) or not name.strip()
               for key, name in self.voice_names.items()):
            raise ValueError("音色名称必须对应可选音色且不能为空")
        for profile in self.size_profiles.values():
            if not profile or any(not value.strip() for value in profile.values()):
                raise ValueError("图片档位必须包含有效的画幅尺寸")
        return self

    def price_for_resolution(self, resolution, native_audio=True):
        if not native_audio and resolution in self.silent_unit_prices_by_resolution:
            return self.silent_unit_prices_by_resolution[resolution]
        return self.unit_prices_by_resolution.get(resolution, self.unit_price)

    @property
    def model_version(self):
        if self.model.startswith("ep-") and self.display_version:
            return self.display_version
        # 官方模型别名对应版本，2026-11-21 核对：
        # Official model aliases and corresponding versions, verified on 2026-11-21:
        # 官方价格参考 / Official pricing reference: https://api-docs.deepseek.com/quick_start/pricing
        # https://api-docs.deepseek.com/quick_start/pricing
        # 仅用于官方 API；其他供应商或自定义网关不能沿用此映射。
        # Use this mapping only with the official API, never other providers or custom gateways.
        if urlparse(self.base_url).hostname == "api.deepseek.com":
            versions = {
                "deepseek-flash": "deepseek-v4.1-flash-1017",
                "deepseek-v4-flash": "deepseek-v4.1-flash-1017",
                "deepseek-v4-flash-vision-exp": "deepseek-v4.1-flash-1017",
                "deepseek-v4-pro": "deepseek-v4-pro-0813",
            }
            return versions.get(self.model, self.model)
        return self.model

    def image_dimensions(self, ratio, profile=None):
        if ratio not in self.aspect_ratios:
            raise ValueError(f"图片模型不支持画幅 {ratio}")
        if profile:
            size = self.size_profiles.get(profile, {}).get(ratio)
        elif self.image_size in self.size_profiles:
            size = self.size_profiles[self.image_size].get(ratio)
        else:
            size = self.image_size or self.sizes_by_ratio.get(ratio)
        if not size:
            raise ValueError(f"图片模型没有配置档位 {profile or '默认'}、画幅 {ratio} 的尺寸")
        return size
