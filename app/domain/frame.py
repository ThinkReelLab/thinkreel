# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Grounded single-frame intent and deterministic image-prompt compilation."""
import re
from typing import Literal

from pydantic import Field, model_validator

from app.domain.values import Schema


class Evidence(Schema):
    source: Literal["asset", "project", "script"]
    quote: str = Field(min_length=4, max_length=200)


class Anchor(Schema):
    source: Literal["asset", "project", "script"]
    # Single-character entity names are valid; grounding, not length, proves identity.
    quote: str = Field(min_length=1, max_length=120, pattern=r"\S")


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
    # None identifies a pre-revision contract; an empty string explicitly means frame-only.
    appearance_revision: str | None = Field(default=None, max_length=600)
    revision_focus: str | None = Field(default=None, min_length=1, max_length=300, pattern=r"\S")
    revised_silhouette: str | None = Field(default=None, min_length=1, max_length=220, pattern=r"\S")
    render_subject: str | None = Field(default=None, min_length=1, max_length=320, pattern=r"\S")
    local_edit: str | None = Field(default=None, min_length=1, max_length=300, pattern=r"\S")


class EditBox(Schema):
    """Localized edit region in thousandths of the displayed image."""
    left: int = Field(ge=0, le=999)
    top: int = Field(ge=0, le=999)
    right: int = Field(ge=1, le=1000)
    bottom: int = Field(ge=1, le=1000)

    @model_validator(mode="after")
    def local_region(self):
        w, h = self.right - self.left, self.bottom - self.top
        if min(w, h) < 25 or w * h > 250_000:
            raise ValueError("遮罩必须覆盖一处明确的局部区域")
        return self

    def ffmpeg_box(self):
        w, h = self.right - self.left, self.bottom - self.top
        return (f"drawbox=x=iw*{self.left}/1000:y=ih*{self.top}/1000:"
                f"w=iw*{w}/1000:h=ih*{h}/1000:c=gray:t=fill")

    def ffmpeg_crop(self):
        w, h = self.right - self.left, self.bottom - self.top
        return f"crop=iw*{w}/1000:ih*{h}/1000:iw*{self.left}/1000:ih*{self.top}/1000"


class EditLocalization(Schema):
    region: EditBox | None = None
    regions: list[EditBox] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def bounded_regions(self):
        if self.region and self.regions:
            raise ValueError("只允许一种遮罩坐标格式")
        if sum((b.right - b.left) * (b.bottom - b.top) for b in self.regions) > 250_000:
            raise ValueError("局部遮罩总面积不得超过全图四分之一")
        return self

    def boxes(self):
        return [self.region] if self.region else self.regions


MULTI_FRAME = re.compile(
    r"前一刻.{0,60}下一刻|从白天.{0,30}到夜晚|先.{1,60}(?:然后|再).{1,40}|"
    r"左右分屏|前后对照|多格拼贴|split[- ]screen|before[- ]and[- ]after|"
    r"first\b.{1,60}\bthen\b", re.I)
NEGATION = re.compile(r"(?:不|无|避免|禁止|不要|不得)[^，。；;]{0,12}$|\b(?:no|not|without|avoid)\s.{0,20}$", re.I)
SHOT_CITATION = re.compile(r"^(镜(?:头)?\s*\d+\s*\(\d+(?:\.\d+)?-\d+(?:\.\d+)?s\))\s+(.+)$")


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
            if 1 <= len(quote) <= 120 and quote.strip() and quote in text and update(anchor, name + "_anchor", quote):
                break
    for index, evidence in enumerate(normalized.evidence):
        field = f"evidence[{index}]"
        if update(evidence, field, evidence.quote):
            continue
        # A shot locator may be prepended to a later verbatim excerpt from that same line.
        # Remove only the locator; never rewrite, join or invent the quoted story text.
        match = SHOT_CITATION.fullmatch(evidence.quote) if evidence.source == "script" else None
        if match:
            locator, quote = match.groups()
            if (4 <= len(quote) <= 200
                    and re.search(r"(?m)^[ \t]*" + re.escape(locator) + r"[^\S\r\n]+[^\r\n]*"
                                  + re.escape(quote), sources.get("script", ""))):
                update(evidence, field, quote)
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
    for detail in (frame.revision_focus, frame.revised_silhouette, frame.appearance_revision,
                   frame.render_subject, frame.local_edit):
        if detail:
            issues.extend(expression_issues(detail))
    return list(dict.fromkeys(issues))


class FrameCapacity(ValueError):
    pass


def revision_clause(feedback):
    text = feedback.strip().rstrip("。.").strip()
    return "本次必须落实的修改（与后文冲突时以此为准）：" + text + "。" if text else ""


