# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Authored subtitle timelines, independent of speech and rendering."""
import re
from collections import defaultdict

from app.domain.commands import Cue


class SpeechTimelineError(ValueError):
    """Ambiguous saved timelines must not trigger paid text retries."""


HAN = re.compile(r"[\u3400-\u9fff]")
LATIN = re.compile(r"[A-Za-z]")


def bilingual_parts(text):
    """Read the canonical newline and the legacy inline bilingual separator."""
    pair = re.fullmatch(r"(.*[\u3400-\u9fff].*?)(?:\n|/\s+)([^\u3400-\u9fff]+)", text, re.S)
    if pair and LATIN.search(pair[2]):
        return pair.groups()
    return None


def pair_subtitle_cues(cues):
    """Join only a unique Chinese/English pair with exactly the same interval."""
    groups = defaultdict(list)
    for cue in cues:
        groups[cue.start, cue.end].append(cue)
    result = []
    for (start, end), group in sorted(groups.items()):
        if len(group) == 2 and not any(bilingual_parts(cue.text) for cue in group):
            zh = [cue.text for cue in group if HAN.search(cue.text)]
            en = [cue.text for cue in group if not HAN.search(cue.text) and LATIN.search(cue.text)]
            if len(zh) == len(en) == 1 and len(zh[0]) + len(en[0]) < 2000:
                result.append(Cue(start=start, end=end, text=zh[0] + "\n" + en[0]))
                continue
        result.extend(group)
    return result


def canonical_subtitle_cues(shot, *, cues=None):
    """Validate a shot's authored captions without mutating the shot or measured speech."""
    cues = pair_subtitle_cues(shot.subtitle_cues if cues is None else cues)
    previous = 0
    for cue in cues:
        if not cue.text.strip() or not 0 <= previous <= cue.start < cue.end <= shot.duration:
            raise SpeechTimelineError(f"镜头 {shot.order} 字幕时间轴无效：字幕须非空、有序、不重叠且位于镜内")
        previous = cue.end
    return cues


def subtitle_segments(shot, spoken=None, texts=None):
    """Merge authored information with measured speech without dropping either source."""
    texts = texts or {}
    authored = [
        Cue(start=cue.start, end=cue.end,
            text=texts.get(f"{shot.id}:caption:{index}", cue.text))
        for index, cue in enumerate(canonical_subtitle_cues(shot))
    ]
    if spoken is None:
        return authored
    speech = Cue(start=spoken["start"], end=spoken["end"],
                 text=texts.get(shot.id, shot.narration))
    return merge_subtitle_cues([speech, *authored])


def merge_subtitle_cues(cues):
    """Keep native dialogue, authored captions and narration on one nonoverlapping track."""
    boundaries = sorted({point for cue in cues for point in (cue.start, cue.end)})
    segments = []

    def languages(text):
        # Translation returns one newline only at the language boundary.
        pair = bilingual_parts(text)
        return tuple(part.strip() for part in pair) if pair else (text.strip(), "")

    def combine(first, second):
        def merge(a, b):
            def normalize(value):
                return re.sub(r"[\W_]+", "", value).casefold()
            if not a:
                return b
            if not b or normalize(b) == normalize(a):
                return a
            return a + " · " + b
        a, b = languages(first), languages(second)
        above, below = merge(a[0], b[0]), merge(a[1], b[1])
        return above + ("\n" + below if below else "")

    for start, end in zip(boundaries, boundaries[1:], strict=False):
        active = [cue for cue in cues if cue.start <= start and cue.end >= end]
        if not active:
            continue
        text = active[0].text
        for cue in active[1:]:
            text = combine(text, cue.text)
        if segments and segments[-1].end == start and segments[-1].text == text:
            segments[-1] = segments[-1].model_copy(update={"end": end})
        else:
            segments.append(Cue(start=start, end=end, text=text))
    return segments


def missing_speech_subtitles(timeline, cues, tolerance=0.02):
    """Verify coverage of measured speech, not of planned narration windows."""
    gaps = []
    for shot in timeline:
        start, end = shot.get("speech_start"), shot.get("speech_end")
        if start is None or end is None:
            continue
        cursor = start
        for cue in sorted(cues, key=lambda cue: cue.start):
            if cue.end <= cursor or cue.start >= end:
                continue
            if cue.start > cursor + tolerance:
                gaps.append({"shot_id": shot["shot_id"], "start": cursor, "end": min(cue.start, end)})
            cursor = max(cursor, cue.end)
            if cursor >= end:
                break
        if cursor < end - tolerance:
            gaps.append({"shot_id": shot["shot_id"], "start": cursor, "end": end})
    return gaps


def confirmed_subtitle_cues(script, shot):
    """Use explicit labeled captions only; ambiguous text or timing stays unchanged."""
    annotation = re.compile(
        r"(?:字幕|大字)\s*(S\d+)\s*[（(]([^）)]+)[）)]\s*(?:叠加)?[：:]\s*([^；;\n]+)")
    confirmed = {}
    for label, _, text in annotation.findall(script):
        confirmed.setdefault(label, []).append(text.strip())
    cues = []
    for label, timing, text in annotation.findall(shot.visual):
        text = text.strip()
        sources = confirmed.get(label, [])
        # Require exact agreement; never guess where following prose ends.
        if len(sources) != 1 or sources[0] != text:
            return None
        match = re.fullmatch(r"镜内\s*(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)s(?:[，,].*)?", timing)
        if not match:
            return None
        start, end = map(float, match.groups())
        cues.append(Cue(text=text, start=start, end=end))
    if not cues or len(cues) != len(shot.subtitle_cues):
        return None
    # Local recovery changes text only at an already authored, exact window.
    if [(c.start, c.end) for c in cues] != [(c.start, c.end) for c in shot.subtitle_cues]:
        return None
    return canonical_subtitle_cues(shot, cues=cues)
