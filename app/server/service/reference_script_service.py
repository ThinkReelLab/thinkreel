# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Synchronize reference revisions with the selected script using anchored edits."""
import hashlib
import json
import re

from pydantic import Field

from app.domain.errors import TextSubmissionUnconfirmed
from app.domain.values import Schema
from app.model.providers.text_output import TextOutputError
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.utils.time import now


SPEECH = re.compile(
    r"^\s*(?:[（(【\[]\s*(?:旁白(?:（[^）]+）)?|画外音|对白|VO|V\.O\.|narrator|voice[- ]?over)"
    r"\s*[）)】\]]\s*[:：]?\s*|(?:旁白|画外音|对白|VO|V\.O\.|narrator|voice[- ]?over)\s*[:：]\s*"
    r"|[^：:\n]{1,30}[（(][^）)\n]{1,30}[）)]\s*[:：]\s*)", re.I)
QUOTED = re.compile(r'“[^”]+”|「[^」]+」|『[^』]+』|"[^"]+"')
MARKER = re.compile(r"^\s*(?:【[^】]+】|(?:初态|过渡|终态|中止态|start|transition|target|end)[：:])", re.I)
DIALOGUE = re.compile(
    r"(?:删|替换|改|重写|调整|更新|修改|增加|补|加上)[^。！？\n]{0,12}(?:台词|旁白|对白|画外音)"
    r"|(?:台词|旁白|对白|画外音)[^。！？\n]{0,16}(?:改成|改为|删|替换|重写|调整为|修改为)"
    r"|\b(?:change|rewrite|replace|remove|update|revise)\b[^.!?\n]{0,32}\b(?:dialogue|narration|voiceover)\b", re.I)


def dialogue_requested(text):
    negation = r"(?:不要|不用|无需|不必|别|不|do not|don't)"
    for match in DIALOGUE.finditer(text):
        if (not re.search(negation + r"\s*$", text[max(0, match.start() - 10):match.start()], re.I)
                and not re.search(negation + r"\s*(?:改|删|重写|替换|修改|调整|change|rewrite|replace)",
                                  match[0], re.I)):
            return True
    return False


class ScriptVisualEdit(Schema):
    line: int = Field(ge=1)
    before: str = Field(min_length=1, max_length=1600)
    after: str = Field(max_length=2200)
    dialogue: bool = False
    evidence: str = Field(default="", max_length=400)


class ReferenceScriptPatch(Schema):
    edits: list[ScriptVisualEdit] = Field(default_factory=list, max_length=50)
    reason: str = Field(min_length=1, max_length=400)


class ReferenceScriptPatchRejected(ValueError):
    """A received patch that still fails validation after the bounded correction."""


def apply_script_edits(script, patch, appearance, feedback, *, speakers=()):
    """Validate exact spans and protect spoken lines, headers and all untouched text."""
    lines = script.splitlines(keepends=True)
    edits = {}
    for edit in patch.edits:
        if (not edit.before.strip()
                or edit.before.splitlines() != [edit.before] or edit.after.splitlines() not in ([], [edit.after])):
            raise ValueError("请对原稿中的有效行各返回至多一处单行替换")
        number = edit.line
        before, after = edit.before, edit.after
        if not edit.dialogue and (number > len(lines) or before not in lines[number - 1]):
            # A complete original line can identify itself when a model miscounts lines.
            # Short fragments or duplicate quotes cannot safely change their target.
            matches = [(i, line) for i, line in enumerate(lines, 1) if before in line]
            if len(matches) == 1 and matches[0][1].rstrip("\r\n") == before:
                number = matches[0][0]
        if number > len(lines) or number in edits:
            raise ValueError("请对原稿中的有效行各返回至多一处单行替换")
        line = lines[number - 1]
        if before not in line or line.find(before) != line.rfind(before) or before == after:
            raise ValueError("修改前的文字必须是该行唯一且有实际变化的原文片段")
        begin = line.index(before)
        end = begin + len(before)
        speech = SPEECH.match(line)
        if not speech and speakers:
            speech = re.match(r"^\s*(?:" + "|".join(re.escape(name) for name in speakers) + r")\s*[:：]\s*", line)
        quotes = [m.span() for m in QUOTED.finditer(line)]
        marker = MARKER.match(line)
        if marker and not edit.dialogue and begin == 0:
            prefix = marker[0]
            # Accept a copied heading only when it is identical on both sides.
            if before.startswith(prefix) and after.startswith(prefix):
                begin = len(prefix)
                after = after[len(prefix):]
        if marker and begin < marker.end():
            raise ValueError("不得修改场次、形态或时间标识")
        if edit.dialogue:
            evidence = edit.evidence.strip()
            explicit = bool(evidence and evidence in feedback and dialogue_requested(feedback) and dialogue_requested(evidence))
            conflict = bool(len(evidence) >= 3 and evidence in appearance and not explicit)
            if not (explicit or conflict) or not (speech and begin >= speech.end()
                    or not speech and any(left < begin and end < right for left, right in quotes)):
                raise ValueError("台词仅能替换已标识的说话内容，并引用用户的改词要求或冲突的新设定")
            if not after.strip() or SPEECH.match(after) or MARKER.match(after):
                raise ValueError("此操作不能删除整句台词、改变说话人或新增场次")
        elif (speech or any(begin < right and left < end for left, right in quotes)
              or SPEECH.match(after) or MARKER.match(after) or QUOTED.search(after)):
            raise ValueError("画面修改不得覆盖已有台词或新增说话人")
        edits[number] = line[:begin] + after + line[end:]
    return "".join(edits.get(i, line) for i, line in enumerate(lines, 1))


