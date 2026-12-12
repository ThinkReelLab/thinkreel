# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""字幕语言转换与同源时间轴；沿用文本缓存与预算，不调用视频模型。

Subtitle translation with a shared timeline; reuse text caches and budgets without calling video
models.
"""
import re
from pydantic import Field
from app.domain import Schema
from app.domain.subtitle import bilingual_parts, canonical_subtitle_cues


class SubtitleLine(Schema):
    shot_id: str
    zh: str = Field(min_length=1, max_length=600)
    en: str = Field(min_length=1, max_length=1200)


class SubtitleTranslation(Schema):
    lines: list[SubtitleLine]


class SubtitleOperations:
    async def subtitle_texts(self, project, episode):
        mode = project.brief.delivery.subtitles
        if mode == "none":
            return {}
        # Translate both sources. Informational captions cannot suppress speech subtitles.
        entries = []
        for shot in episode.shots:
            if shot.subtitle_cues:
                entries.extend({"shot_id": f"{shot.id}:caption:{i}", "text": cue.text}
                               for i, cue in enumerate(canonical_subtitle_cues(shot)))
            if shot.narration:
                entries.append({"shot_id": shot.id, "text": shot.narration})
        if not entries:
            return {}
        texts = {}
        untranslated = []
        for entry in entries:
            bilingual = bilingual_parts(entry["text"])
            if bilingual:
                zh, en = (part.strip() for part in bilingual)
                texts[entry["shot_id"]] = zh if mode == "zh" else en if mode == "en" else zh + "\n" + en
            else:
                untranslated.append(entry)
        entries = untranslated
        if not entries:
            return texts
        if mode == "zh" and all(re.search(r"[\u3400-\u9fff]", e["text"]) for e in entries):
            return {**texts, **{e["shot_id"]: e["text"] for e in entries}}
        if mode == "en" and all(not re.search(r"[\u3400-\u9fff]", e["text"]) for e in entries):
            return {**texts, **{e["shot_id"]: e["text"] for e in entries}}
        import json
        prompt = ("将台词翻译为简体中文和自然英文，保留人物关系、信息差、笑点和语气，"
                  "不加解释或新剧情。原文为中文时 zh 逐字保留原文；英文时 en 逐字保留原文。"
                  "每条 shot_id 原样返回且顺序不变，只输出 lines，每项包含 shot_id/zh/en。\n"
                  + json.dumps(entries, ensure_ascii=False))
        result = await self.text(project, prompt, SubtitleTranslation, {
            "lines": [{"shot_id": e["shot_id"], "zh": e["text"],
                       "en": "[Offline subtitle preview]"} for e in entries]})
        if [line.shot_id for line in result.lines] != [e["shot_id"] for e in entries]:
            raise ValueError("字幕翻译镜头对应不一致，请重新导出或选择中文字幕；已有视频片段保留")
        for line, entry in zip(result.lines, entries, strict=True):
            chinese = bool(re.search(r"[\u3400-\u9fff]", entry["text"]))
            zh = entry["text"] if chinese else line.zh
            en = line.en if chinese else entry["text"]
            # Reserve the separating newline for the language boundary; model
            # paragraph breaks must not be mistaken for a second language.
            texts[line.shot_id] = (zh if mode == "zh" else en if mode == "en" else
                                  " ".join(zh.splitlines()) + "\n" + " ".join(en.splitlines()))
        return texts
