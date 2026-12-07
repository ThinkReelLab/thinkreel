# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Conservative identities and current-text evidence for script review."""
import hashlib
import json
import re
from copy import deepcopy
from decimal import Decimal
from difflib import SequenceMatcher


def freeze_defect(direction, original=None):
    """Keep the defect definition stable when current observations are refreshed."""
    if "original_defect" not in direction:
        source = original or direction
        direction["original_defect"] = deepcopy({
            k: source[k] for k in ("category", "location", "evidence", "fix") if k in source})
    return direction


def quoted_fragments(evidence):
    return [q for group in re.findall(r'“([^”]+)”|"([^"]+)"|「([^」]+)」', evidence)
            for q in group if q]


def script_scope(direction, draft):
    location = direction.get("location", "")
    # Numeric candidate IDs must not match episode numbers, shot labels or seconds.
    numeric_scope = re.sub(
        r"第\s*\d+\s*[集镜]|(?:镜(?:头)?|\bshot|\bepisode)\s*\d+|"
        r"\d+:\d{2}(?:\s*[-–—]\s*\d+:\d{2})?|"
        r"(?:\d+(?:\.\d+)?[–—~-]\s*)?\d+(?:\.\d+)?\s*[s秒%]",
        "", location, flags=re.I)
    ids = tuple(c["id"] for c in draft.get("candidates", [])
                if isinstance(c, dict) and c.get("id") and re.search(
                    r"(?<![A-Za-z0-9_-])" + re.escape(c["id"]) + r"(?![A-Za-z0-9_-])",
                    numeric_scope if c["id"].isdigit() else location))
    episodes = tuple(re.findall(r"第\s*(\d+)\s*集", location))
    return ids, episodes