class ReferenceScriptOperations:
    async def synchronize_reference_script(self, project, job, asset):
        saved = asset.preparation.get("reference_frame", {})
        fingerprint = saved.get("fingerprint")
        frame = saved.get("frame") or {}
        if (not fingerprint or frame.get("appearance_revision") is None
                or asset.preparation.get("script_sync", {}).get("fingerprint") == fingerprint):
            return
        if "reference_revision_input" not in asset.preparation or (
                asset.reference.get("status") and
                (asset.reference.get("reference_contract") or {}).get("fingerprint") != fingerprint):
            return
        appearance = frame["appearance_revision"].strip()
        feedback = asset.feedback.strip()
        if (not appearance or appearance == asset.preparation["reference_revision_input"]) and not dialogue_requested(feedback):
            asset.preparation["script_sync"] = {"fingerprint": fingerprint, "status": "unchanged"}
            await run_io(self.save, project)
            return
        self.reference_editable(project)
        changed = {}
        speakers = sorted({name.strip() for a in project.assets if a.kind == "character"
                           for name in (a.name, a.form.identity if a.form else "") if name.strip()})
        for episode in project.episodes:
            script = episode.script
            await run_io(self.checkpoint, job, f"第 {script.number} 集：同步「{asset.name}」相关正文与台词")
            task = prompts.render("production/reference_script_sync.md", content=json.dumps({
                "asset": {"id": asset.id, "name": asset.name, "kind": asset.kind,
                          "form": asset.form.model_dump() if asset.form else None},
                "appearance": appearance, "previous_appearance": asset.preparation["reference_revision_input"],
                "request": feedback, "episode": script.number, "title": script.title,
                "lines": script.script.splitlines()}, ensure_ascii=False))
            retry = task
            mock = {"edits": [], "reason": "离线模式未提供剧本改写响应"}
            for attempt in range(2):
                result = None
                try:
                    asset.preparation["script_sync_request"] = hashlib.sha256(
                        (retry + ReferenceScriptPatch.__name__).encode()).hexdigest()
                    result = await self.text(project, retry, ReferenceScriptPatch, mock)
                    revised = apply_script_edits(script.script, result, appearance, feedback, speakers=speakers)
                    break
                except TextSubmissionUnconfirmed:
                    raise
                except ValueError as error:
                    if result is None and not isinstance(error, TextOutputError):
                        raise
                    if attempt:
                        raise ReferenceScriptPatchRejected(
                            f"第 {script.number} 集「{asset.name}」的剧本同步未通过校验，原文已保留：{error}"
                        ) from error
                    retry = task + "\n仅纠正上次的修改范围，不要重写剧本：" + str(error) + "\n"
                    if result:
                        retry += result.model_dump_json()
            if revised != script.script:
                changed[script.number] = revised
        self.commit_reference_script(project, asset, changed, fingerprint=fingerprint, job_id=job["id"],
                                     feedback=feedback or appearance)
        await run_io(self.save, project)

    async def sync_saved_reference_script(self, project, job, asset):
        if asset.reference.get("status") != "ready":
            return
        contract = asset.reference.get("reference_contract") or {}
        frame = contract.get("frame") or {}
        if (project.mode == "real" and frame.get("revision_focus")
                and (asset.reference.get("visual_review") or {}).get("status") != "sampled"):
            return
        try:
            await self.synchronize_reference_script(project, job, asset)
        except ReferenceScriptPatchRejected as error:
            message = str(error)
            asset.preparation["script_sync"] = {
                "fingerprint": asset.preparation["reference_frame"]["fingerprint"],
                "status": "deferred", "reason": message,
            }
            asset.preparation.pop("script_sync_request", None)
            await run_io(self.save, project)
            await run_io(self.checkpoint, job, f"{message}。参考图已保存；如需改正文或台词，可在剧本中单独修改。")

    def commit_reference_script(self, project, asset, changed, *, fingerprint, job_id, feedback):
        """Update the production copy and selected candidate in the same project save."""
        if changed:
            prev = next(c for c in project.candidates if c.id == project.selected_script)
            candidate_episodes = {e.number: e for e in prev.episodes}
            for episode in project.episodes:
                if episode.script.number not in changed:
                    continue
                if candidate_episodes[episode.script.number].script != episode.script.script:
                    raise ValueError("已选剧本和制作剧本不一致，未写入任何修改")
            self.invalidate_reference_storyboards(project, asset)
            revised = prev.model_copy(deep=True)
            episodes = {e.script.number: e for e in project.episodes}
            for script in revised.episodes:
                if script.number in changed:
                    script.script = changed[script.number]
                    episode = episodes[script.number]
                    episode.script = episode.script.model_copy(update={"script": script.script})
            project.candidates = [revised if c.id == prev.id else c for c in project.candidates]
            project.script_revisions.append({
                "job_id": f"reference-script:{job_id}:{asset.id}:{fingerprint}",
                "source_job_id": job_id, "operation": "reference_sync",
                "asset_id": asset.id, "candidate_id": prev.id, "feedback": feedback,
                "episode_numbers": sorted(changed), "created_at": now(),
                "previous": prev.model_dump(), "revised": revised.model_dump()})
        asset.preparation["script_sync"] = {"fingerprint": fingerprint,
                                            "status": "updated" if changed else "unchanged"}
        asset.preparation.pop("script_sync_request", None)
