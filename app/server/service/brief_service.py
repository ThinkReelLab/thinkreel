# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Resolve explicit production requirements before model capability validation."""
import re

from app.domain import Brief


def resolve_brief(brief: Brief) -> Brief:
    # Use requirements, not creative source material, to override remembered defaults.
    requirements = brief.requirements
    durations = {int(value) for value in re.findall(
        r"(?:每(?:个)?镜(?:头)?|单镜(?:头)?)\s*(?:时长)?\s*(?:为|是|[:：])?\s*(\d+)\s*秒",
        requirements)}
    durations |= {int(value) for match in re.findall(
        r"(?:each shot|per shot)\s*(?::|is|lasts)?\s*(\d+)\s*(?:seconds?|s)\b|"
        r"(\d+)\s*(?:seconds?|s)\s*(?:each|per shot)\b", requirements, re.I)
        for value in match if value}
    compact = re.findall(r"(\d+)\s*(?:个?镜(?:头)?|shots?)\s*[×x*]\s*(\d+)\s*(?:秒|seconds?|s)",
                         requirements, re.I)
    durations |= {int(duration) for _, duration in compact}
    counts = {int(value) for value in re.findall(
        r"(?<!\d)(\d+)\s*(?:个?镜头|shots?\b)", requirements, re.I)}
    counts |= {int(count) for count, _ in compact}
    values = brief.model_dump()
    if len(durations) == 1:
        duration = next(iter(durations))
        if (1 <= duration <= 3600 and brief.episode_seconds % duration == 0
                and (not counts or counts == {brief.episode_seconds // duration})):
            values["shot_seconds"] = duration
    no_narration = re.search(r"(?:无旁白|不要旁白|不加旁白|无需旁白|no narration|no voiceover)", requirements, re.I)
    requested_narration = re.search(r"(?:需要旁白|加入旁白|添加旁白|要有旁白|with narration)", requirements, re.I)
    if no_narration and not requested_narration:
        values["voiceover"] = False
    return Brief.model_validate(values)
