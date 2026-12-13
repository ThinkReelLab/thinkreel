# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import asyncio
import base64
import hashlib
import json
import re
from typing import Literal

from pydantic import Field, model_validator

from app.domain import Schema
from app.media.montage import montage_frames, render_montage
from app.server.service.async_io import run_io
from app.server.service.continuous_motion import wants_continuous_motion


class MontageStage(Schema):
    form: str = Field(min_length=1, max_length=180)
    background: str = Field(min_length=1, max_length=180)


class MontagePlan(Schema):
    stages: list[MontageStage] = Field(min_length=3, max_length=12)

    def lines(self):
        return [f"{stage.form} | {stage.background}" for stage in self.stages]

    @model_validator(mode="after")
    def distinct_stages(self):
        validate_montage(self.lines())
        return self


class PhaseCheck(Schema):
    index: int = Field(ge=0, le=13)
    status: Literal["pass", "issue"]
    evidence: str = Field(min_length=1, max_length=600)
    repair: str = Field(default="", max_length=600)


class PhaseReview(Schema):
    phases: list[PhaseCheck] = Field(min_length=5, max_length=14)
    note: str = Field(default="", max_length=400, exclude=True)


class PhaseObservation(Schema):
    index: int = Field(ge=0, le=13)
    support: str = Field(min_length=1, max_length=400)
    silhouette: str = Field(min_length=1, max_length=400)
    anatomy: str = Field(min_length=1, max_length=400)


class PhaseObservations(Schema):
    observations: list[PhaseObservation] = Field(min_length=5, max_length=14)
    note: str = Field(default="", max_length=400, exclude=True)


class PhaseMontageMismatch(ValueError):
    pass