def verdict_input(direction, draft, contract):
    """Bind a verified conclusion to the entire affected candidate and review contract."""
    ids, _ = script_scope(direction, draft)
    if len(ids) != 1:
        return None
    candidate = next(c for c in draft["candidates"] if c["id"] == ids[0])
    return hashlib.sha256(json.dumps(
        [candidate, contract], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def same_script_input(direction, before, after):
    """Cross-version findings are portable only when every affected candidate is identical."""
    before_ids, _ = script_scope(direction, before)
    after_ids, _ = script_scope(direction, after)
    if before_ids != after_ids:
        return False
    if not before_ids:
        return before == after
    def scoped(draft):
        return [c for c in draft["candidates"] if c["id"] in before_ids]
    return scoped(before) == scoped(after)


def script_repair_batches(draft, directions):
    """Group confirmed findings by candidate and connected episode scope."""
    batches = {}
    for direction in sorted(directions, key=lambda d: d["severity"] != "blocker"):
        ids, episodes = script_scope(direction, draft)
        for candidate_id in ids or (None,):
            batch = batches.setdefault(candidate_id, {
                "candidate_id": candidate_id, "issues": [], "episodes": set(), "whole_candidate": False,
            })
            batch["issues"].append(direction)
            batch["episodes"].update(map(int, episodes))
            batch["whole_candidate"] |= not episodes
    for batch in batches.values():
        batch["episodes"] = sorted(batch["episodes"]) if not batch.pop("whole_candidate") else []
    return list(batches.values())


_NUMBERED_SHOT = re.compile(r"(?m)^镜头\s*(\d+)[ \t]*(?:[（(：:｜|][^\n]*)?\r?$")
_BRACKETED_SHOT = re.compile(r"(?m)^【\s*镜(?:头)?\s*(\d+)\s*[｜|：:][^\n]*】[ \t]*\r?$")
_SHOT_HEADING = re.compile(
    r"(?mi)^[ \t]*(?:#{1,6}[ \t]+)?(?:【|\[)?[ \t]*(?:镜(?:头)?|shot)[ \t]*(\d+)"
    r"[ \t]*(?:[（(:：｜|][^\n]*|[】\]]?)[ \t]*\r?$")
_TIMED_SHOT = re.compile(
    r"(?m)^【\s*(\d+(?:\.\d+)?)\s*(?:秒|s)?\s*[-–—~～至到]\s*"
    r"(\d+(?:\.\d+)?)\s*(?:秒|s)\s*[｜|：:][^\n]*】[ \t]*$")
_FIELDS = {"synopsis": r"梗概|剧情摘要|\bsynopsis\b",
           "hook": r"开场钩子|开头钩子|开场字段|(?:改写|更新|同步)开场|\bhook\b",
           "cliffhanger": r"结尾钩子|尾钩|悬念字段|\bcliffhanger\b",
           "rationale": r"创作方向|方向说明|\brationale\b"}


def _edit_units(body, *, shot_blocks=True):
    numbered = list((_SHOT_HEADING if shot_blocks else _NUMBERED_SHOT).finditer(body))
    timed = list(_TIMED_SHOT.finditer(body)) if not numbered else []
    headings = numbered or timed
    if headings:
        ids = [int(m[1]) for m in numbered] if numbered else [tuple(map(Decimal, m.groups())) for m in timed]
        if len(set(ids)) == len(ids):
            return ("numbered" if numbered else "timed", ids, [body[:headings[0].start()]] + [
                body[m.start():headings[i + 1].start() if i + 1 < len(headings) else len(body)]
                for i, m in enumerate(headings)])
    return "paragraph", [], re.findall(r"[^\n。！？!?]+[。！？!?]*|\n+|[。！？!?]+", body)


def _shot_numbers(location, *, shot_blocks=True):
    if shot_blocks:
        return {int(n) for group in re.findall(
            r"(?:镜(?:头)?|\bshot)\s*(\d+(?:\s*[、，,/]\s*\d+)*)|第\s*(\d+(?:\s*[、，,/]\s*\d+)*)\s*镜",
            location, re.I) for value in group for n in re.findall(r"\d+", value)}
    groups = re.findall(
        r"镜头\s*(\d+(?:\s*[、，,/]\s*\d+)*)|第\s*(\d+(?:\s*[、，,/]\s*\d+)*)\s*镜", location)
    return {int(n) for match in groups for group in match for n in re.findall(r"\d+", group)}


def _quote_units(evidence, units):
    compact = [re.sub(r"\s+", "", u) for u in units]
    text = "".join(compact)
    ranges = []
    for quote in quoted_fragments(evidence):
        for part in re.split(r"…+|\.{3,}", quote):
            needle = re.sub(r"\s+", "", part)
            if len(needle) < 4:
                continue
            start = text.find(needle)
            if start < 0 or text.find(needle, start + 1) >= 0:
                continue
            end = start + len(needle)
            offset = 0
            found = set()
            for index, unit in enumerate(compact):
                if unit and offset < end and offset + len(unit) > start:
                    found.add(index)
                offset += len(unit)
            ranges.append(found)
    return set().union(*ranges)


def script_edit_scope(draft, findings, *, shot_blocks=True):
    """Map confirmed findings to editable sections; ambiguous scopes grant no access."""
    # #region debug-point B:shot-scope
    import os
    if os.getenv("THINKREEL_DEBUG_BOUNDARY"):
        try:
            import urllib.request
            urllib.request.urlopen(urllib.request.Request(os.environ["THINKREEL_DEBUG_BOUNDARY"], data=json.dumps({"sessionId": "script-stage-boundary", "runId": os.getenv("THINKREEL_DEBUG_RUN", "pre"), "hypothesisId": "B", "location": "script_edit_scope", "msg": "[DEBUG] actual repair scope inputs", "data": {"locations": [d.get("location") for d in findings], "units": [[_edit_units(e["script"])[0], len(_edit_units(e["script"])[1])] for c in draft.get("candidates", []) for e in c.get("episodes", [])]}}).encode(), headers={"Content-Type": "application/json"}), timeout=1).close()
        except Exception:
            pass
    # #endregion
    scopes = {}
    for finding in findings:
        ids, episodes = script_scope(finding, draft)
        candidates = [c for c in draft["candidates"] if c["id"] in ids or not ids and
                      current_script_evidence(finding["evidence"], {"candidates": [c]}, finding)]
        if not ids and len(candidates) != 1:
            continue
        labels = " ".join(finding.get(k, "") for k in ("location", "fix"))
        evidence = finding.get("evidence", "")
        numbers = _shot_numbers(finding.get("location", ""), shot_blocks=shot_blocks)
        if shot_blocks:
            # Permit named destination shots so a move can update both endpoints.
            numbers |= _shot_numbers(finding.get("fix", ""))
        for candidate in candidates:
            scope = scopes.setdefault(candidate["id"], {"rationale": False, "episodes": {}})
            scope["rationale"] |= bool(re.search(_FIELDS["rationale"], labels, re.I))
            moved_times = (set(re.findall(r"(\d+(?:\.\d+)?)\s*秒", evidence))
                           if shot_blocks and re.search(r"移到|移至|拆到|提前|顺延|延到|延至", labels) else set())
            if moved_times:
                scope["rationale"] |= bool(moved_times & set(re.findall(
                    r"(\d+(?:\.\d+)?)\s*秒", candidate.get("rationale", ""))))
            for episode in candidate["episodes"]:
                number = episode["number"]
                if episodes and str(number) not in episodes:
                    continue
                kind, headers, units = _edit_units(episode["script"], shot_blocks=shot_blocks)
                quoted = _quote_units(evidence, units)
                if not episodes and not quoted and len(candidate["episodes"]) != 1:
                    continue
                indices = set()
                if kind != "paragraph" and numbers:
                    indices = {i for i, key in enumerate(headers, 1)
                               if (key if kind == "numbered" else i) in numbers}
                elif quoted:
                    indices = quoted
                entry = scope["episodes"].setdefault(str(number), {"units": [], "fields": []})
                entry["units"] = sorted(set(entry["units"]) | indices)
                fields = {key for key in ("synopsis", "hook", "cliffhanger")
                          if re.search(_FIELDS[key], labels, re.I)}
                if shot_blocks and indices:
                    fields |= {key for key in ("synopsis", "hook", "cliffhanger")
                               if _quote_units(evidence, [episode.get(key, "")])}
                    fields |= {key for key in ("synopsis", "hook", "cliffhanger")
                               if moved_times & set(re.findall(
                                   r"(\d+(?:\.\d+)?)\s*秒", episode.get(key, "")))}
                entry["fields"] = sorted(set(entry["fields"]) | fields)
    return scopes


def _heading_bounds(header):
    clock = re.search(r"(\d+):([0-5]\d)\s*[-–—~～至到]\s*(\d+):([0-5]\d)", header)
    if clock:
        return tuple(Decimal(int(clock[i]) * 60 + int(clock[i + 1])) for i in (1, 3))
    span = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:秒|s(?:ec(?:onds?)?)?)?\s*[-–—~～至到]\s*"
        r"(\d+(?:\.\d+)?)\s*(?:秒|s(?:ec(?:onds?)?)?)", header, re.I)
    return tuple(map(Decimal, span.groups())) if span else None


