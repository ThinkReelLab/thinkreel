# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Grounded single-frame intent and deterministic image-prompt compilation."""
import re
from typing import Literal

from pydantic import Field

from app.domain.values import Schema


class Evidence(Schema):
    source: Literal["asset", "project", "script"]
    quote: str = Field(min_length=4, max_length=200)


class Anchor(Schema):
    source: Literal["asset", "project", "script"]
    quote: str = Field(min_length=2, max_length=120)


class Frame(Schema):
    asset_id: str
    subject: str = Field(min_length=1, max_length=400)
    setting: str = Field(min_length=1, max_length=400)
    state: str = Field(min_length=1, max_length=300)
    subject_anchor: Anchor
    setting_anchor: Anchor
    composition: str = Field(default="", max_length=400)
    lighting: str = Field(default="", max_length=300)
    style: str = Field(default="", max_length=200)
    must_keep: list[str] = Field(default_factory=list, max_length=8)
    evidence: list[Evidence] = Field(min_length=1, max_length=8)


MULTI_FRAME = re.compile(
    r"前一刻.{0,60}下一刻|从白天.{0,30}到夜晚|先.{1,60}(?:然后|再).{1,40}|"
    r"左右分屏|前后对照|多格拼贴|split[- ]screen|before[- ]and[- ]after|"
    r"first\b.{1,60}\bthen\b", re.I)
NEGATION = re.compile(r"(?:不|无|避免|禁止|不要|不得)[^，。；;]{0,12}$|\b(?:no|not|without|avoid)\s.{0,20}$", re.I)


def expression_issues(text):
    return ["画面包含多个时刻或拼贴：" + m[0] for m in MULTI_FRAME.finditer(text)
            if not NEGATION.search(text[max(0, m.start() - 24):m.start()])]


def normalize_frame_metadata(frame, sources, candidates):
    """Repair exact citation metadata only; leave all creative fields untouched."""
    normalized = frame.model_copy(deep=True)
    repairs = []

    def update(citation, field, quote):
        source = next((key for key in (citation.source, *sources)
                       if quote in sources.get(key, "")), None)
        if source is None:
            return False
        before = citation.model_dump()
        citation.source, citation.quote = source, quote
        if before != citation.model_dump():
            repairs.append({"field": field, "before": before, "after": citation.model_dump()})
        return True

    for name in ("subject", "setting"):
        anchor = getattr(normalized, name + "_anchor")
        text = getattr(normalized, name)
        if anchor.quote in text and update(anchor, name + "_anchor", anchor.quote):
            continue
        # Candidates are actual project entity names, never arbitrary matching attributes.
        for quote in candidates.get(name, []):
            if 2 <= len(quote) <= 120 and quote in text and update(anchor, name + "_anchor", quote):
                break
    for index, evidence in enumerate(normalized.evidence):
        update(evidence, f"evidence[{index}]", evidence.quote)
    return normalized, repairs


def frame_issues(frame, sources):
    issues = []
    for name in ("subject", "setting"):
        anchor = getattr(frame, name + "_anchor")
        if (anchor.quote not in sources.get(anchor.source, "")
                or anchor.quote not in getattr(frame, name)):
            issues.append(name + " 的主体/地点锚点必须同时出现在原文和当前字段中：" + anchor.quote)
    for evidence in frame.evidence:
        if evidence.quote not in sources.get(evidence.source, ""):
            issues.append("画面依据不在原文中：" + evidence.quote)
    for name in ("subject", "setting", "state", "composition", "lighting", "style"):
        issues.extend(expression_issues(getattr(frame, name)))
    for detail in frame.must_keep:
        issues.extend(expression_issues(detail))
    return list(dict.fromkeys(issues))


class FrameCapacity(ValueError):
    pass


def compile_frame(frame, limit, variation=""):
    """Never truncate required identity, state, setting or invariant clauses."""
    required = list(dict.fromkeys(
        s.strip().rstrip("。.") for s in [frame.subject, frame.setting, frame.state, *frame.must_keep] if s.strip()))
    # Control instructions contain no story subjects, props or genre examples.
    control = "单帧、单一时刻、连续空间；无拼贴、文字、水印。"
    if variation:
        required.append("取景：" + variation + "；保持主体、状态与空间关系")
    required.append(control)
    if len("。".join(required)) > limit:
        raise FrameCapacity("主体、场所、状态与固定特征超出图片模型限制，需要精简画面计划")
    selected, omitted = [], []
    for name in ("composition", "lighting", "style"):
        value = getattr(frame, name).strip().rstrip("。.")
        if not value:
            continue
        if len("。".join([*required[:-1], *selected, value, control])) <= limit:
            selected.append(value)
        else:
            omitted.append(name)
    return "。".join([*required[:-1], *selected, control]), omitted
