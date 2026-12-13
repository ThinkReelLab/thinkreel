# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""已确认台词的确定性编译与原片核对；不承担自动重试或存储职责。

Deterministic compilation and original-clip checks for confirmed dialogue; no automatic retry or
storage responsibilities.
"""
import hashlib
import logging
import json
import re
import unicodedata

from app.domain.entities import SpeechLine
from app.domain.commands import Cue
from app.domain.narration import audio_source, estimate_narration
from app.domain.subtitle import SpeechTimelineError, canonical_subtitle_cues
from app.server.service.speech_beat_service import ensure_speech_beats, validate_speech_beats
from app.server.service.async_io import run_io
from app.utils.time import now

MARKER = "\n【已确认声音计划】\n"
QUOTES = re.compile(r'[“「『"]([^”」』"\n]+)[”」』"]')
COLON_SPEECH = re.compile(r"(?:说|喊|问|回答)(?:道)?[：:]\s*([^。.!！?？；;\n]+)")
SPEAKING = re.compile(r"(?:说道|说出|说话|(?:说|喊|问|回答)[：:]|念出|喊道|问道|回答道|开口说|嘴唇开合|口型|对白|台词|\b(?:dialogue|speaks?|says?)\b)", re.I)
logger = logging.getLogger(__name__)

# Remove only explicit negative speech clauses, never the whole field. A later
# positive instruction still has to pass the same confirmed-dialogue guard.
NEGATIVE_SPEECH = re.compile(
    r"(?:不出现|不进行|不做|不让|不生成|不要|禁止|避免|不得|没有|无|不)"
    r"(?:任何|新增|额外|人物|角色|其他人物|全程|可见|明显|直接|的|需|要|再|出现|生成|进行|对|有){0,5}"
    r"(?:说话口型|嘴唇开合|开口说话|开口说|说话|对口型|口型|对白|台词)"
    r"|(?:no|without|do not)\s+(?:any\s+|additional\s+)?(?:dialogue|speech|speaking|lip[- ]sync)",
    re.I)


def speech_instructions(field):
    return NEGATIVE_SPEECH.sub("", field)


def spoken_text(text):
    """仅忽略空白、标点与字母大小写；不把近义改写当成同一句台词。

    Ignore only whitespace, punctuation and letter case; synonymous rewrites are not identical
    dialogue.
    """
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold()
                   if unicodedata.category(c)[0] in {"L", "N"})


def dialogue_issues(lines, cues, duration):
    issues = []
    previous_end = 0
    for cue in cues:
        if cue["start"] < previous_end or cue["end"] > duration or cue["end"] <= cue["start"]:
            issues.append("识别或校准时间轴须有序、不重叠且位于镜内")
        previous_end = cue["end"]
    actual = spoken_text("".join(c["text"] for c in cues))
    expected = spoken_text("".join(line.text for line in lines))
    if actual != expected:
        issues.append("原片识别对白与已确认台词不一致（可能漏词、改词、额外台词或识别误差），请试听原片")
        return issues
    # ASR 无法分离的一段跨越两个台词窗时保守转人工。
    # Require manual review when an inseparable ASR segment spans two dialogue windows.
    cursor, ranges = 0, []
    for cue in cues:
        end = cursor + len(spoken_text(cue["text"]))
        ranges.append((cursor, end, cue))
        cursor = end
    cursor = 0
    for line in lines:
        end = cursor + len(spoken_text(line.text))
        matched = [cue for start, stop, cue in ranges if start < end and stop > cursor]
        if not matched or min(c["start"] for c in matched) < line.start - 0.5 \
                or max(c["end"] for c in matched) > line.end + 0.5:
            issues.append("实际对白时间轴超出确认时间窗，请试听并校准分镜")
        cursor = end
    return issues


class SpeechPlanOperations:
    @staticmethod
    def validate_storyboard_repair(original, revised, native_audio):
        if [(s.id, s.order, s.duration, s.asset_ids, s.asset_variants) for s in revised] != [
                (s.id, s.order, s.duration, s.asset_ids, s.asset_variants) for s in original]:
            raise ValueError("分镜声音调整改变了镜头标识、时长或素材绑定")
        for before, after in zip(original, revised, strict=True):
            after.voice_config = before.voice_config.model_copy(deep=True) if before.voice_config else None
            after.voice_history = [dict(value) for value in before.voice_history]
            if before.subtitle_cues and not after.subtitle_cues:
                after.subtitle_cues = [cue.model_copy(deep=True) for cue in before.subtitle_cues]
            if before.subtitle_cues and canonical_subtitle_cues(before) != canonical_subtitle_cues(after):
                raise SpeechTimelineError(f"镜头 {before.order} 静默字幕原稿被声音修订改动，已保留原稿")
        if native_audio:
            def native(shot):
                return [(line.text, line.speaker, line.delivery) for line in
                        (shot.speech_plan or []) if line.source == "native"]
            for before, after in zip(original, revised, strict=True):
                if native(before) and native(before) != native(after):
                    raise ValueError("自动修复不能删改已确认的原生台词或说话人物")

    def validate_storyboard_speech(self, project, episode, shots):
        """在候选副本上校验，尚未保存的镜头也使用正确剧本与声音约束。

        Validate candidate copies so unsaved shots also use the correct script and speech constraints.
        """
        candidate = project.model_copy(deep=True)
        target = self.episode(candidate, episode.script.number)
        target.shots = shots
        _, spec = self.settings.choose("video", candidate.brief)
        for shot in shots:
            self.compile_speech_prompt(candidate, shot, spec, shot.video_prompt)

    def storyboard_readiness(self, project, episode):
        bound = {aid for shot in episode.shots for aid in shot.asset_ids}
        pending = [asset.name for asset in project.assets if asset.id in bound and (
            not asset.approved or asset.reference.get("status") != "ready")]
        if pending:
            return {"status": "references_pending", "issues": [], "references": pending}
        issues = []
        adaptations = []
        try:
            preferred, spec = self.settings.choose("video", project.brief)
        except ValueError:
            # 浏览项目不依赖当前密钥是否就绪；能力/配置错误仍由提交门禁处理。
            # Project browsing does not require current credentials; submission gates handle capability and
            # configuration errors.
            return {"status": "unavailable", "issues": []}
        for shot in episode.shots:
            try:
                model_id, _ = self.choose_shot_video_model(project, shot)
                if model_id != preferred:
                    adaptations.append({"order": shot.order, "model_id": model_id,
                                        "message": "多人参考将自动适配同供应商且单价不增加的模型。"})
            except ValueError:
                issues.append({"order": shot.order, "kind": "capability",
                               "message": "人物参考数量超出可用视频模型能力，确认后将先自动调整分镜拍法。"})
            try:
                draft = shot.model_copy(deep=True)
                self.compile_speech_prompt(project, draft, spec, draft.video_prompt)
            except ValueError:
                # 诊断留在确认/任务日志，公开投影只给可执行的固定提示。
                # Keep diagnostics in confirmation/task logs; public projections provide only actionable fixed
                # guidance.
                issues.append({"order": shot.order, "message": "对白、画面或台词时间与当前声音方案不匹配。"})
        return {"status": "blocked" if issues else "passed", "issues": issues, "adaptations": adaptations}

    async def ensure_storyboard_speech(self, project, episode, job, result, task, *, force=False):
        """两轮整体修正及一轮剩余镜头修正；通过前不替换分镜。

        Two full correction rounds and one remaining-shot round; replace storyboards only after
        validation passes.
        """
        from app.domain import ShotPlan
        from app.prompt import production as prompts

        # Estimated beat segmentation can be rebuilt from the exact confirmed narration locally.
        # Work on a candidate copy; native dialogue and invalid audio windows retain their guards.
        result = result.model_copy(deep=True)
        def validate_candidate(candidate):
            candidate_episode = episode.model_copy(deep=True)
            for shot in candidate.shots:
                self.restore_authored_speech_identity(project, candidate_episode, shot)
            self.validate_storyboard_speech(project, episode, candidate.shots)

        reason = ""
        try:
            validate_candidate(result)
        except SpeechTimelineError:
            raise
        except ValueError as error:
            reason = str(error)
            logger.warning("分镜声音校验未通过 project_id=%s episode=%s reason=%s",
                           project.id, episode.script.number, reason)
        if not force and not reason:
            return result
        await run_io(self.checkpoint, job, f"第 {episode.script.number} 集：正在调整分镜声音与画面")
        prompt = prompts.render("production/storyboard_speech_repair.md", task=task,
                                content=result.model_dump_json(), issues=reason)
        revised = await self.shot_plan_text(project, prompt, result.model_dump())
        self.validate_storyboard_repair(result.shots, revised.shots, project.brief.native_audio)
        revised = await self.ensure_storyboard_plan(project, episode, job, revised, task)
        try:
            validate_candidate(revised)
            return revised
        except SpeechTimelineError:
            raise
        except ValueError as error:
            if revised == result:
                raise ValueError("自动优化未取得有效进展：分镜声音修订未改变冲突字段") from error
            # 第一轮可能只改声音字段、遗漏画面中的对白。逐镜收集完整反馈，
            # The first round may edit only audio fields and miss visual dialogue. Collect complete feedback
            # per shot,
            # 复用已返回结果，不重新生成已确认素材或放宽声音门禁。
            # reusing received results without regenerating confirmed assets or weakening audio gates.
            candidate = project.model_copy(deep=True)
            self.episode(candidate, episode.script.number).shots = revised.shots
            _, spec = self.settings.choose("video", candidate.brief)
            issues = []
            for shot in revised.shots:
                try:
                    self.compile_speech_prompt(candidate, shot, spec, shot.video_prompt)
                except ValueError as error:
                    issues.append({"order": shot.order, "reason": str(error),
                                   "fields": {name: getattr(shot, name) for name in
                                              ("beat", "visual", "sound", "video_prompt")
                                              if SPEAKING.search(getattr(shot, name))}})
            await run_io(self.checkpoint, job, f"第 {episode.script.number} 集：正在修正剩余声音与画面冲突")
            correction_task = task + (
                "\n以下技术约束优先于原任务对旧分镜的描述：上一轮仅修正了声音字段，"
                "必须同时修正反馈指出的 beat/visual/sound/video_prompt 和时间窗。"
                "不要改动已合格镜头；严格保持镜头标识、顺序、时长和素材绑定。")
            if project.brief.voiceover:
                correction_task += (
                    "后期旁白模式不能保留旧对白，不能用句末添加“全程无台词”掩盖句中"
                    "要求人物说话、唱歌或对口型。用可见的停顿、手势、目光和道具动作"
                    "呈现剧情信息，全部可听叙述仅写入 narration/speech_plan；beat 也"
                    "不能保留对白台词。旁白短句控制在镜内约每秒3字并预留停顿。")
            else:
                correction_task += "原生模式保留已确认剧本中的原文台词，只修复未登记的对白和不合格时间窗。"
            prompt = prompts.render("production/storyboard_speech_repair.md", task=correction_task,
                                    content=revised.model_dump_json(), issues=json.dumps(issues, ensure_ascii=False))
            corrected = await self.shot_plan_text(project, prompt, revised.model_dump())
            self.validate_storyboard_repair(result.shots, corrected.shots, project.brief.native_audio)
            corrected = await self.ensure_storyboard_plan(project, episode, job, corrected, task)
            try:
                validate_candidate(corrected)
                return corrected
            except SpeechTimelineError:
                raise
            except ValueError as error:
                if corrected == revised:
                    raise ValueError("自动优化未取得有效进展：分镜声音修订未改变冲突字段") from error
                # 仅提交剩余冲突镜头，避免长分镜输出反复遗漏相同字段。
                # Submit only shots with remaining conflicts to avoid repeatedly missing the same fields in long
                # outputs.
                candidate = project.model_copy(deep=True)
                self.episode(candidate, episode.script.number).shots = corrected.shots
                remaining, feedback = [], []
                for shot in corrected.shots:
                    try:
                        self.compile_speech_prompt(candidate, shot, spec, shot.video_prompt)
                    except ValueError as error:
                        remaining.append(shot)
                        feedback.append({"order": shot.order, "reason": str(error)})
                await run_io(self.checkpoint, job, f"第 {episode.script.number} 集：正在定向修复镜头 "
                             + "、".join(str(s.order) for s in remaining))
                focused = ShotPlan(shots=remaining)
                prompt = prompts.render(
                    "production/storyboard_speech_repair.md",
                    task=correction_task + "\n本轮只输出提供的冲突镜头，不补齐全集。"
                    "逐项检查并消除 beat/visual/sound/video_prompt 中的旧对白。",
                    content=focused.model_dump_json(), issues=json.dumps(feedback, ensure_ascii=False))
                repaired = await self.shot_plan_text(project, prompt, focused.model_dump())
                self.validate_storyboard_repair(remaining, repaired.shots, project.brief.native_audio)
                replacements = {s.id: s for s in repaired.shots}
                corrected.shots = [replacements.get(s.id, s) for s in corrected.shots]
                corrected = await self.ensure_storyboard_plan(project, episode, job, corrected, task)
                validate_candidate(corrected)
                return corrected

    async def prepare_storyboard_confirmation(self, project, episode, job):
        from app.server.service.reference_service import StoryboardReferencePending

        try:
            await self.prepare_storyboard_quality(project, episode, job)
        except StoryboardReferencePending:
            passed = [s for s in episode.shots if s.request and not self.storyboard_quality_pending(project, episode, [s])]
            if not passed:
                raise
            await run_io(self.checkpoint, job, f"第 {episode.script.number} 集：{len(passed)} 个镜头已通过检查，"
                         "可先开始视频制作；其余镜头的问题已保留")

    async def execute_storyboard_repair(self, project, job):
        from app.domain import ShotPlan
        from app.prompt import production as prompts

        for number in job["episode_numbers"]:
            episode = self.episode(project, number)
            auto_confirm = job["payload"].get("confirm_after_repair", False)
            if episode.storyboard_draft.get("repair_job_id") == job["id"]:
                continue
            if any(s.remote or s.clip or (s.voice and not auto_confirm) for s in episode.shots):
                raise ValueError("已进入视频制作的分镜不能调整声音方案")
            self.validate_plan(project, episode.shots)
            # Confirmation of an already valid audio contract needs only the
            # shared technical gate. Preserve early narration and saved drafts.
            if auto_confirm and self.storyboard_readiness(project, episode)["status"] == "passed":
                await self.prepare_storyboard_confirmation(project, episode, job)
                episode.storyboard_approved = True
                episode.storyboard_draft["repair_job_id"] = job["id"]
                await run_io(self.save, project)
                continue
            if any(s.voice for s in episode.shots):
                raise ValueError("该集已有配音，整体修订会改变已制作内容；请使用镜头局部修订或创建新版本")
            task = prompts.storyboard_prompt(project, episode, 1, len(episode.shots),
                                            notes=self.creative_notes(project.id),
                                            video_constraints=self.settings.storyboard_video_constraints(project.brief))
            result = await self.ensure_storyboard_capabilities(
                project, episode, job, ShotPlan(shots=episode.shots), task)
            result = await self.ensure_storyboard_speech(
                project, episode, job, result, task, force=not auto_confirm)
            self.validate_storyboard_capabilities(project, result.shots)
            await run_io(self.checkpoint, job, f"第 {number} 集：声音方案调整已通过检查，"
                         + ("继续完成生成前技术检查" if auto_confirm else "等待重新确认"))
            for shot in result.shots:
                shot.video_prompt, shot.request, shot.remote, shot.clip, shot.voice = "", {}, {}, {}, {}
                shot.dialogue_check, shot.preflight = {}, {}
                shot.narration_timing = estimate_narration(shot.narration, shot.duration - shot.narration_start)
            episode.shots = result.shots
            episode.storyboard_approved = False
            episode.storyboard_draft = {"repair_job_id": job["id"]}
            await run_io(self.save, project)
            if auto_confirm:
                # Mark completion only after the technical gate has passed; a
                # pending repair must resume here rather than skip confirmation.
                episode.storyboard_draft.pop("repair_job_id", None)
                await self.prepare_storyboard_confirmation(project, episode, job)
                episode.storyboard_approved = True
                episode.storyboard_draft["repair_job_id"] = job["id"]
                await run_io(self.save, project)

    def speech_lines(self, project, shot):
        if shot.speech_plan is not None:
            return shot.speech_plan
        # 兼容既有旁白工作流；人物原生对白不能从剧情描述猜说话人或时间。
        # Support existing narration workflows; never infer speakers or timing of native character
        # dialogue from plot descriptions.
        if project.brief.native_audio and shot.narration.strip():
            raise ValueError("原生对白缺少 speech_plan：请明确逐句原文、说话角色及镜内起止时间")
        if project.brief.voiceover and shot.narration.strip():
            return [SpeechLine(text=shot.narration, speaker="narrator", start=shot.narration_start,
                               end=shot.duration, source="voiceover", delivery="narration")]
        return []

    def validate_speech_plan(self, project, shot, spec):
        # #region debug-point B:speech-contract
        if __import__("os").environ.get("THINKREEL_SPEECH_DEBUG"):
            exec("try:\n import urllib.request, json, os\n urllib.request.urlopen(urllib.request.Request(os.environ['THINKREEL_SPEECH_DEBUG'],data=json.dumps({'sessionId':'speech-identity','runId':os.environ.get('THINKREEL_DEBUG_RUN','pre-fix'),'hypothesisId':'B','msg':'[DEBUG] speech identity contract','data':{'shot_id':shot.id,'plans':[{'speaker':l.speaker,'delivery':l.delivery,'source':l.source} for l in (shot.speech_plan or [])],'voice_config':getattr(shot,'voice_config',{})}}).encode(),headers={'Content-Type':'application/json'}),timeout=.3).close()\nexcept Exception: pass")
        # #endregion
        lines = self.speech_lines(project, shot)
        episode = next(e for e in project.episodes if any(s.id == shot.id for s in e.shots))
        characters = {a.id for a in project.assets if a.kind == "character" and a.id in shot.asset_ids}
        native = [line for line in lines if line.source == "native"]
        voice = [line for line in lines if line.source == "voiceover"]
        if (native and not project.brief.native_audio) or (project.brief.native_audio and not spec.native_audio):
            raise ValueError("原生对白要求项目启用原声且视频模型支持原生声音")
        if voice and not project.brief.voiceover:
            raise ValueError("后期台词要求项目启用配音")
        if native and audio_source(shot, project.brief) != "native":
            raise ValueError("原生对白计划与合成声音来源不一致")
        if voice and audio_source(shot, project.brief) != "voiceover":
            raise ValueError("后期台词计划与合成声音来源不一致")
        last_end = 0
        script_cursor = 0
        script = spoken_text(episode.script.script)
        for line in lines:
            if not spoken_text(line.text):
                raise ValueError("台词须包含可发音文字；静默用空的 speech_plan")
            offscreen = line.source == "voiceover" and line.delivery == "off_screen"
            identities = {a.id for a in project.assets if a.kind == "character"} if offscreen else characters
            if line.speaker != "narrator" and line.speaker not in identities:
                raise ValueError("说话角色必须绑定本镜已确认人物素材")
            if line.delivery == "narration" and line.speaker != "narrator":
                raise ValueError("旁白说话人须为 narrator")
            if line.delivery == "on_screen" and line.speaker == "narrator":
                raise ValueError("画内对白须指定人物素材")
            if line.start < last_end or line.end > shot.duration:
                raise ValueError("逐句台词必须按时间排序、不重叠且完整位于镜内")
            last_end = line.end
            if line.source == "native" and estimate_narration(line.text, line.end - line.start)["estimate_status"] == "over":
                raise ValueError("原生台词估算超出指定说话时间窗，请调整分镜并重新审阅")
            if line.source == "native":
                index = script.find(spoken_text(line.text), script_cursor)
                if index < 0:
                    raise ValueError("原生台词不是已确认剧本原文或顺序不一致，禁止新增、重复或改写对白")
                script_cursor = index + len(spoken_text(line.text))
        if voice and (len(voice) != 1 or voice[0].delivery not in {"narration", "off_screen"} or voice[0].text != shot.narration
                      or voice[0].start != shot.narration_start or voice[0].end != shot.duration):
            raise ValueError("每镜后期配音支持一条旁白或人物画外音，须与 narration 及时间窗一致；人物口型对白需原生模式")
        if spoken_text("".join(line.text for line in lines)) != spoken_text(shot.narration):
            raise ValueError("speech_plan 与 narration 内容不一致；narration 须按顺序汇总全部可听台词")
        return lines

    def compile_speech_prompt(self, project, shot, spec, prompt):
        from app.server.service.storyboard_capability_service import image_instruction_text

        mutable = not (shot.voice or shot.remote or shot.clip)
        if mutable:
            ensure_speech_beats(shot)
        captions = canonical_subtitle_cues(shot)
        if mutable:
            shot.subtitle_cues = captions
        try:
            validate_speech_beats(shot)
        except ValueError as error:
            raise ValueError(f"镜头 {shot.order} {error}") from error
        lines = self.validate_speech_plan(project, shot, spec)
        if MARKER in prompt:
            raise ValueError("视频画面提示词不可覆盖系统声音计划")
        prompt = image_instruction_text(prompt, project.assets)
        visual = image_instruction_text(shot.visual, project.assets)
        if not lines and shot.speech_plan is None and any(
                SPEAKING.search(speech_instructions(field)) for field in (shot.beat, visual, shot.sound)):
            raise ValueError("剧情描述可能包含未登记对白，请填写 speech_plan 后审阅")
        # 可判定的隐藏对白必须先阻断；未引号的复杂语义仍由技术审稿检查。
        # Block detectable hidden dialogue first; technical review checks complex semantics without
        # quotation marks.
        allowed = {spoken_text(line.text) for line in lines if line.source == "native"}
        # A beat explains the story, including dialogue later shortened into
        # narration. It is not a video instruction. Missing legacy audio plans
        # still use the guard above; actual visuals, sound and prompts stay strict.
        for field in (visual, shot.sound, prompt):
            self.validate_speech_description(field, allowed)
        names = {a.id: a.name for a in project.assets}
        plan = [{"text": line.text, "speaker": names.get(line.speaker, line.speaker),
                 "speaker_asset_id": line.speaker, "start": line.start, "end": line.end,
                 "delivery": line.delivery} for line in lines if line.source == "native"]
        contract = ("以下为唯一允许的可听台词，按顺序及时间窗逐字说出；不得改写、补词、重复或新增人声。"
                    "画内对白只由指定人物说出并匹配口型，画外音不让其他人物对口型；台词之外留出静默反应。"
                    if plan else "本镜不生成对白、旁白、歌唱或说话口型；"
                                 "只保留约定环境声与明确要求的非语言呼吸声，不新增台词。")
        if spec.native_audio:
            contract += ("环境声已启用：按 sound 中的约定生成声响，不擅自增加配乐。"
                         if project.brief.delivery.ambient_audio else
                         "环境声已关闭：不添加背景音乐、环境音或音效。")
        return prompt + MARKER + contract + "\n" + json.dumps(plan, ensure_ascii=False)

    @staticmethod
    def validate_speech_description(field, allowed):
        # #region debug-point D:speech-description
        if __import__("os").environ.get("THINKREEL_SPEECH_DEBUG") and SPEAKING.search(field):
            exec("try:\n import urllib.request, os\n urllib.request.urlopen(urllib.request.Request(os.environ['THINKREEL_SPEECH_DEBUG'],data=json.dumps({'sessionId':'speech-identity','runId':os.environ.get('THINKREEL_DEBUG_RUN','pre-fix'),'hypothesisId':'D','msg':'[DEBUG] speech phrase guard','data':{'matched':SPEAKING.search(field).group(),'quotes':len(QUOTES.findall(field)),'allowed_count':len(allowed)}}).encode(),headers={'Content-Type':'application/json'}),timeout=.3).close()\nexcept Exception: pass")
        # #endregion
        field = speech_instructions(field)
        if SPEAKING.search(field):
            quotes = QUOTES.findall(field) + [
                text for text in COLON_SPEECH.findall(field)
                if not text.lstrip().startswith(("“", "「", "『", '"'))]
            if any(spoken_text(q) not in allowed for q in quotes):
                raise ValueError("画面或提示词包含声音计划之外的对白")
            if not allowed:
                raise ValueError("后期旁白或无台词镜头不能要求人物说话；请调整画面提示词")

    @staticmethod
    def sync_voice_plan(shot):
        shot.speech_beats = []
        if shot.speech_plan is not None:
            if any(line.source == "native" for line in shot.speech_plan):
                raise ValueError("已确认原生对白不可自动缩写，请修改剧本及分镜后重新审阅")
            previous = next(iter(shot.speech_plan), None)
            shot.speech_plan = ([SpeechLine(text=shot.narration,
                                           speaker=previous.speaker if previous else "narrator", start=shot.narration_start,
                                           end=shot.duration, source="voiceover",
                                           delivery=previous.delivery if previous else "narration")]
                                if shot.narration.strip() else [])

    def dialogue_fingerprint(self, project, shot, digest):
        episode = next(e for e in project.episodes if any(s.id == shot.id for s in e.shots))
        content = {"version": 1, "sha256": digest, "duration": shot.duration,
                   "lines": [line.model_dump() for line in self.speech_lines(project, shot)],
                   "native_audio": project.brief.native_audio, "source": audio_source(shot, project.brief),
                   "model": self.transcriber.model_name, "script": episode.script.script,
                   "narration": shot.narration}
        return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    async def audit_native_dialogue(self, project, shot):
        # 已完成历史项目不强制迁移；新原声计划（包括明确无对白）必须检查。
        # Do not force migration of completed legacy projects; check new native-audio plans, including
        # explicitly dialogue-free ones.
        if shot.speech_plan is None or not project.brief.native_audio or not shot.clip.get("file"):
            return
        if shot.clip.get("mock"):
            shot.dialogue_check = {"status": "mock", "at": now(), "issues": ["模拟视频不验证真实对白"]}
            await run_io(self.save, project)
            return
        digest, fingerprint = None, None
        try:
            path = await self.media.path_async(shot.clip["file"])
            digest = await run_io(self.transcriber.fingerprint, path)
            fingerprint = self.dialogue_fingerprint(project, shot, digest)
            if shot.dialogue_check.get("fingerprint") == fingerprint:
                return
            self.validate_speech_plan(project, shot, self.settings.models[shot.request["_model_id"]])
            lines = [line for line in self.speech_lines(project, shot) if line.source == "native"]
            cues = [Cue.model_validate(cue).model_dump() for cue in
                    await run_io(self.transcriber.transcribe, path, shot.duration)]
            actual = spoken_text("".join(c["text"] for c in cues))
            expected = spoken_text("".join(line.text for line in lines))
            issues = dialogue_issues(lines, cues, shot.duration)
            shot.dialogue_check = {"status": "review" if issues else "passed", "fingerprint": fingerprint,
                                   "sha256": digest, "at": now(), "expected": expected, "actual": actual,
                                   "cues": cues, "issues": issues, "scope": "audio_text_and_timing_only"}
            if not issues:
                shot.clip["subtitle_cues"] = cues
                shot.clip["transcription"] = {"status": "ready", "sha256": digest, "seconds": shot.duration,
                                              "model": self.transcriber.model_name,
                                              "alignment": "asr_word_timestamps"}
        except Exception as error:
            self.failure_message(project, error, shot_id=shot.id, stage="native_dialogue")
            shot.dialogue_check = {"status": "review", "at": now(), "fingerprint": fingerprint,
                                  "sha256": digest, "issues": [
                "原声核对未完成，请稍后重查或试听校准；原片保留。"]}
        await run_io(self.save, project)

    async def recheck_dialogue(self, id, number, shot_id, request):
        project = await run_io(self.project, id)
        await run_io(self.editable, project)
        episode, shot = self.recovery_shot(project, number, shot_id)
        if shot.speech_plan is None or not project.brief.native_audio or not shot.clip.get("file"):
            raise ValueError("此入口仅用于带声音计划的已生成原声镜头")
        if request.cues is None:
            shot.dialogue_check = {}
            await self.audit_native_dialogue(project, shot)
        else:
            if not request.review_note.strip():
                raise ValueError("人工校准须填写试听依据，不能直接用剧本文字覆盖原声")
            self.validate_speech_plan(project, shot, self.settings.models[shot.request["_model_id"]])
            cues = [cue.model_dump() for cue in request.cues]
            lines = [line for line in shot.speech_plan if line.source == "native"]
            issues = dialogue_issues(lines, cues, shot.duration)
            if issues:
                raise ValueError("人工校准未通过：" + "；".join(issues))
            path = await self.media.path_async(shot.clip["file"])
            digest = await run_io(self.transcriber.fingerprint, path)
            shot.dialogue_check = {"status": "passed", "fingerprint": self.dialogue_fingerprint(project, shot, digest),
                                   "sha256": digest, "at": now(), "cues": cues, "issues": [],
                                   "scope": "manual_audio_text_and_timing", "review_note": request.review_note}
            shot.clip["subtitle_cues"] = cues
            shot.clip["transcription"] = {"status": "ready", "sha256": digest, "seconds": shot.duration,
                                          "model": self.transcriber.model_name, "alignment": "manual_audio_review"}
        episode.output = {}
        await run_io(self.save, project)
        return project

    def require_dialogue_audit(self, project, episode):
        for shot in episode.shots:
            if shot.speech_plan is not None and project.brief.native_audio:
                status = shot.dialogue_check.get("status")
                if status == "mock" and self.settings.mode == "mock":
                    continue
                # 导出前由 audit_native_dialogue 重新计算文件及计划指纹。
                # Recalculate file and plan fingerprints with audit_native_dialogue before export.
                if status != "passed":
                    raise ValueError(f"镜头 {shot.order} 原声对白待核对：原片保留，请试听并处理对白或时间轴差异后合成")