def script_patch_compatible(original, proposed, allowed):
    """A linked patch must preserve its numbering and all editable time boundaries."""
    kind, keys, before = _edit_units(original)
    new_kind, new_keys, after = _edit_units(proposed)
    if kind != new_kind or keys != new_keys:
        return False
    if kind == "paragraph":
        return True
    return all(_heading_bounds(before[i].split("\n", 1)[0]) == _heading_bounds(after[i].split("\n", 1)[0])
               for i in allowed if 0 < i < len(before))


def script_patch_conflicts(draft, revision, scopes):
    """Identify structurally invalid editable episodes, without touching either input."""
    originals = {c["id"]: c for c in draft["candidates"]}
    conflicts = []
    for patch in revision.get("patches", []):
        candidate = originals.get(patch["candidate_id"])
        local = (scopes or {}).get(patch["candidate_id"])
        if candidate is None or local is None:
            continue
        episodes = {e["number"]: e for e in candidate["episodes"]}
        for episode in patch.get("episodes", []):
            original = episodes.get(episode["number"])
            allowed = local["episodes"].get(str(episode["number"]), {}).get("units", [])
            proposed = episode.get("script")
            if (original and proposed is not None and allowed
                    and not script_patch_compatible(original["script"], proposed, allowed)):
                conflicts.append({"candidate_id": patch["candidate_id"], "episode_number": episode["number"],
                                  "required_headings": [u.partition("\n")[0]
                                                        for u in _edit_units(original["script"])[2][1:]]})
    return conflicts


def scoped_script_edit(original, proposed, allowed, *, shot_blocks=True):
    """Keep untouched units byte for byte, rejecting ambiguous structural edits."""
    # #region debug-point E:boundary-consistency
    import os
    if os.getenv("THINKREEL_DEBUG_BOUNDARY"):
        try:
            import urllib.request
            urllib.request.urlopen(urllib.request.Request(os.environ["THINKREEL_DEBUG_BOUNDARY"], data=json.dumps({"sessionId": "script-stage-boundary", "runId": os.getenv("THINKREEL_DEBUG_RUN", "pre-audit"), "hypothesisId": "E", "location": "scoped_script_edit", "msg": "[DEBUG] segmentation and timing identities", "data": {"edit_ids": _edit_units(original)[1], "timing_ids": list(script_shots(original)), "allowed": allowed}}).encode(), headers={"Content-Type": "application/json"}), timeout=1).close()
        except Exception:
            pass
    # #endregion
    if not allowed:
        return original
    if shot_blocks and not script_patch_compatible(original, proposed, allowed):
        return original
    kind, keys, before = _edit_units(original, shot_blocks=shot_blocks)
    new_kind, new_keys, after = _edit_units(proposed, shot_blocks=shot_blocks)
    editable = set(allowed)
    if kind != "paragraph":
        if kind != new_kind or keys != new_keys:
            return original
        result = []
        for index, (a, b) in enumerate(zip(before, after, strict=True)):
            if index not in editable:
                result.append(a)
            else:
                # The separator belongs to the existing boundary.
                result.append(b.rstrip("\r\n") + a[len(a.rstrip("\r\n")):])
        return "".join(result)
    if new_kind != "paragraph":
        return original
    result = []
    anchors = [i for i, unit in enumerate(before) if unit.strip()]
    for tag, start, end, left, right in SequenceMatcher(a=before, b=after, autojunk=False).get_opcodes():
        if tag == "replace" and end - start == right - left:
            result.extend(after[left + i] if start + i in editable else before[start + i]
                          for i in range(end - start))
        elif tag == "insert":
            adjacent = (max((i for i in anchors if i < start), default=-1),
                        next((i for i in anchors if i >= start), -1))
            if editable.intersection(adjacent):
                result.extend(after[left:right])
        elif (tag != "equal" and start < end
              and all(i in editable or not before[i].strip() for i in range(start, end))
              and editable.intersection(range(start, end))):
            result.extend(after[left:right])
        else:
            result.extend(before[start:end])
    merged = "".join(result)
    return merged if merged.strip() else original


