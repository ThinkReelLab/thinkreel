# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Program-owned script gates; model severity never grants blocking authority."""
import hashlib
import re
from decimal import Decimal

from app.server.service.script_closure_service import script_shots


def script_gate_findings(brief, draft):
    findings = {}
    for candidate in draft.get("candidates", []):
        for episode in candidate.get("episodes", []):
            body = episode["script"]
            location = f"{candidate['id']} 第{episode['number']}集"

            def add(code, quote, explanation, fix, category, location=location):
                key = "gate-" + hashlib.sha256(f"{location}:{code}".encode()).hexdigest()[:20]
                findings[key] = {
                    "direction_id": key, "severity": "blocker", "category": category,
                    "location": location, "evidence": f"当前正文“{quote}”；{explanation}",
                    "fix": fix, "hard_gate": code,
                }

            shots = script_shots(body)
            # Script prose need not contain the final storyboard layout. Check
            # explicit layouts only; never infer action duration from verb count.
            if shots:
                expected_count = brief.episode_seconds // brief.shot_seconds
                if sorted(shots) != list(range(1, expected_count + 1)):
                    heading = body.strip().splitlines()[0]
                    add("shot_count", heading, f"明确镜头编号为{sorted(shots)}，要求{expected_count}镜。",
                        f"按{expected_count}镜、每镜{brief.shot_seconds}秒组织原有事件，保留核心内容。", "timing")
                spans = [bounds for _, bounds in shots.values()]
                if spans and all(bounds is not None for bounds in spans):
                    expected = [(Decimal(i * brief.shot_seconds), Decimal((i + 1) * brief.shot_seconds))
                                for i in range(expected_count)]
                    if spans != expected:
                        heading = body.strip().splitlines()[0]
                        add("shot_timeline", heading,
                            f"明确时间段为{spans}，要求连续{expected_count}镜×{brief.shot_seconds}秒。",
                            "保持用户总时长和每镜时长，修正明确镜头时间段及对应事件时间。", "timing")
            if not brief.voiceover:
                for match in re.finditer(r"(?mi)^[ \t]*(?:旁白|narration)[：:][ \t]*([^\n]+)", body):
                    speech = match[1].strip()
                    if re.fullmatch(r"(?:无|无旁白|无配音|none|n/?a|[-—])(?:[。.]|[（(].*?[）)])?", speech, re.I):
                        continue
                    add("voiceover", match[0].strip(), "用户已关闭后期旁白，正文仍明确安排旁白。",
                        "删除后期旁白，以原有可见动作、声音设计或字幕保留核心信息。", "execution")
                    break
    return findings