def compile_reference_edit(frame, limit, *, masked=False):
    """Describe the new pixels; keep legacy appearance and narrative metadata out of the edit."""
    if not frame.local_edit or not frame.revision_focus:
        raise ValueError("局部改图缺少明确的可见修改目标")
    target = frame.local_edit.strip().rstrip("。.")
    instruction = ("填满输入图的灰色区域并重建对应结构，灰块是待填区域，成图中不能保留标记。重建内容："
                   if masked else "在输入的单张图上只重绘指定部位：")
    prompt = (f"{instruction}{target}。"
              "保留该部位之外的主体、姿势、服装、环境、画幅及构图；局部边缘、材质和光线自然衔接。"
              "输出同一时刻的一张完整画面。")
    if len(prompt) > limit:
        raise FrameCapacity("局部改图的目标超出图片模型限制")
    return prompt


def compile_frame(frame, limit, variation="", *, revision_feedback="", silhouette=""):
    """Never truncate required identity, state, setting or invariant clauses."""
    required = list(dict.fromkeys(
        s.strip().rstrip("。.") for s in
        [frame.render_subject or frame.subject, frame.setting, frame.state, *frame.must_keep] if s.strip()))
    silhouette = frame.revised_silhouette or silhouette
    if silhouette:
        required.insert(0, "当前单帧必须清楚呈现的完整轮廓：" + silhouette.rstrip("。."))
    if frame.revision_focus:
        # The original feedback remains in the receipt for review. Send its visual result,
        # without repeating the rejected appearance from conversational negatives.
        required.insert(0, "画面优先呈现：" + frame.revision_focus.strip().rstrip("。."))
        if frame.appearance_revision and not frame.render_subject:
            required.insert(1, frame.appearance_revision.strip().rstrip("。."))
    else:
        instructions = "；".join(dict.fromkeys(filter(None, (revision_feedback.strip(), frame.appearance_revision))))
        if priority := revision_clause(instructions):
            required.insert(0, priority[:-1])
    # Control instructions contain no story subjects, props or genre examples.
    control = "单帧、单一时刻、连续空间；无拼贴、文字、水印。"
    if variation:
        required.append("取景：" + variation + "；保持主体、状态与空间关系")
    # For a revision these fields are how the changed feature becomes visible.
    framing = ("composition", "lighting") if frame.revision_focus else ()
    required.extend(value for name in framing if (value := getattr(frame, name).strip().rstrip("。.").strip()))
    required.append(control)
    if len("。".join(required)) > limit:
        raise FrameCapacity("主体、场所、状态与固定特征超出图片模型限制，需要精简画面计划")
    selected, omitted = [], []
    for name in ("composition", "lighting", "style"):
        if name in framing:
            continue
        value = getattr(frame, name).strip().rstrip("。.")
        if not value:
            continue
        if len("。".join([*required[:-1], *selected, value, control])) <= limit:
            selected.append(value)
        else:
            omitted.append(name)
    return "。".join([*required[:-1], *selected, control]), omitted


def compile_variant(frame, limit, variation, *, revision_feedback="", silhouette=""):
    """Reframe the same instant. The master composition is never a variant input."""
    body = frame.model_copy(update={"composition": "", "appearance_revision": None, "revision_focus": None})
    # Legacy frames sometimes put camera directives into otherwise physical fields.
    # Keep the entity or action in mixed clauses; remove only the screen placement.
    for name in ("subject", "setting", "state", "lighting", "style"):
        setattr(body, name, physical_details(getattr(frame, name)))
    body.must_keep = [value for detail in frame.must_keep if (value := physical_details(detail))]
    camera = variation.rstrip("。") + "。"
    priority = ("同一主体在这一阶段的外形：" + revision_feedback.rstrip("。.") + "。"
                if frame.revision_focus and revision_feedback else revision_clause(revision_feedback))
    base, omitted = compile_frame(body, limit - len(camera) - len(priority), silhouette=silhouette)
    return priority + camera + base, ["composition", *omitted]


def physical_details(text):
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"(^|[，。；;、：:])\s*(?:前|中|后|近|远|背)景(?:为|是)?(?:虚化)?的?", r"\1", text)
    text = re.sub(r"(?:\d+:\d+\s*)?(?:竖|横)\s*构图|画面\s*(?:中央|中心|中[上下]?部|[上下]半部|底部|[上下左右]侧|[左右][上下])"
                  r"(?:\s*偏[左右]|主要面积)?|画面[上下]三分之一|"
                  r"(?:高|低)机位(?:仰[拍视]|俯[拍视])?|广角|(?:正面|侧面)?(?:微距|特写)|"
                  r"虚化(?:的)?|"
                  r"(?:a\s+)?(?:wide|medium|close-up|low-angle|high-angle)\s+(?:shot|view|framing)\b|"
                  r"\b(?:in|at|toward)\s+the\s+(?:(?:upper|lower)\s+)?(?:left|right|center|top|bottom)"
                  r"\s+(?:of the (?:frame|image)|of frame)\b", "", text, flags=re.I)
    text = re.sub(r"占据?画面|正面(?=站立|站姿|坐姿)|(?:占据?|位于|从|朝向|呈)\s*(?=[，。；;、]|$)|"
                  r"\b(?:foreground|background|midground)\b(?=\s*(?:[,.;]|$))", "", text, flags=re.I)
    return "，".join(part.strip(" ：:，。；;、") for part in re.split(r"[，。；;]+", text)
                    if part.strip(" ：:，。；;、"))