def script_review_excerpt(finding, draft):
    """Provide the named episode for narrative checks, or the named shot and neighbors."""
    ids, episodes = script_scope(finding, draft)
    numbers = _shot_numbers(finding.get("location", ""))
    excerpt = []
    for candidate in draft["candidates"]:
        if ids and candidate["id"] not in ids:
            continue
        scoped = []
        for episode in candidate["episodes"]:
            if episodes and str(episode["number"]) not in episodes:
                continue
            data = {k: episode[k] for k in ("number", "title", "synopsis", "hook", "cliffhanger", "script")}
            if numbers and finding.get("category") in {"timing", "continuity", "execution", "identity"}:
                kind, keys, units = _edit_units(data["script"])
                named = {i for i, key in enumerate(keys, 1)
                         if (key if kind == "numbered" else i) in numbers}
                if named:
                    relevant = {i + shift for i in named for shift in (-1, 0, 1)}
                    data["script"] = "\n[省略其余镜头]\n".join(
                        text for i, text in enumerate(units) if i > 0 and i in relevant)
            scoped.append(data)
        excerpt.append({"id": candidate["id"], "rationale": candidate["rationale"], "episodes": scoped})
    return excerpt


def script_revision_effects(before, after):
    """Actual changed fields by candidate and episode, independent of the writer's claims."""
    effects = {}
    for old, new in zip(before["candidates"], after["candidates"], strict=True):
        episodes = {}
        for a, b in zip(old["episodes"], new["episodes"], strict=True):
            fields = [k for k in a if a[k] != b[k]]
            if fields:
                episodes[str(a["number"])] = fields
        rationale = old["rationale"] != new["rationale"]
        if rationale or episodes:
            effects[old["id"]] = {"rationale": rationale, "episodes": episodes}
    return effects


def current_script_evidence(evidence, draft, direction):
    """A shared finding must be supported in each candidate it claims to affect."""
    ids, _ = script_scope(direction, draft)
    if not ids:
        return evidence_matches(evidence, draft, direction)
    return all(evidence_matches(evidence, {"candidates": [c]}, direction)
               for c in draft["candidates"] if c["id"] in ids)


def evidence_matches(evidence, draft, direction=None):
    ids, episodes = script_scope(direction or {}, draft)
    texts = []
    for candidate in draft.get("candidates", []):
        if not isinstance(candidate, dict) or ids and candidate.get("id") not in ids:
            continue
        if not episodes or "rationale" in (direction or {}).get("location", "").lower():
            texts.append(candidate.get("rationale", ""))
        for episode in candidate.get("episodes", []):
            if not isinstance(episode, dict) or episodes and str(episode.get("number")) not in episodes:
                continue
            texts.extend(episode.get(field, "") for field in
                         ("script", "synopsis", "hook", "cliffhanger"))
    texts = [re.sub(r"\s+", "", text) for text in texts if isinstance(text, str)]
    quotes = quoted_fragments(evidence)
    checked = 0
    for quote in quotes:
        fragments = [re.sub(r"\s+", "", s) for s in re.split(r"…+|\.{3,}", quote)]
        fragments = [s for s in fragments if s]
        if not fragments or any(len(s) < 4 for s in fragments):
            continue
        checked += 1
        for text in texts:
            end = 0
            for fragment in fragments:
                start = text.find(fragment, end)
                if start < 0:
                    break
                end = start + len(fragment)
            else:
                break
        else:
            return False
    return checked > 0


def direction_for_draft(direction, draft):
    """Keep the archived finding intact; expose only current quotations to models."""
    data = dict(direction)
    evidence = data.get("evidence", "")
    if not quoted_fragments(evidence) or evidence_matches(evidence, draft, data):
        return data
    def replace_quote(match):
        quote = match.group(0)
        return quote if evidence_matches(quote, draft, data) else "[历史引文已隔离]"
    data["evidence"] = re.sub(r'“[^”]+”|"[^"]+"|「[^」]+」', replace_quote, evidence)
    data["verification_required"] = True
    data["fix"] = (
        "先在当前稿核查原缺陷是否仍在；不存在则凭当前证据销项，禁止恢复旧动作或道具。"
        "原建议仅供等效修复参考：" + re.sub(
            r'“[^”]+”|"[^"]+"|「[^」]+」', replace_quote, data.get("fix", "")))
    return data


_SPAN = r"(\d+(?:\.\d+)?)\s*(?:秒|s)?\s*[-–—~～至到]\s*(\d+(?:\.\d+)?)\s*(?:秒|s)"


