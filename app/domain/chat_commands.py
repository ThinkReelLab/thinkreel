# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""会话应用命令；传输层负责别名与 HTTP 参数转换。

Session application commands; the transport layer converts aliases and HTTP parameters.
"""
from typing import Literal
from pydantic import Field, model_validator
from app.domain import uid, Schema


class ChatRequest(Schema):
    message: str = Field(min_length=1, max_length=100000)
    language: Literal["zh", "en"] = "zh"
    content_language: Literal["zh", "en"] | None = None
    request_id: str = Field(default_factory=uid, pattern=r"^[a-zA-Z0-9_-]{1,100}$",
                            description="会话内幂等请求 ID；重复请求内容必须一致")
    model: str = "auto"
    project_target: Literal["auto", "current", "new"] = "auto"
    model_overrides: dict[str, str] = Field(default_factory=dict)
    skill: str | None = None
    attachments: list[str] = Field(default_factory=list, max_length=20)
    resolution: str | None = Field(default=None, min_length=1, max_length=40)
    shot_seconds: int | None = Field(default=None, ge=1, le=3600)
    ratio: Literal["9:16", "16:9", "1:1"] | None = None
    image_size: str | None = Field(default=None, max_length=40)
    voice_id: str | None = Field(default=None, max_length=100)
    native_audio: bool | None = None
    voiceover: bool | None = None
    delivery: dict | None = None

    @model_validator(mode="after")
    def validate_delivery(self):
        if self.delivery is not None:
            from app.domain.entities import DeliveryOptions
            self.delivery = DeliveryOptions.model_validate(self.delivery).model_dump()
        return self
    from_index: int = Field(default=0, ge=0, description="续接的下一条事件索引；不参与消息幂等校验")
    message_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,64}$",
                                  description="回答消息 ID；省略时由服务器生成，整个回合保持不变")


class StreamResume(Schema):
    request_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    message_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,64}$",
                                  description="回答消息 ID；优先用于定位会话中的事件流")
    from_index: int = Field(default=0, ge=0, description="下一条事件索引，0 表示完整重放")

    @model_validator(mode="after")
    def require_identity(self):
        if not self.request_id and not self.message_id:
            raise ValueError("必须提供 MessageId 或 RequestId")
        return self


class SessionCreate(Schema):
    name: str = Field(default="新对话", min_length=1, max_length=120,
                      description="会话名称，最多 120 字符")
    model: str = "auto"


class ChatAction(Schema):
    action: str
    target_id: str = ""
    approved: bool = True
    feedback: str = Field(default="", max_length=4000)
    visual_prompt: str | None = Field(default=None, min_length=1, max_length=8000)
    invariants: str | None = Field(default=None, max_length=4000)
    allow_paid_retry: bool = False
    reference_url: str | None = Field(default=None, max_length=4000)
    episode_numbers: list[int] = Field(default_factory=list)
    request_id: str = Field(default_factory=uid, pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    asset_ids: list[str] = Field(default_factory=list, max_length=100,
                                 description="批量确认的参考素材 ID；仅用于 assets_confirm")
    variant_index: int | None = Field(default=None, ge=0)
    candidate_job_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    video_model_id: str | None = Field(default=None, min_length=1, max_length=200)
    video_resolution: str | None = Field(default=None, min_length=1, max_length=40)
    video_ambient_audio: bool | None = None

    @model_validator(mode="after")
    def validate_batch_confirmation(self):
        if self.action == "assets_confirm":
            if not self.asset_ids or any(not asset_id.strip() for asset_id in self.asset_ids):
                raise ValueError("请至少选择一项参考素材")
            if len(set(self.asset_ids)) != len(self.asset_ids):
                raise ValueError("素材 ID 不能重复")
            if not self.approved or self.feedback or self.target_id:
                raise ValueError("批量确认仅支持确认指定参考素材")
        elif self.asset_ids:
            raise ValueError("素材 ID 列表仅适用于批量确认")
        if self.action in {"variant_rebuild", "variant_apply", "variant_resume"}:
            if (not self.target_id or self.variant_index is None or self.episode_numbers
                    or (self.action != "variant_rebuild") != bool(self.candidate_job_id)):
                raise ValueError("请选择具体素材和变体；继续或替换时须指定候选图")
        elif self.variant_index is not None or self.candidate_job_id is not None:
            raise ValueError("变体参数仅用于重做或替换变体")
        if self.action == "video_remake":
            if (not self.allow_paid_retry or not self.video_model_id or not self.video_resolution
                    or not self.episode_numbers or len(self.episode_numbers) > 100
                    or any(n < 1 for n in self.episode_numbers)
                    or len(set(self.episode_numbers)) != len(self.episode_numbers)
                    or self.target_id and len(self.episode_numbers) != 1):
                raise ValueError("重做需要确认费用、明确视频模型和分辨率，并指定有效分集")
        elif (self.video_model_id is not None or self.video_resolution is not None
              or self.video_ambient_audio is not None):
            raise ValueError("重做模型参数仅适用于 video_remake")
        return self