async def phase_contact_sheet(media, paths):
    width, height = 224, 396
    columns = min(5, (len(paths) + 1) // 2)
    inputs = [arg for path in paths for arg in ("-i", path)]
    filters = [
        f"[{i}:v]scale={width-4}:{height-4}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x303030,setsar=1[p{i}]"
        for i in range(len(paths))]
    layout = "|".join(f"{i % columns * width}_{i // columns * height}" for i in range(len(paths)))
    filters.append("".join(f"[p{i}]" for i in range(len(paths))) +
                   f"xstack=inputs={len(paths)}:layout={layout}:fill=black[out]")
    output = media.new(".jpg")
    try:
        await media.run(*inputs, "-filter_complex_threads", 1, "-filter_complex", ";".join(filters),
                        "-map", "[out]", "-frames:v", 1, "-q:v", 2, output)
        return await run_io(output.read_bytes)
    finally:
        output.unlink(missing_ok=True)


def validate_montage(lines):
    stages = [line.replace("｜", "|").split("|") for line in lines]
    if not 3 <= len(stages) <= 12 or any(
            len(parts) != 2 or any(not text.strip() or len(text.strip()) > 180 for text in parts)
            for parts in stages):
        raise ValueError("请填写 3–12 个蒙太奇阶段，每行使用「主体形态 | 背景变化」")
    stages = [{"form": form.strip(), "background": background.strip()} for form, background in stages]
    for key in ("form", "background"):
        if len({stage[key].casefold() for stage in stages}) != len(stages):
            raise ValueError("每个蒙太奇阶段必须有不同的主体轮廓和背景变化")
    return stages


def remake_montage(remake):
    return remake.get("auto_plan", {}).get("stages") or remake.get("selection", {}).get("montage")


def explicit_montage_count(direction):
    if wants_continuous_motion(direction):
        return None
    if not re.search(r"硬切|快切|蒙太奇|hard cuts?|montage", direction, re.I):
        return None
    if re.search(r"(?:不要|不做|不用|禁止|avoid|no)\s*(?:逐段|分段)?\s*(?:硬切|快切|蒙太奇|hard cuts?|montage)",
                 direction, re.I):
        return None
    match = re.search(r"(十二|十一|十|九|八|七|六|五|四|三|1[0-2]|[3-9])\s*(?:个|种|段)?\s*"
                      r"(?:中间形态|中间终态|中间阶段|过渡形态|intermediate (?:forms|stages))", direction, re.I)
    if not match:
        return None
    value = match.group(1)
    chinese = "三 四 五 六 七 八 九 十 十一 十二".split()
    return int(value) if value.isascii() else 3 + chinese.index(value)


def remake_requires_original_job(remake):
    return bool(remake.get("phase_plans") or remake_montage(remake) or remake.get("continuous_shots")
                or (remake.get("selection", {}).get("auto_direction") and not remake.get("auto_plan")))


def montage_stage_counts(duration, *, rapid=False):
    allowed = []
    for count in range(3, 13):
        try:
            montage_frames(duration, count, rapid=rapid)
        except ValueError:
            continue
        allowed.append(count)
    return allowed


class MontageOperations:
    def verified_montage_plan(self, project, shot, stages, original):
        """Use the stricter route only when the storyboard binds an actual form pair."""
        assets = [self.asset(project, aid) for aid in shot.asset_ids]
        forms = [a for a in assets if a.approved and a.kind == "character" and a.form
                 and a.reference.get("file")]
        pairs = [(a, b) for a in forms for b in forms if a.form.stage == "start"
                 and b.form.stage in {"target", "interrupted"} and a.form.identity == b.form.identity]
        scene = next((a for a in assets if a.approved and a.kind == "scene" and a.reference.get("file")), None)
        if len(pairs) != 1 or not scene:
            return None
        start, end = pairs[0]
        return {"start_asset": start.id, "end_asset": end.id, "scene_asset": scene.id,
                "stages": [f"{stage['form']} | {stage['background']}" for stage in stages],
                "opening": shot.start_state or start.form.silhouette,
                "ending": shot.end_state or end.form.silhouette,
                "original": original, "preserve_endpoints": True}

    async def execute_planned_montages(self, project, job):
        remake = project.video_remake
        episode = self.episode(project, remake["episode_numbers"][0])
        shots = {shot.id: shot for shot in episode.shots}
        failures = []
        for shot_id, plan in remake["phase_plans"].items():
            shot = shots[shot_id]
            if shot.clip.get("montage", {}).get("rapid"):
                continue
            try:
                clip = await self.execute_phase_montage(project, shot, job, plan)
            except InterruptedError:
                raise
            except Exception as error:
                message = self.failure_message(project, error, stage="phase_montage", shot_id=shot.id)
                if isinstance(error, PhaseMontageMismatch):
                    message = str(error)
                failures.append(f"镜头 {shot.order}：{message}")
                await run_io(self.checkpoint, job, failures[-1])
                continue
            shot.clip, shot.remote = clip, {}
            shot.beat = f"{len(plan['stages'])} 个中间形态的时间压缩快切"
            shot.visual = "\n".join([f"初态：{plan['opening']}", *(
                f"{i}. {line}" for i, line in enumerate(plan["stages"], 1)), f"终态：{plan['ending']}"])
            shot.camera = "同机位全身匹配快切，连续缩短每段留时；末尾看清已确认的终态。"
            await run_io(self.save, project)
        if failures:
            raise ValueError("；".join(failures))

    async def execute_phase_montage(self, project, shot, job, plan):
        """Create one image for each ordered silhouette and check the sequence before cutting."""
        stages = validate_montage(plan["stages"])
        timing = montage_frames(shot.duration, len(stages), rapid=True)
        original = plan.get("original")
        preserve_endpoints = plan.get("preserve_endpoints", False)
        original_path = await self.media.path_async(original) if original else None
        if original_path and (not original_path.is_file()
                              or await self.media.duration(original_path) + .06 < shot.duration):
            raise ValueError("未找到可用原片，尚未提交阶段图片生成")
        if preserve_endpoints and not original_path:
            raise ValueError("保留首尾画幅需要可用原片")
        (model, spec), _ = self.montage_model(project, shot)
        assets = {aid: self.asset(project, aid) for aid in shot.asset_ids}
        start, end, scene = [assets[plan[key]] for key in ("start_asset", "end_asset", "scene_asset")]
        if start.id == end.id or start.kind != "character" or end.kind != "character" or scene.kind != "scene":
            raise ValueError("快切需要分别绑定初态、终态与共同场景")
        if any(not asset.approved or not asset.reference.get("file") for asset in (start, end, scene)):
            raise ValueError("快切需要确认后的首尾和场景参考图")
        phases = [
            {"form": plan["opening"], "background": stages[0]["background"]},
            *stages,
            {"form": plan["ending"], "background": stages[-1]["background"]},
        ]
        if project.brief.native_audio and not original:
            raise ValueError("使用原声的镜头需要可保留声音的原片")
        model_id, review_spec = self.settings.choose("text", project.brief)
        if self.settings.mode != "mock" and not review_spec.supports_vision:
            raise ValueError("阶段快切需要支持看图的复核模型")
        inputs = {}
        if self.settings.mode != "mock":
            for asset in (start, end, scene):
                images = await self.storyboard_reference_image_input(asset.reference, spec)
                if not images:
                    raise ValueError(f"无法读取参考图：{asset.name}")
                inputs[asset.id] = images[0]
        fingerprint = hashlib.sha256(json.dumps(
            [2, plan, model, project.brief.style, project.brief.ratio, project.brief.image_size,
             [a.reference.get("sha256") or a.reference["file"] for a in (start, end, scene)]],
            sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        work = project.video_remake.setdefault("phase_work", {}).setdefault(shot.id, {}).setdefault(fingerprint, {})
        lock, slots = asyncio.Lock(), asyncio.Semaphore(self.settings.max_inflight_images)
        records = work.setdefault("images", {})

        async def create(index, repair=""):
            phase = phases[index]
            last = len(phases) - 1
            # Early body states get the initial form only. The terminal reference must not
            # override anatomy specified for the early and middle stages.
            identity = start if index < (last + 1) // 2 else end
            refs = [inputs[a.id] for a in (identity, scene) if a.id in inputs][:spec.max_reference_images]
            guide = (plan.get("guides") or {}).get(str(index))
            if guide and self.settings.mode != "mock":
                pose = await self.storyboard_reference_image_input(guide, spec)
                if not pose:
                    raise ValueError(f"无法读取第 {index} 阶段轮廓")
                refs = (pose if 1 < index < last - 1 else [*pose, inputs[identity.id]])[:spec.max_reference_images]
            record = records.setdefault(f"{index}:{int(bool(repair))}", {})
            if preserve_endpoints and index in (0, last):
                if not record.get("file"):
                    path = self.media.new(".jpg")
                    try:
                        second = timing[0] / 60 if index == 0 else (sum(timing) - timing[-1] / 2) / 30
                        await self.media.run("-ss", second, "-i", original_path, "-frames:v", 1, "-q:v", 2, path)
                        async with lock:
                            record.update(await run_io(self.media.artifact, path))
                            await run_io(self.save, project)
                    except BaseException:
                        path.unlink(missing_ok=True)
                        raise
                return record["file"]
            instruction = (
                f"画一张竖幅电影静帧。主体是{start.name.split('·')[0]}的第 {index}/{last} 个形态。"
                f"绝对优先逐项落实这帧的解剖和全身轮廓：{phase['form']}。"
                + ("第一张是严格的主体轮廓控制图：照轮廓重建全身，保留每个承重点、地面高度和躯干斜度，"
                   "把示意图转成真实皮肤与身体，不把剪影画进画面。"
                   + ("第二张只提供材质与种族身份，绝不继承其姿势。" if len(refs) > 1 else "")
                   if guide else "第一张参考只约束物种身份与可辨特征，禁止照抄与本阶段冲突的站姿、肢体数量和体型。"
                   + ("第二张参考只提供空间材质，移除窗框，禁止照抄其时代、光线和地貌状态。" if len(refs) > 1 else ""))
                + f"这一时代的背景：{phase['background']}。"
                "严格保持机位轴线、主体尺寸和头朝方向：平视偏侧的四分之三全身中远景，向画面右侧，"
                "居中且全身只占画面高度约六成，从头顶到脚和尾尖都入画，足部落地、轮廓与背景清楚分离。"
                "一帧只拍一个主体和一个时刻，无边框野外，严禁重复轮廓、分屏、拼图、文字或雾光遮住身体。"
                f"风格：{project.brief.style[:260]}。"
                + (f"纠正上一版：{repair[:320]}。" if repair else ""))
            async with slots:
                if await run_io(lambda: self.storage.get("jobs", job["id"])["cancel_requested"]):
                    raise InterruptedError("用户取消；已完成的阶段图已保留")
                purpose = f"phase_montage:{shot.id}:{index}"
                try:
                    await self.image(project, record, instruction, purpose, references=refs, state_lock=lock)
                except Exception:
                    if record.get("error", {}).get("kind") != "content_rejected":
                        raise
                    # A confirmed rejection permits a different, fully covered costume
                    # design. An unknown supplier receipt never enters this branch.
                    record = records.setdefault(f"{index}:{int(bool(repair))}:covered", {})
                    revised = instruction + (
                        "改用自然完整皮毛或不透明且宽松的全身岩层样盔甲，胸腹和腰胯全覆盖，"
                        "自然站姿，无裸露的人类外观；本阶段需要的肢体、承重点和头部轮廓保持原样。")
                    await self.image(project, record, revised, purpose + ":covered",
                                     references=refs, state_lock=lock)
                if record.get("mock") and not record.get("file"):
                    image = self.media.new(".png")
                    await self.media.run("-f", "lavfi", "-i", f"color=c=0x{index*19+11:02x}9070:s=144x256",
                                         "-frames:v", 1, "-threads", 1, image)
                    async with lock:
                        record.update(await run_io(self.media.artifact, image))
                        await run_io(self.save, project)
            return record["file"]

        async def generate(indices, repairs):
            results = await asyncio.gather(*(create(i, repairs.get(i, "")) for i in indices), return_exceptions=True)
            for index, result in zip(indices, results, strict=True):
                if isinstance(result, (InterruptedError, asyncio.CancelledError)):
                    raise result
                if isinstance(result, Exception):
                    detail = self.failure_message(project, result, stage="phase_montage_image", shot_id=shot.id)
                    raise ValueError(f"第 {index} 个形态未就绪：{detail}") from result
            return results

        async def review(files):
            paths = [await self.media.path_async(file) for file in files]
            def content_hashes():
                seen = set()
                for path in paths:
                    with path.open("rb") as stream:
                        seen.add(hashlib.file_digest(stream, "sha256").hexdigest())
                return seen
            if len(await run_io(content_hashes)) != len(phases):
                raise ValueError("快切序列含重复画面")
            if self.settings.mode == "mock":
                return PhaseReview(phases=[PhaseCheck(index=i, status="pass", evidence="离线模拟")
                                           for i in range(len(phases))])
            contact = await phase_contact_sheet(self.media, paths)
            image = "data:image/jpeg;base64," + base64.b64encode(contact).decode("ascii")
            observation_prompt = (
                f"这是一张含 {len(phases)} 张实际剧照的接触表。只观察，未知故事和预期。"
                "按从左到右、从上到下编号，从 0 开始。输出 observations 数组。"
                "每格给 index、support（肉眼可数触地点和腾空肢体）、silhouette（躯干斜度、全身比例）、"
                "anatomy（看得见的头部、肢体和附肢特征）。看不清就写看不清，禁止补全被挡住的结构。"
                "区分背景变化和主体骨架变化。只描述照片里的事实。"
            )
            observations = await self.text(project, observation_prompt, PhaseObservations,
                {"observations": [{"index": i, "support": "mock", "silhouette": "mock", "anatomy": "mock"}
                                  for i in range(len(phases))]}, model_code=model_id, images=[image])
            if [row.index for row in observations.observations] != list(range(len(phases))):
                raise ValueError("阶段观察未逐一覆盖全部图片")
            prompt = (
                "检查接触表中的实际画面，按从左到右、从上到下读取，左上开始编号 0。"
                "对每帧输出 index/status/evidence/repair，status 只用 pass 或 issue。"
                "比较当前帧与前一帧的主体可见结构，重点看支点、肢体数量和比例、头躯轮廓以及该阶段指定器官。"
                "背景换色或景别变化不能代替主体演进。计划明确要求过渡支点时，允许真实的承重变化；"
                "首个和最后一个中间阶段允许靠近首尾造型，但仍须看清计划要求的区别。"
                "初态与终态必须正确，中间帧不能提前跳终态或退回初态。检查主体完整入画，场景轴线和方向一致。"
                "判定的重点是本阶段最重要的可见形态以及与相邻阶段的差别，不因仅缺少次要的皮纹、光色或景物细节判失败。"
                "判 issue 时用具体可见证据，从首要偏差推导如何重画这帧。"
                "相邻两帧看起来相同且当前帧符合计划时，将错误归给实际未做到的那帧。"
                "必须将独立观察与计划逐项对照。若独立观察与计划矛盾或关键部位看不清，不得将计划当证据，判 issue。"
                f"\n独立观察：{observations.model_dump_json()}"
                f"\n计划：{json.dumps(phases, ensure_ascii=False)}"
            )
            result = await self.text(project, prompt, PhaseReview, {"phases": [
                {"index": i, "status": "pass", "evidence": "mock"} for i in range(len(phases))]},
                model_code=model_id, images=[image])
            if [row.index for row in result.phases] != list(range(len(phases))):
                raise ValueError("阶段画面复核未逐一覆盖全部图片")
            return result

        await run_io(self.checkpoint, job, f"镜头 {shot.order}：独立生成 {len(stages)} 张中间形态和首尾画面")
        indices = list(range(len(phases)))
        files = await generate(indices, {})
        result = await review(files)
        fixes = {row.index: row.repair or row.evidence for row in result.phases if row.status == "issue"
                 and (not preserve_endpoints or 0 < row.index < len(phases) - 1)}
        if fixes:
            work["repairs"] = {str(i): fix for i, fix in fixes.items()}
            await run_io(self.save, project)
            await run_io(self.checkpoint, job, f"镜头 {shot.order}：重画 {len(fixes)} 张未达标的形态")
            for index, file in zip(fixes, await generate(list(fixes), fixes), strict=True):
                files[index] = file
            result = await review(files)
        problems = [f"{row.index}: {row.evidence}" for row in result.phases if row.status == "issue"]
        if problems:
            raise PhaseMontageMismatch("主体阶段仍有偏差：" + "；".join(problems))
        await run_io(self.checkpoint, job, f"镜头 {shot.order}：视觉复核通过，按时间压缩硬切")
        clip = await render_montage(self.media, original, files[1:-1], shot.duration, project.brief.ratio,
                                    project.brief.resolution, rapid=True, motion=plan.get("motion", "alternate"),
                                    endpoints=None if preserve_endpoints else (files[0], files[-1]))
        clip["montage"].update(stages=stages, frames=timing, phase_files=files,
                               phase_review=result.model_dump(), rapid=True)
        return clip

    async def plan_montage(self, id, number, shot_id, direction):
        if wants_continuous_motion(direction):
            raise ValueError("当前要求连续变化，请用动态视频重做，静图分段蒙太奇不能呈现中间动作")
        project = await run_io(self.project, id)
        await run_io(self.editable, project)
        if project.mode != self.settings.mode:
            raise ValueError("项目运行模式不同，不能混用测试与真实素材")
        episode = self.episode(project, number)
        shot = next((s for s in episode.shots if s.id == shot_id), None)
        if not shot or not shot.clip.get("file"):
            raise ValueError("重做适用于已保存的视频片段；未完成镜头请使用生成或重试")
        self.montage_model(project, shot)
        allowed = montage_stage_counts(
            shot.duration, rapid=bool(self.verified_montage_plan(project, shot, [], shot.clip["file"])))
        required = explicit_montage_count(direction)
        if required is not None:
            allowed = [n for n in allowed if n == required]
        if not allowed:
            raise ValueError("镜头太短，无法清楚呈现所有蒙太奇阶段")
        data = {
            "episode": episode.script.synopsis[:1600], "duration": shot.duration,
            "shot": shot.model_dump(include={"beat", "visual", "camera", "start_state", "end_state", "narration", "continuity"}),
            "references": [self.asset(project, aid).model_dump(
                include={"name", "kind", "description", "form", "invariants", "visual_prompt"})
                           for aid in shot.asset_ids],
            "previous_direction": (project.video_remake.get("selection", {}).get("visual_direction", "")
                                   if shot.id in project.video_remake.get("shot_ids", ()) else ""),
            "requested_change": direction,
        }
        prompt = (
            f"为已有镜头制定分段硬切的中间阶段。阶段数从 {allowed} 中选；尊重要求中的具体数量，"
            "没指定时沿用分镜可辨认的阶段数，否则选择 5 段或时长允许的最接近数量。"
            "用户最新要求优先，上次要求只作为延续未改动细节的参考。"
            "沿用已确认的角色身份、起始与终止状态及场景，原片的起幅和收幅无需另写。"
            "每段是一张可独立生成的单帧画面：form 写全身姿态、轮廓、肢体比例及可见动作，"
            "background 写同一空间里可观察到的时间变化。相邻段的两个字段都必须有不同的具体画面。"
            "不要写分屏、拼贴、镜头说明或多个时刻；字段内不要使用竖线。"
            "以镜头为单位规划，勿引入其他角色或另编剧情。\n" + json.dumps(data, ensure_ascii=False)
        )
        count = min(allowed, key=lambda value: abs(value - 5))
        mock = {"stages": [{"form": f"{shot.beat[:75]}：离线测试形态 {i}",
                            "background": f"沿用参考场景，离线测试背景 {i}"} for i in range(1, count + 1)]}
        plan = await self.text(project, prompt, MontagePlan, mock)
        if len(plan.stages) not in allowed:
            raise ValueError("返回的阶段数未符合镜头时长或指定数量")
        montage_frames(shot.duration, len(plan.stages))
        return {"stages": plan.lines()}

    def montage_model(self, project, shot):
        if any(line.source == "native" and line.delivery == "on_screen" for line in shot.speech_plan or []):
            raise ValueError("带画内对白的镜头不能使用阶段图片蒙太奇，以免破坏口型")
        if project.brief.native_audio and shot.speech_plan is None and shot.narration.strip():
            raise ValueError("请先明确本镜声音方案，再使用阶段图片蒙太奇")
        assets = [self.asset(project, aid) for aid in shot.asset_ids]
        references = [asset.reference for asset in assets
                      if asset.approved and asset.kind == "character" and asset.reference.get("file")]
        if not references:
            raise ValueError("蒙太奇需要本镜已确认的主体参考图")
        model, spec = self.settings.choose("image", project.brief)
        if spec.provider != "seedream" or not spec.max_reference_images:
            raise ValueError("蒙太奇需要支持参考图的 Seedream 图片模型")
        return (model, spec), references[:min(spec.max_reference_images, 2)]

    async def execute_montage(self, project, job):
        remake = project.video_remake
        episode = self.episode(project, remake["episode_numbers"][0])
        shot = next(s for s in episode.shots if s.id == remake["shot_ids"][0])
        if shot.clip.get("file"):
            return
        original = remake.get("montage_source") or remake["comparison_clip"]["file"]
        stages = remake_montage(remake)
        (model, spec), references = self.montage_model(project, shot)
        if model != remake["montage_image_model"]:
            raise ValueError("蒙太奇图片模型已改变，请恢复原选择后继续")
        phase_plan = self.verified_montage_plan(project, shot, stages, original)
        if phase_plan:
            phase_plan["motion"] = remake.get("auto_plan", {}).get("montage_motion", "alternate")
            remake.setdefault("phase_plans", {shot.id: phase_plan})
            await run_io(self.save, project)
            await self.execute_planned_montages(project, job)
            return
        timing = montage_frames(shot.duration, len(stages))
        original_path = await self.media.path_async(original)
        if not original_path.is_file() or await self.media.duration(original_path) + .06 < shot.duration:
            raise ValueError("原片不可用，尚未提交阶段图片生成")
        inputs = []
        if self.settings.mode != "mock":
            for reference in references:
                inputs.extend(await self.storyboard_reference_image_input(reference, spec) or [])
            if len(inputs) != len(references):
                raise ValueError("有主体参考图无法读取，尚未提交阶段图片生成")
        records = remake.setdefault("montage_images", {})
        files, fingerprints = [], set()
        direction = remake["selection"].get("visual_direction", "")
        motion = remake.get("auto_plan", {}).get("montage_motion", "alternate")
        for index, stage in enumerate(stages, 1):
            await run_io(self.checkpoint, job, f"镜头 {shot.order} 蒙太奇 · 第 {index}/{len(stages)} 个形态")
            record = records.setdefault(str(index), {})
            prompt = (
                f"单帧电影画面，同一参考主体的第{index}个阶段。主体全身轮廓：{stage['form']}。"
                f"本帧背景：{stage['background']}。保留主体可辨身份，落实本阶段的四肢及头身比例，"
                "角色运动方向与场景轴线一致。完整轮廓入画，四边留至少12%运镜空间，"
                "分辨近中远景。画面只出现本阶段，禁止分屏、拼图、文字和以光效遮挡轮廓。"
                f"全镜风格：{project.brief.style}。用户本次画面要求：{direction}。")
            try:
                await self.image(project, record, prompt, f"montage:{shot.id}:{index}", references=inputs)
                if record.get("mock") and not record.get("file"):
                    mock = self.media.new(".png")
                    color = f"0x{index * 17:02x}{250 - index * 15:02x}54"
                    await self.media.run("-f", "lavfi", "-i", f"color=c={color}:s=256x256",
                                         "-frames:v", 1, "-threads", 1, mock)
                    record.update(await run_io(self.media.artifact, mock))
                    await run_io(self.save, project)
                path = await self.media.path_async(record["file"])
                # Normalize pixels so duplicated frames with different encodings are still detected.
                digest = self.media.new(".hash")
                try:
                    await self.media.run("-i", path, "-vf", "scale=96:96,format=rgb24",
                                         "-frames:v", 1, "-f", "hash", "-hash", "sha256", digest)
                    fingerprint = await run_io(digest.read_text)
                finally:
                    digest.unlink(missing_ok=True)
                if fingerprint in fingerprints:
                    raise ValueError("阶段图片重复")
                fingerprints.add(fingerprint)
                files.append(record["file"])
            except (ValueError, OSError, KeyError) as error:
                raise ValueError(f"蒙太奇第 {index} 阶段未就绪：{error}") from error
        await run_io(self.checkpoint, job, f"按时间表硬切合成 {len(stages)} 个中间形态，保留原片声音")
        shot.clip = await render_montage(self.media, original, files, shot.duration,
                                         project.brief.ratio, project.brief.resolution, motion=motion)
        shot.clip["montage"].update(stages=stages, frames=timing)
        await run_io(self.save, project)
        await run_io(self.checkpoint, job, "蒙太奇候选已保存，可对照原片后采用")