def script_shots(body, *, shot_blocks=True):
    """Read explicit shot headers or sequential, contiguous time-section headers."""
    if shot_blocks:
        kind, keys, units = _edit_units(body)
        if kind == "numbered":
            return {key: (unit.partition("\n")[2], _heading_bounds(unit.partition("\n")[0]))
                    for key, unit in zip(keys, units[1:], strict=True)}
        if kind == "timed" and keys[0][0] == 0 and all(
                a < b and (i == 0 or keys[i - 1][1] == a) for i, (a, b) in enumerate(keys)):
            return {i: (unit.partition("\n")[2], bounds)
                    for i, (unit, bounds) in enumerate(zip(units[1:], keys, strict=True), 1)}
        return {}
    headings = list(re.finditer(r"(?m)^镜头\s*(\d+)\s*(?:[（(：:][^\n]*)?$", body))
    if not headings:
        headings = list(_BRACKETED_SHOT.finditer(body))
    if headings:
        if len({m[1] for m in headings}) != len(headings):
            return {}
        shots = {}
        for i, heading in enumerate(headings):
            span = re.search(_SPAN, heading[0])
            clock = re.search(r"(\d+):(\d{2})\s*[-–—]\s*(\d+):(\d{2})", heading[0])
            bounds = (tuple(Decimal(int(clock[i]) * 60 + int(clock[i + 1])) for i in (1, 3))
                      if clock else tuple(map(Decimal, span.groups())) if span else None)
            end = headings[i + 1].start() if i + 1 < len(headings) else len(body)
            shots[int(heading[1])] = (body[heading.end():end], bounds)
        return shots
    headings = list(re.finditer(r"(?m)^【\s*" + _SPAN + r"\s*[｜|：:][^\n]*】\s*$", body))
    if not headings:
        return {}
    spans = [tuple(map(Decimal, m.groups())) for m in headings]
    if spans[0][0] != 0 or any(a >= b or i and spans[i - 1][1] != a
                              for i, (a, b) in enumerate(spans)):
        return {}
    return {i + 1: (re.split(r"(?m)^【", body[m.end():], maxsplit=1)[0], spans[i])
            for i, m in enumerate(headings)}


def script_mechanical_ruling(issue, body, requirements, *, shot_blocks=False):
    """Withdraw only the specific contradicted timing or camera claim."""
    location, evidence = issue.get("location", ""), issue.get("evidence", "")
    shots = script_shots(body, shot_blocks=shot_blocks)
    hit = re.search(r"镜头\s*(\d+)(?:\s*[→➝]\s*镜头\s*(\d+))?", location)
    if not hit or int(hit[1]) not in shots:
        return ""
    first, bounds = shots[int(hit[1])]
    if (issue.get("category") == "timing" and not hit[2] and bounds
            and re.search(r"越过|越脊|揭示|显露|转场", evidence)
            and re.search(r"停留|展示", evidence)
            and re.search(r"重叠|挤|不足|偏紧|容纳", evidence)
            and not re.search(r"对白|配音|旁白|字幕|嘴型|多次|运镜过快|必须静止|保持静止|固定机位", evidence)):
        # Only check the two named events on the same explicit shot timeline.
        reveal = re.search(r"(?:约)?第?\s*" + _SPAN + r"\s*(?:越过|越脊|揭示|显露|完成转场)", first)
        display = re.search(r"第?\s*" + _SPAN + r"[,，：:]\s*[^\n。]{0,60}?(?:停留|展示)(?:约)?\s*(\d+(?:\.\d+)?|[一二三四五六七八九])\s*秒", first)
        if reveal and display and reveal.end() < display.start():
            a, b, c, d = map(Decimal, (*reveal.groups(), *display.groups()[:2]))
            length = display[3]
            length = Decimal("一二三四五六七八九".index(length) + 1) if length in "一二三四五六七八九" else Decimal(length)
            minimum_span = r"(?:至少|不得少于)\s*(\d+(?:\.\d+)?)(?:\s*[-–—~～至到]\s*(\d+(?:\.\d+)?))?\s*秒"
            minimums = (re.findall(minimum_span + r"[^。；\n]{0,12}(?:展示|停留)", requirements)
                        + re.findall(r"(?:展示|停留)[^。；\n]{0,8}?" + minimum_span, requirements))
            minimum = max((Decimal(y or x) for x, y in minimums), default=length)
            if bounds[0] <= a < b <= c < d <= bounds[1] and d - c >= max(length, minimum):
                return f"正文的动作 {a}–{b} 秒与展示 {c}–{d} 秒不重叠，展示窗口为 {d-c} 秒。"
    if (issue.get("category") == "continuity" and hit[2] and int(hit[2]) == int(hit[1]) + 1
            and int(hit[2]) in shots and re.search(r"(?:高度|视野|遮挡).{0,18}回退|回到.{0,16}低位", evidence)
            and not re.search(r"越轴|换地点|轴线|反向|锚点不一致|提前出场", evidence)
            and not re.search(r"视野(?:始终|必须|保持)无遮挡|(?:不可|不得|不能|禁止)[^。；\n]{0,8}(?:遮挡|遮住|被挡)", requirements)):
        second, _ = shots[int(hit[2])]
        first_visual = [line for line in first.strip().splitlines()
                        if line.strip() and not re.match(r"\s*(?:声音|配乐|光线|字幕)[：:]", line)]
        second_visual = [line for line in second.strip().splitlines() if line.strip()
                         and not re.match(r"\s*(?:场景|声音|配乐|光线|字幕)[：:]", line)]
        if (first_visual and second_visual
                and re.search(r"(?:收在|保持).{0,22}高度.{0,10}(?:不再下降|保持不变)", first_visual[-1])
                and re.search(r"(?:已升高|同一高度|上镜高度).{0,22}继续.{0,10}(?:前进|推进)", second_visual[0])
                and re.search(r"(?:前方|前景).{0,12}(?:随接近|逐渐).{0,28}(?:遮[住挡]|挡住)远景", second_visual[0])
                and not re.search(r"俯冲|降低机位|下降至|急降|回到低位|逆向", second_visual[0])):
            return "前镜收在抬升后的高度，后镜在该高度继续前进；远景被逐渐接近的前景挡住，不表示机位回落。"
    return ""


def script_advisory_reason(issue, draft, requirements, *, match_cut_reveal=False, fixed_cut=False,
                           mechanical_checks=False, stage_boundary=False):
    """Recognize only narrowly scoped claims disproved by the current contract."""
    if issue.get("severity") not in {"major", "blocker"}:
        return ""
    ids, numbers = script_scope(issue, draft)
    if len(ids) != 1 or len(numbers) != 1:
        return ""
    candidate = next(c for c in draft["candidates"] if c["id"] == ids[0])
    episode = next((e for e in candidate["episodes"] if str(e["number"]) == numbers[0]), None)
    if episode is None:
        return ""
    evidence, fix = issue.get("evidence", ""), issue.get("fix", "")
    if stage_boundary:
        body = episode["script"]
        subtitle_counts = {int(n) for n in re.findall(r"(?:仅|只|共|保留)?\s*(\d+)\s*条", requirements)}
        subtitles = [line.strip() for line in re.findall(r"(?m)^字幕[：:]\s*([^\n]*)", body)
                     if line.strip() not in {"无", "无。", "none", "None"}]
        if (issue.get("category") == "editorial" and len(subtitle_counts) == 1
                and len(subtitles) == next(iter(subtitle_counts))
                and re.search(r"条数|数量|给出\d+条字幕", evidence)
                and not re.search(r"不同步|矛盾|时点|时刻|提前|延迟|错位|缺失|重复", evidence)):
            return f"当前正文实际显示 {len(subtitles)} 条字幕，符合明确数量要求；“字幕：无”不是显示文字。"
        shots = script_shots(body)
        numbers = _shot_numbers(issue.get("location", ""))
        if (issue.get("category") == "timing" and numbers
                and re.search(r"独立.{0,5}镜|分镜边界", evidence)
                and not re.search(r"声画不同步|光线不变|整段保持正午|对白|字幕|口型|旁白|换机位|换地点|超出", evidence)):
            number = min(numbers)
            if number in shots:
                visual, bounds = shots[number]
                visual = re.split(r"(?m)^声音[：:]", visual, maxsplit=1)[0]
                moment = re.search(
                    r"第\s*(\d+(?:\.\d+)?)\s*秒[^。；\n]{0,60}?光.{0,18}(?:直接消失|瞬间消失|骤变)", visual)
                transition = re.search(r"(\d+(?:\.\d+)?|[一二两三四五六七八九])\s*秒(?:内)?(?:入夜|变暗|消失)", visual)
                length = transition[1] if transition else "0"
                length = "2" if length == "两" else length
                length = (Decimal("一二三四五六七八九".index(length) + 1)
                          if length in "一二三四五六七八九" else Decimal(length))
                if (bounds and moment and 0 <= Decimal(moment[1]) < bounds[1] - bounds[0]
                        and Decimal(moment[1]) + length <= bounds[1] - bounds[0]
                        and not re.search(r"切至|切到|换机位|转场|另一地点", visual)
                        and not re.search(rf"镜(?:头)?\s*{number}[^。；\n]{{0,30}}(?:光线不变|不得.{0,6}变|保持正午至)", requirements)):
                    return "当前镜头在有效时间窗内描写同一机位的光线骤变，不需要额外镜头才能呈现该事件。"
    if issue.get("severity") != "major":
        return ""
    if mechanical_checks and (reason := script_mechanical_ruling(
            issue, episode["script"], requirements, shot_blocks=stage_boundary)):
        return reason
    if (issue.get("category") in {"editorial", "identity"}
            and (re.search(r"标题.{0,65}(承诺|事实|兑现)|标题.{0,65}依据", evidence)
                 or match_cut_reveal and re.search(r"标题.{0,12}字面.{0,12}替某人", evidence))
            and re.search(r"替谁|被替代|具体人物关系|字面人物", evidence)
            and re.search(r"标题.{0,45}(观看邀请|情绪语气|不承担具体人物事实)", candidate["rationale"])
            and re.search(r"标题.{0,45}(不指向|不承担)", candidate["rationale"])
            and not re.search(r"(标题|片名|替谁|替你)", requirements)):
        return "当前候选明确把标题用作观看邀请；制作要求未指定必须兑现字面人物关系。"
    continuous = (
        r"一镜到底|无缝|同一机位|连续运镜|"
        r"(?:禁止|不得|不能|不允许)(?![^，。；\n]{0,8}镜内)[^，。；\n]{0,6}切"
        if match_cut_reveal else
        r"一镜到底|无缝|同一机位|禁止.{0,6}切|不得.{0,6}切|连续运镜|不能.{0,6}切")
    if issue.get("category") == "continuity" and not re.search(continuous, requirements):
        edges = re.search(r"镜头\s*(\d+)[^→\n]*→\s*镜头\s*(\d+)", issue.get("location", ""))
        if edges and int(edges[2]) == int(edges[1]) + 1:
            section = re.search(rf"(?ms)^镜头\s*{edges[1]}(?!\d)[^\n]*\n(.*?)"
                                rf"^镜头\s*{edges[2]}(?!\d)[^\n]*\n([^\n]+)", episode["script"])
            if section:
                opening = section[2]
                if (fixed_cut and re.search(r"切(?:至|到)固定", opening)
                        and re.search(r"(?:位置|构图|轮廓).{0,15}与上镜末一致", opening)
                        and re.search(r"机位(?:已停稳|不动|完全固定|保持固定)", opening)
                        and re.search(r"机位.{0,25}(?:骤停|转为静止|由动转静)|切点机位状态", evidence)
                        and re.search(r"(?:切点|机位).{0,20}(?:停在|停稳|减速|转为固定)", fix)
                        and not re.search(r"换地点|空间跳变|空间锚点不一致|轴线|越轴|出场提前", evidence + fix)):
                    return "当前稿明确切到固定机位且保留前镜空间锚点；前镜运动到后镜静止无需跨镜减速。"
                if (re.search(r"切至固定|切到固定", opening)
                        and re.search(r"(?:位置|构图).{0,15}与上镜末一致", opening)
                        and re.search(r"机位(?:已停稳|不动)", opening)):
                    if (re.search(r"(?:缺少|缺乏|无|没有)(?:减速|停车|停稳)|缺.{0,5}减速停稳", evidence)
                            and re.search(r"减速|停稳", fix)):
                        return "正文明确切到固定机位，且保留前镜位置或构图锚点；无需补拍跨镜减速。"
                    if (match_cut_reveal
                            and re.search(r"(?:无|缺(?:少|乏)?)(?:人物)?入画(?:依据|交代)|无人物.{0,5}过渡", evidence)
                            and re.search(r"前镜|镜头\s*" + edges[1] + r"|(?:先|提前).{0,8}(?:空台|出场|入画)", fix)
                            and re.search(r"不(?:出现|表现|拍到)人物", section[1])
                            and re.search(r"切点.{0,6}已站定|起幅.{0,6}已站定", opening)
                            and not re.search(r"必须.{0,10}(?:入画|抵达)|拍出.{0,10}(?:入画|抵达)", requirements)):
                        return "前镜明确不展示人物，后镜在同一空间锚点切到已站定人物；无需补拍入画过程。"
    if (issue.get("category") == "editorial"
            and re.search(r"提前.{0,12}(发现|出现|出场)|首次出现.{0,10}冲突", evidence)
            and re.search(r"(人物本人|人物).{0,15}(延到|延至|保留到)", fix)):
        number = re.search(r"镜头\s*(\d+)", issue.get("location", ""))
        if number:
            section = re.search(rf"(?ms)^镜头\s*{number[1]}(?!\d)[^\n]*\n(.*?)(?=^镜头\s*\d|\Z)", episode["script"])
            actor = r"人物|男子|女子|身影|行人|徒步者|人形|人影|剪影|人类|衣人|(?:一|两|二|三)名|(?:他|她|他们|她们)"
            visual = "\n".join(line for line in section[1].splitlines()
                               if not line.startswith(("声音：", "音乐："))) if section else ""
            quoted_actor = any(re.search(actor, quote) for quote in quoted_fragments(evidence))
            if visual and quoted_actor and not re.search(actor, visual):
                return "被指提前出场的镜头只描述景物，当前镜头没有被指的人物出场。"
    return ""


def widen_bilingual_subtitles(draft, requirements, *, allow_rationale=False):
    """Expand an unambiguous final-shot cue within its existing narration window."""
    if re.search(r"字幕[^。；\n]{0,20}\d+(?:\.\d+)?\s*(?:秒|s|–|—)|"
                 r"\d+(?:\.\d+)?\s*(?:秒|s)[^。；\n]{0,15}(?:入字幕|字幕起|显示字幕)|"
                 r"字幕[^。；\n]{0,15}(?:时点固定|不得提前|不早于|逐字同步)", requirements):
        return []
    window = r"(\d+(?:\.\d+)?)([–—-])(\d+(?:\.\d+)?)s"
    cue = re.compile(rf"(?m)^{window}([：:]\s*中英双语(?:主)?字幕(?:与旁白同收)?[：:]\s*)([^\r\n]+)")
    voice = re.compile(rf"(?m)^{window}[：:]\s*旁白([^\r\n]+)")
    changes = []
    for candidate in draft["candidates"]:
        for episode in candidate["episodes"]:
            body = episode["script"]
            shots = list(re.finditer(r"(?m)^镜头\s*\d+[^\n]*", body))
            if not shots:
                continue
            bounds = re.search(window, shots[-1][0])
            if not bounds:
                continue
            offset = shots[-1].end()
            final = body[offset:]
            cues, voices = list(cue.finditer(final)), list(voice.finditer(final))
            timed_subtitles = re.findall(rf"(?m)^{window}[：:][^：:\r\n]*字幕[^：:\r\n]*[：:]", final)
            if len(cues) != 1 or len(voices) != 1 or len(timed_subtitles) != 1:
                continue
            match, narration = cues[0], voices[0]
            start, end = Decimal(match[1]), Decimal(match[3])
            speech_start, speech_end = Decimal(narration[1]), Decimal(narration[3])
            languages = re.split(r"\s*/\s*", match[5])
            if (end != speech_end or not speech_start < start < end or len(languages) != 2
                    or not Decimal(bounds[1]) <= speech_start < end <= Decimal(bounds[3])
                    or not re.search(r"[\u3400-\u9fff]", languages[0])
                    or languages[0].strip() not in narration[4]
                    or not re.search(r"[A-Za-z]{2,}", languages[1])):
                continue
            target = max(Decimal(2), Decimal(len(languages[1])) / 20,
                         Decimal(len(re.findall(r"[\u3400-\u9fff]", languages[0]))) / 8)
            new_start = max(speech_start, end - max(target, Decimal(3)))
            if end - start >= target or end - new_start < target or new_start >= start:
                continue
            old_window = f"{match[1]}{match[2]}{match[3]}s"
            rendered_start = format(new_start.normalize(), "f")
            new_window = f"{rendered_start}{match[2]}{match[3]}s"
            mirror = re.compile(r"(字幕\s*)" + re.escape(old_window))
            if not allow_rationale and mirror.search(candidate["rationale"]):
                continue
            episode["script"] = body[:offset + match.start(1)] + rendered_start + body[offset + match.end(1):]
            for key in ("synopsis", "hook", "cliffhanger"):
                episode[key] = mirror.sub(r"\g<1>" + new_window, episode[key])
            if allow_rationale:
                candidate["rationale"] = mirror.sub(r"\g<1>" + new_window, candidate["rationale"])
            changes.append({"candidate_id": candidate["id"], "episode_number": episode["number"],
                            "before": old_window, "after": new_window})
    return changes


def same_issue(left, right, draft, *, same_current_quotes=False, shot_blocks=False):
    """Never merge separate candidates, episodes or unrelated defects by location alone."""
    left_scope, right_scope = script_scope(left, draft), script_scope(right, draft)
    if left_scope != right_scope:
        return False
    if not left_scope[0]:
        # Ambiguous locations only merge identical findings.
        return all(left.get(k) == right.get(k) for k in ("category", "location", "evidence"))
    def shots(value):
        if shot_blocks:
            return _shot_numbers(value.get("location", ""))
        return {number for match in re.findall(
            r"镜头\s*(\d+)|第\s*(\d+)\s*镜", value.get("location", ""))
                for number in match if number}
    left_shots, right_shots = shots(left), shots(right)
    if left_shots and right_shots and not left_shots & right_shots:
        return False
    a, b = left.get("evidence", ""), right.get("evidence", "")
    if a == b:
        return True
    if left.get("category") != right.get("category"):
        return False
    if same_current_quotes and left_shots == right_shots and left_shots:
        def citations(value):
            return {re.sub(r"[\s，。；！？,.!?]+", "", q)
                    for q in quoted_fragments(value) if len(q.strip()) >= 8}
        a_quotes, b_quotes = citations(a), citations(b)
        def fix_bigrams(direction):
            text = re.sub(r"[\W_]+", "", direction.get("fix", ""))
            return {text[i:i + 2] for i in range(len(text) - 1)}
        fa, fb = fix_bigrams(left), fix_bigrams(right)
        # Matching source is not enough if the required correction differs.
        if len(a_quotes) >= 2 and a_quotes == b_quotes and len(fa & fb) >= 6 and len(fa & fb) / len(fa | fb) >= .25:
            return True
        if (shot_blocks and a_quotes and b_quotes
                and any(a in b or b in a for a in a_quotes for b in b_quotes)
                and len(fa & fb) >= 8 and len(fa & fb) / len(fa | fb) >= .35):
            return True
    def grams(value):
        value = re.sub(r"[\W_]+", "", value)
        return {value[i:i + 3] for i in range(max(0, len(value) - 2))}
    a, b = grams(a), grams(b)
    overlap = len(a & b) / len(a | b) if a and b else 0
    same_fix = (left.get("fix") == right.get("fix")
                and len(grams(left.get("fix", ""))) >= 16)
    # Quotes alone can describe two different problems with the same scene.
    return overlap >= .72 or same_fix and overlap >= .15


def direction_key(data):
    # Preserve the existing identity for the first observation and paid replay.
    return "script-" + hashlib.sha256(json.dumps(
        {k: data[k] for k in ("category", "location", "evidence")},
        ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]
