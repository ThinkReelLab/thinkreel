# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Ground reference intent, checkpoint planning, then compile for each image model."""
import base64
import hashlib
import json
from copy import deepcopy

from pydantic import Field

from app.domain.asset_visuals import variant_master_source
from app.domain.frame import (EditLocalization, Frame, FrameCapacity, compile_frame, compile_reference_edit,
                              compile_variant, frame_issues, normalize_frame_metadata, physical_details,
                              revision_clause, expression_issues)
from app.domain.errors import Pending, TextSubmissionUnconfirmed
from app.domain.values import Schema
from app.model.providers.text_output import TextOutputError
from app.prompt import production as prompts
from app.server.service.async_io import run_io
from app.storage.errors import Conflict


LEGACY_COURT = "球场必须符合用户指定的运动类型；篮球场保留篮筐、篮球边线与木地板。"
REVISION_FOCUS_RULE = "为本次修改填写 revision_focus"
REVISION_RENDER_RULE = "另填仅供绘图的 render_subject"
LOCAL_EDIT_UNAVAILABLE = "局部重绘未能可靠定位修改区域，尚未提交新图。请在参考素材区缩小修改范围，或导入已修正的图片。"


class ReferencePlan(Schema):
    frames: list[Frame] = Field(min_length=1, max_length=50)


def contaminated_reference(project, asset):
    """Only replace known legacy outputs before any downstream shot work."""
    intent = project.brief.source + project.brief.requirements + asset.visual_prompt + asset.invariants
    return (not asset.approved and not any(e.shots for e in project.episodes)
            and asset.reference.get("status") == "ready"
            and LEGACY_COURT in asset.reference.get("prompt", "")
            and not any(word in intent.casefold() for word in ("篮球", "basketball"))
            and all(v.get("status") == "ready" or
                    not any(v.get(key) for key in ("status", "url", "file", "prompt"))
                    for v in asset.variants))


def variant_labels(kind, english=False, *, form=False):
    if form:
        return (["Front full-body", "Three-quarter full-body", "Side full-body", "Backlit full-body",
                 "Elevated full-body", "Opposite three-quarter full-body", "Low-angle full-body", "Eye-level full-body"] if english else
                ["正面全身", "侧前全身", "侧面全身", "逆光全身", "高位全身", "另一侧前全身", "低位全身", "平视全身"])
    labels = {
        "character": (["Front close-up", "Side medium shot", "Full-body wide shot", "Backlit silhouette",
                       "Elevated portrait", "Opposite three-quarter", "Ground-level portrait", "Facial detail"],
                      ["近景正面", "中景侧面", "远景全身", "逆光轮廓", "高位肖像", "另一侧前方", "贴地肖像", "面部特写"]),
        "scene": (["Spatial wide shot", "Low-angle view", "Foreground depth", "Structural detail",
                   "Overhead layout", "Reverse view", "Edge view", "Ground texture"],
                  ["空间全景", "低机位仰视", "前景纵深", "结构细节", "俯视格局", "反向取景", "空间边缘", "地面纹理"]),
        "theme": (["Scale composition", "Material and light", "Spatial depth", "Silhouette composition",
                   "Overhead composition", "Ground perspective", "Theme in context", "Negative space"],
                  ["尺度构图", "材质与主光", "空间纵深", "轮廓构图", "俯视构图", "贴地透视", "主题与环境", "留白构图"]),
        "metaphor": (["Object and surroundings", "Scale relation", "Material detail", "Light and shadow",
                      "Overhead geometry", "Low-angle outline", "Part and whole", "Isolated object"],
                     ["物体与环境", "尺度关系", "材质细节", "光影关系", "俯视几何", "低位轮廓", "局部与整体", "独立物体"]),
    }
    return labels[kind][0 if english else 1]


def variant_direction(kind, index, image_identity=False):
    directions = {
        "character": ("相机移到主体正前方并靠近，头脸成为主体，裁去大部分躯体",
                      "相机绕至主体侧方，以中景拍摄侧面轮廓和姿态",
                      "相机后撤到远景，完整呈现主体全身及周围环境",
                      "相机移至主光对侧，表现逆光轮廓并用环境反光保留眉眼和口鼻细节",
                      "相机抬到头部上方斜向俯拍，以头肩和上方可见结构为主",
                      "相机移到另一侧的斜前方，以中景表现脸部及肩颈轮廓",
                      "相机贴近主体脚下的地面仰拍，突出主体与地面的高度关系",
                      "相机靠近面部，以特写清楚呈现已有面部特征"),
        "scene": ("相机后撤，以广角展示地点的完整格局及地标之间的关系",
                  "相机降到接近地面的位置向上仰拍，用透视和遮挡凸显地标高度",
                  "相机移到已有前景物旁，以近处遮挡与远处地标形成纵深",
                  "相机靠近现有地标的结构节点，让结构细节占据画面主体",
                  "相机提高后向下俯拍，展示地面的平面格局和已有物体的间距",
                  "相机移至场地相对的一端，沿反方向看向原地标",
                  "相机移至地点边缘向内侧斜看，把地点边界与内部空间的关系纳入画面",
                  "相机靠近地面，取样已有地表纹理与相邻物体的接触处"),
        "theme": ("相机后撤，用远景突出主题主体与环境的大小对比",
                  "相机靠近主题细节，取能看清材质表面与现有光源落点的方向",
                  "相机横移，用主题主体和已有地标的遮挡与层次表现纵深",
                  "相机移至亮背景一侧的对面，以清晰的边缘剪影突出主题轮廓",
                  "相机从上方斜向下看，用已存在形体的几何关系组织画面",
                  "相机沿地表向主题主体仰拍，突出近处地面和主体之间的透视",
                  "相机从主题主体外侧以中景取景，展示主体与最直接相关的环境细节",
                  "相机横移，使主体位于一侧，利用地点内原有的空旷区域形成留白"),
        "metaphor": ("相机后撤至环境中景，同时展现隐喻物体和它所处的环境",
                     "改变机位，用同场既有物体作尺度参照，突出隐喻物体的体量",
                     "相机靠近隐喻物体，用特写呈现表面材质和结构纹理",
                     "相机移至斜侧方向，同时展示隐喻物体的受光面和它的投影",
                     "相机从上方俯拍，呈现物体原有的平面形状与几何结构",
                     "相机降至物体下方仰拍，突出物体和既有背景之间的轮廓边界",
                     "相机从斜上方取中近景，展示物体上有叙事含义的现有局部及其在整体中的位置",
                     "相机将物体单独取入近景，仅在边缘留出少量同一地点的环境"),
    }
    continuity = "保留同一主体、地点、姿态和时刻，按新机位决定哪些细节入镜。"
    source = "参考图仅用于识别主体外观，不沿用原图景别、角度或画面位置。" if image_identity else ""
    return directions[kind][index] + "。" + continuity + source


def variant_uses_image(kind, spec, contract=None):
    return (not (contract or {}).get("variant_brief") and kind == "character"
            and spec.provider in {"seedream", "minimax-image"} and bool(spec.max_reference_images))


def variant_uses_master(asset, spec, contract=None):
    return variant_uses_image(asset.kind, spec, contract) and variant_identity_master(asset, contract)


def variant_identity_master(asset, contract=None):
    if asset.kind != "character" or (contract or {}).get("variant_brief"):
        return False
    master = asset.reference
    if (master.get("status") != "ready" or not (master.get("file") or master.get("url") or master.get("mock"))
            or asset.preparation.get("appearance_override")):
        return False
    review = (master.get("visual_review") or {}).get("status")
    # An explicitly confirmed master is the design source for alternate camera views.
    if asset.approved:
        return True
    if review == "review":
        return False
    if not asset.form:
        return True
    return (master.get("reference_contract", {}).get("form") == effective_form(
                asset, master.get("reference_contract", {}).get("frame"))
            and review == "sampled")


MASTER_IDENTITY_LOCK = 2


def compile_master_variant(direction, limit, *, identity_lock=False):
    identity_details = ""
    if identity_lock == MASTER_IDENTITY_LOCK:
        identity_details = ("逐项复制主图可见的头骨轮廓、眉眼、鼻口与下颌。头顶、太阳穴和鼻梁上凸起的角、尖棱或冠缘，"
                            "原有几个就保留几个，保持原来的位置、长短、厚薄和走向；脸部骨相、鳞甲分布和头身比例保持不变。"
                            "保留主图同一张脸及已有光影中的可见细节，禁止按物种常见外形补画、替换或拉长五官。")
    elif identity_lock:
        # Keep persisted prompt contracts reproducible when resuming older jobs.
        identity_details = ("按主图逐项固定头部外轮廓及毛发边界、眉骨与眼窝、鼻梁与口鼻的宽度和前突、"
                            "嘴线与下颌轮廓；只按新视角改变投影。可见的脸应清晰可比，禁止按物种或风格重新设计五官。")
    prompt = ("输入图是角色与场景的唯一视觉依据。保持同一角色的脸部骨相、体型比例、肤质、颜色及现有标志，"
              "保持同一地点、姿态和时刻，不新增或重新设计身体结构。"
              + identity_details
              + "只换机位和取景："
              + direction + "输出一张连续画面。")
    if len(prompt) > limit:
        raise FrameCapacity("变体取景提示超出图片模型限制")
    return prompt


def reference_revision_feedback(asset):
    reference = asset.reference
    return (reference.get("reference_contract", {}).get("revision_feedback")
            or reference.get("revision_feedback") or ("" if reference.get("imported") else asset.feedback)).strip()


def effective_form(asset, frame_data):
    if asset.form:
        return {**asset.form.model_dump(),
                "silhouette": (frame_data or {}).get("revised_silhouette") or asset.form.silhouette}
    return {}


def variant_image_prompt(asset, index, spec, *, frame_data=None, fallback_frame=None, variant_brief="", variant_feedback=""):
    explicit_frame = frame_data is not None
    imported = asset.reference.get("imported")
    frame_data = (frame_data or (asset.reference.get("reference_contract") or {}).get("frame")
                  or (not imported and asset.preparation.get("reference_frame", {}).get("frame"))
                  or fallback_frame)
    form = effective_form(asset, frame_data)
    revision = (frame_data or {}).get("appearance_revision")
    override = asset.preparation.get("appearance_override")
    feedback = override or (reference_revision_feedback(asset) if revision is None else revision)
    if variant_brief:
        # A different physical state is independent of the master image and its compiled description.
        # The caller supplies identity, environment and the new state together.
        if expression_issues(variant_brief):
            raise ValueError("单张变体只接受一个时刻的画面描述")
        phase = "。必须保留这一阶段的可见轮廓：" + form["silhouette"] if form else ""
        inherited = (("。沿用同一素材在此阶段的设定，除非本变体明确修改：" + feedback)
                     if feedback and (override or revision is not None) else "")
        prompt = variant_brief.rstrip("。.") + inherited + phase + "。单帧、单一时刻、连续空间；无拼贴、文字、水印。"
        if len(prompt) > spec.max_prompt_chars:
            raise FrameCapacity("单张画面要求超出图片模型限制，请精简描述")
        return prompt, {"variant_brief": variant_brief, "revision_feedback": variant_brief,
                        **({"appearance_revision": feedback} if inherited else {}),
                        **({"form": form} if form else {})}
    # An explicit planning frame is a text fallback being checked before any new master exists.
    use_master = variant_uses_master(asset, spec) and not explicit_frame
    direction = variant_direction(asset.kind, index, use_master)
    if form:
        angles = ("正前方", "侧前方", "侧面", "逆光侧前方", "斜上方", "另一侧前方", "低位", "平视侧前方")
        direction = f"相机移至{angles[index]}，保留整身、承重点与阶段特征，头面清晰可辨，保持同一时刻及空间关系。"
        if use_master:
            direction += "优先保留脸部可比角度；若机位要求会使关键轮廓不可辨，只做轻微偏移。角色保持原姿态，不要转头迎镜。"
    if variant_feedback:
        direction += "。在保留主图身份和当前形态的前提下，落实本次要求：" + variant_feedback.strip() + "。"
    contract = {"variation": direction, "variant_framing": True,
                **({"variant_feedback": variant_feedback} if variant_feedback else {}),
                **({"form": form} if form else {}),
                **({"revision_feedback": feedback} if feedback else {})}
    if use_master:
        return compile_master_variant(direction, spec.max_prompt_chars, identity_lock=MASTER_IDENTITY_LOCK), {
            **contract, "variant_master": variant_master_source(asset.reference),
            "variant_identity_lock": MASTER_IDENTITY_LOCK,
            **({"frame": frame_data} if frame_data else {})}
    if frame_data:
        frame = Frame.model_validate(frame_data)
        prompt, omitted = compile_variant(frame, spec.max_prompt_chars, direction, revision_feedback=feedback,
                                          silhouette=form.get("silhouette", ""))
        return prompt, {**contract, "frame": frame.model_dump(exclude_none=True), "omitted_optional_fields": omitted}
    # Imported and pre-contract references have no Frame; use their own source descriptions.
    details = "。".join(filter(None, (physical_details(x) for x in
                      (asset.name, asset.description, asset.visual_prompt, asset.invariants))))
    prompt = revision_clause(feedback) + direction + details + "。单帧、单一时刻、连续空间；无拼贴、文字、水印。"
    if len(prompt) > spec.max_prompt_chars:
        raise FrameCapacity("变体的主体与固定特征超出图片模型限制，请选择支持更长提示词的图片模型")
    return prompt, contract


def validate_variant_capacity(project, asset, frame, spec, slots=None):
    for index in (range(project.brief.variants_per_asset) if slots is None else slots.get(asset.id, ())):
        variant_image_prompt(asset, index, spec, frame_data=frame.model_dump())


def compile_asset_frame(asset, frame, limit, variation="", *, feedback=""):
    return compile_frame(frame, limit, variation, revision_feedback=feedback,
                         silhouette=asset.form.silhouette if asset.form else "")


def preceding_reference(asset):
    history = asset.preparation.get("reference_history") or []
    return history[-1].get("reference", {}) if history else {}


def last_reference_findings(asset):
    """Use only visible findings on this asset's preceding version."""
    previous = preceding_reference(asset)
    review = previous.get("visual_review") or {}
    return [{"observed": check.get("evidence", "")[:500], "suggested_change": check.get("fix", "")[:300]}
            for check in review.get("checks", [])
            if check.get("status") == "issue"][:3]


def reference_context(project):
    selected = next((c for c in project.candidates if c.id == project.selected_script), None)
    scripts = ([e.script.model_dump() for e in project.episodes]
               or ([e.model_dump() for e in selected.episodes] if selected else []))
    return {"project": json.loads(prompts.context(project)), "source": project.brief.source, "script": scripts}


def frame_sources(project, asset, script=""):
    context = reference_context(project)
    # Scene frames can legitimately cite characters and props from the same project.
    # Keep asset boundaries: a quote cannot be assembled from two unrelated records.
    owners = [asset, *[other for other in project.assets if other.id != asset.id]]

    def asset_source(owner):
        fields = [owner.name, owner.description, owner.visual_prompt, owner.invariants, owner.feedback]
        # The planner sees the structured appearance alongside the free-text fields.
        # A verbatim quote from it is equally valid evidence.
        if owner.form:
            fields.extend((owner.form.identity, owner.form.silhouette))
        if prior := owner.preparation.get("reference_revision_input"):
            fields.append(prior)
        return "\n".join(fields)

    return {
        "asset": "\n\n".join(asset_source(owner) for owner in owners),
        "project": "\n".join((project.brief.title, project.brief.source,
                              project.brief.requirements, project.brief.style)),
        "script": "\n".join([script, *[e["script"] for e in context["script"]]]),
    }


def fresh_record(record):
    return not any(record.get(key) for key in ("status", "url", "file", "prompt"))


def frame_anchor_candidates(project):
    """Use explicit entity names; discard scene timing labels, not identity details."""
    def names(assets):
        return sorted({a.name.split("·", 1)[0].strip() for a in assets}, key=lambda value: (-len(value), value))

    return {"subject": names(project.assets),
            "setting": names(a for a in project.assets if a.kind == "scene")}


def planning_task(project, batch, limit, *, issues=None, current=None):
    """Separate the requested output inventory from the script's scene inventory."""
    task = prompts.render("production/reference_plan.md",
                          request=json.dumps(reference_context(project), ensure_ascii=False),
                          assets=json.dumps([i[1] for i in batch], ensure_ascii=False), limit=limit)
    task += "\n校验引用时使用以下原文 sources（asset 包含本项目人物、场景、道具等全部素材）：\n"
    task += json.dumps(frame_sources(project, batch[0][0]), ensure_ascii=False)
    task += "\n原文中的实体名称候选（须同时存在于对应画面字段）：\n"
    task += json.dumps(frame_anchor_candidates(project), ensure_ascii=False)
    task += "\n引文只复制连续原句；镜号和时间范围不属于引文，不要加在摘录前。"
    if any("visual_revision_input" in i[1] for i in batch):
        task += (
            "\n仅对含 visual_revision_input 的素材填写 appearance_revision（最多600字符）："
            "用新的肯定式描述汇总仍适用于其他镜头和变体的主体身份、阶段外形、固定物件或空间特征。"
            "优先把最新修改落实到 subject/setting/state 和 must_keep，替换冲突的旧结构，"
            "并保留 visual_revision_input 中没有被改掉的视觉设定。"
            "若用户只改取景、临时姿态或本图光线，只更新本帧；没有可继承变化时返回空字符串。"
            "不要把机位、景别、画面摆位、时序或旧图缺陷写进 appearance_revision。"
            "用户明确修订阶段轮廓时，最新设定优先于旧 form.silhouette 中冲突的部分；阶段与身份归属保留。"
            "其余素材省略 appearance_revision。")
    if edited := {a.id: last_reference_findings(a) for a, content, *_ in batch
                  if content.get("feedback") and "visual_revision_input" in content}:
        task += (
            f"\n对有 feedback 且有 visual_revision_input 的素材，{REVISION_FOCUS_RULE}："
            "一句正向、具体、可见的最终画面结果，说明要改变的位置、形状或关系，以及必要的保留边界。"
            "例如修改面部时，分别写出脸部的骨相、五官比例和保留的特征位于哪里；只说“更像”或复述否定要求不够。"
            "把这个结果写入 subject/state/setting 中对应的字段，长期特征同步到 must_keep 和 appearance_revision。"
            "旧造型仅作对照，不在任何画面生成字段复述；主体名称只作身份锚点，先描述实际外形。"
            f"{REVISION_RENDER_RULE}：主体从外观出发，不复制 subject 中会暗示旧外形的物种名或旧称，"
            "用可见结构写清它是什么样子。把类比或否定换成肯定陈述；例如写额头、眼睑、鼻梁、嘴唇和下颌的具体比例，"
            "不要用被替换掉的结构来描述缩短或消失的结果。这同样适用于 revision_focus 和阶段轮廓。"
            "仅在上一版有实图问题、修改可以只重绘一个部位且其余画面应该保留时，填写 local_edit："
            "只写要重绘的位置和重绘后的可见结构，写清保留的相邻识别特征和它们的位置。"
            "不要重述被否定的结构、主体旧称或整张画面；有机位、姿态、场景或多处独立变化时省略 local_edit。"
            "有 form 时必须返回 revised_silhouette：用完整、精简的正向描述保留未改的阶段轮廓，"
            "替换冲突的局部，保留同一阶段。没有 form 时省略。"
            "composition 和 lighting 均须填写，精简到能让改动在最终图片可辨；若仍需全身，优先让主体充满画幅，"
            "让改动部位朝向相机或获得足够的照明，不新增分屏、特写插图或第二个时刻。"
            "如有上一版实图问题，只采用与最新指令一致的观察与建议；最新指令优先。"
            "\n按素材 ID 对应的上一版实图问题（空数组表示无可用问题）："
            + json.dumps(edited, ensure_ascii=False))
    if issues:
        task += "\n仅修复以下素材的契约问题，已通过的素材无需返回：\n"
        task += json.dumps({"issues": issues, "current": current}, ensure_ascii=False)
    ids = [a.id for a, *_ in batch]
    task += "\n本次只返回以下 asset_id，每项一个 frame，共 " + str(len(ids)) + " 项："
    return task + json.dumps(ids, ensure_ascii=False) + "\n这些是素材，不是剧本镜头；不得只返回场景。"


def original_planning_inputs(request):
    """Read legacy saved inputs without changing the identity of a paid request."""
    try:
        task = request["task"]
        decoder = json.JSONDecoder()
        context = decoder.raw_decode(task.split("项目与已选剧本：\n", 1)[1])[0]
        assets = decoder.raw_decode(task.split("\n素材：\n", 1)[1])[0]
        return context, {a["id"]: a for a in assets}
    except (ValueError, KeyError, IndexError, TypeError):
        return None, {}


class ReferencePlanBlocked(ValueError):
    def __init__(self):
        super().__init__("参考素材画面计划需处理；已通过的素材可先生成")


def planning_issue_codes(problems):
    codes = []
    for problem in problems:
        if problem.startswith("画面依据不在原文中："):
            codes.append("evidence")
        elif problem.startswith(("subject 的", "setting 的")):
            codes.append("anchor")
        elif problem.startswith("画面包含多个时刻或拼贴："):
            codes.append("multiple_frames")
        elif "超出图片模型限制" in problem:
            codes.append("capacity")
        else:
            codes.append("format")
    return list(dict.fromkeys(codes))


class ReferencePromptOperations:
    async def variant_reference_input(self, asset, spec, contract):
        master = asset.reference
        if source := (contract or {}).get("variant_master"):
            if not variant_uses_master(asset, spec, contract) or source != variant_master_source(master):
                raise Conflict("变体使用的主参考图已更新，请按当前参考图重新生成")
            # Seedream accepts archived pixels, so an expired supplier URL does not drop identity.
            if master.get("file") and spec.provider == "seedream":
                frame = self.media.new(".jpg")
                try:
                    path = await self.media.path_async(master["file"])
                    if path.is_file():
                        await self.media.run("-i", path, "-frames:v", 1, "-vf",
                                             "scale=2048:2048:force_original_aspect_ratio=decrease",
                                             "-q:v", 2, frame)
                        data = await run_io(frame.read_bytes)
                        return ["data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")]
                finally:
                    frame.unlink(missing_ok=True)
            if self.settings.mode == "mock":
                return []
        elif not variant_uses_master(asset, spec, contract):
            return None
        url = await run_io(self.media.remote_url, master)
        if source and not url:
            raise Conflict(f"「{asset.name}」的主参考图无法读取，尚未提交变体生成")
        return [url] if url else None

    def reset_reference_planning(self, project, asset, allow_paid_retry=False):
        """Respect explicit edits without losing unknown requests for other batch members."""
        sync_key = asset.preparation.get("script_sync_request")
        if sync_key and not allow_paid_retry and any(
                (key == sync_key or cache.get("input_key") == sync_key) and cache["status"] == "submitting"
                for key, cache in project.text_cache.items()):
            raise Conflict("剧本同步原请求结果待核实；请核实后允许付费重试再修改素材")
        asset.preparation.pop("script_sync_request", None)
        for owner in project.assets:
            request = owner.preparation.get("reference_request")
            if request and asset.id in request["fingerprints"]:
                key = hashlib.sha256((request["task"] + ReferencePlan.__name__).encode()).hexdigest()
                cache = project.text_cache.get(key, {})
                if cache.get("status") == "submitting" and not allow_paid_retry:
                    raise Conflict("参考图规划原请求结果待核实；请核实后允许付费重试再修改素材")
                owner.preparation.setdefault("reference_request_history", []).append({
                    "request": deepcopy(request), "input_key": key, "reset_asset_ids": [asset.id]})
                owner.preparation.pop("reference_request", None)
            for previous in owner.preparation.get("reference_request_history", []):
                if asset.id not in previous["request"]["fingerprints"]:
                    continue
                if (project.text_cache.get(previous["input_key"], {}).get("status") == "submitting"
                        and asset.id not in previous["reset_asset_ids"] and not allow_paid_retry):
                    raise Conflict("参考图规划原请求结果待核实；请核实后允许付费重试再修改素材")
                if asset.id not in previous["reset_asset_ids"]:
                    previous["reset_asset_ids"].append(asset.id)
        asset.preparation.pop("reference_plan_issue", None)
        # A replacement candidate belongs to the previous active image. Prior
        # requests and media remain in the project revision history.
        asset.preparation.pop("variant_candidates", None)

    async def prepare_reference_prompts(self, project, job, assets, *, variants=False):
        _, spec = self.settings.choose("image", project.brief)
        context = reference_context(project)
        requested = {a.id for a in assets}
        for owner in project.assets:
            pending = owner.preparation.get("reference_request", {})
            if set(pending.get("fingerprints", {})) & requested:
                requested.update(pending["fingerprints"])
        assets = [a for a in project.assets if a.id in requested]
        for owner in project.assets:
            for previous in owner.preparation.get("reference_request_history", []):
                unresolved = set(previous["request"]["fingerprints"]) - set(previous["reset_asset_ids"])
                if (unresolved & requested
                        and project.text_cache.get(previous["input_key"], {}).get("status") == "submitting"):
                    raise TextSubmissionUnconfirmed("原批次参考图规划请求待核实，未授权的素材不会重复付费")
        candidates = []
        pending_ids = {asset_id for owner in project.assets
                       for asset_id in owner.preparation.get("reference_request", {}).get("fingerprints", {})}
        for asset in assets:
            records = asset.variants if variants else [asset.reference]
            legacy = not variants and contaminated_reference(project, asset)
            fresh = (any(fresh_record(r) for r in records)
                     or variants and len(records) < project.brief.variants_per_asset)
            if not fresh and not legacy:
                continue
            saved = asset.preparation.get("reference_frame", {})
            if (not variants and asset.id not in pending_ids and "reference_revision_input" in asset.preparation
                    and saved.get("fingerprint") and (saved.get("frame") or {}).get("appearance_revision") is not None):
                # The revision owns this frame even after its script patch changes reference_context.
                continue
            if variants and asset.id not in pending_ids:
                active_frame = (asset.reference.get("reference_contract") or {}).get("frame")
                if active_frame or asset.reference.get("imported"):
                    # A confirmed reference is the source of truth; do not independently replan it.
                    continue
            content = asset.model_dump(include={"id", "kind", "name", "description",
                                                "visual_prompt", "invariants", "feedback", "form"}, exclude_none=True)
            schema = Frame.model_json_schema()
            if not variants and "reference_revision_input" in asset.preparation:
                content["visual_revision_input"] = asset.preparation["reference_revision_input"]
            else:
                schema["properties"].pop("appearance_revision", None)
            if variants or not content.get("feedback") or "visual_revision_input" not in content:
                for field in ("revision_focus", "revised_silhouette", "render_subject", "local_edit"):
                    schema["properties"].pop(field, None)
            else:
                # Keep saved input envelopes comparable; findings are separate task context.
                schema["previous_visual_findings"] = last_reference_findings(asset)
            fingerprint = hashlib.sha256(json.dumps(
                {"context": context, "asset": content, "template": prompts.load("production/reference_plan.md"),
                 "schema": schema},
                sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            candidates.append((asset, content, fingerprint, legacy))
        missing = []
        for item in candidates:
            saved = item[0].preparation.get("reference_frame", {})
            if saved.get("fingerprint") != item[2] or not saved.get("frame"):
                missing.append(item)
                continue
            try:
                frame = Frame.model_validate(saved["frame"])
                if variants:
                    validate_variant_capacity(project, item[0], frame, spec, job.get("_variant_slots"))
                else:
                    compile_asset_frame(item[0], frame, spec.max_prompt_chars, feedback=item[0].feedback)
            except ValueError:
                missing.append(item)
        blocked = set()
        # Resume the exact saved batch, even when a continuation selects only part of it.
        for owner in project.assets:
            request = owner.preparation.get("reference_request")
            if request and set(request["fingerprints"]) & {a.id for a in assets}:
                batch = []
                for asset in project.assets:
                    if asset.id not in request["fingerprints"]:
                        continue
                    match = next((i for i in candidates if i[0].id == asset.id), None)
                    if match is None:
                        # Ready siblings can leave the planning set after partial image generation.
                        continue
                    if match[2] != request["fingerprints"][asset.id]:
                        original_context, original_assets = original_planning_inputs(request)
                        saved = asset.preparation.get("reference_frame", {})
                        # Round two asks for unresolved items only. Recheck previously validated
                        # siblings instead of demanding their original inputs in the repair task.
                        if (original_context == context and asset.id not in original_assets
                                and saved.get("fingerprint") == request["fingerprints"][asset.id]
                                and saved.get("frame")):
                            try:
                                frame = Frame.model_validate(saved["frame"])
                                if frame_issues(frame, frame_sources(project, asset)):
                                    raise ValueError("Saved frame no longer passes grounding")
                                if variants:
                                    validate_variant_capacity(project, asset, frame, spec, job.get("_variant_slots"))
                                else:
                                    compile_asset_frame(asset, frame, spec.max_prompt_chars, feedback=asset.feedback)
                            except ValueError:
                                pass
                            else:
                                saved["fingerprint"] = match[2]
                                continue
                        if original_context != context or original_assets.get(asset.id) != match[1]:
                            raise TextSubmissionUnconfirmed("参考图规划的原输入已改变；先核实已保存请求，避免重复付费")
                    batch.append(match)
                if batch:
                    blocked.update(await self.plan_reference_batch(project, job, batch, spec, request=request,
                                                                   owner=owner, variants=variants))
                missing = [i for i in missing if i[0].id not in request["fingerprints"]]
        if missing:
            # Do not supersede unknown requests from the previous free-text contract.
            if any(c.get("schema") == "ReferenceFrames" and c.get("status") in {"submitting", "received", "invalid"}
                   for c in project.text_cache.values()):
                raise TextSubmissionUnconfirmed("旧参考图规划请求待核实，升级画面契约不会自动重发付费请求")
            _, text_spec = self.settings.choose("text", project.brief)
            batch_size = max(1, min(4, (text_spec.max_tokens - 1024) // 1400))
            for start in range(0, len(missing), batch_size):
                blocked.update(await self.plan_reference_batch(
                    project, job, missing[start:start + batch_size], spec, variants=variants))
        for asset, _, _, legacy in candidates:
            if legacy and asset.id not in blocked:
                asset.preparation.setdefault("reference_history", []).append({
                    "reason": "旧公共模板注入无关场馆；按当前剧本重新生成",
                    "reference": deepcopy(asset.reference), "variants": deepcopy(asset.variants)})
                asset.reference = {}
                asset.variants = []
        if any(item[3] for item in candidates):
            await run_io(self.save, project)
        return blocked

    async def plan_reference_batch(self, project, job, batch, spec, *, request=None, owner=None, variants=False):
        owner = owner or batch[0][0]
        if request is None:
            task = planning_task(project, batch, spec.max_prompt_chars)
            request = {"fingerprints": {a.id: f for a, _, f, _ in batch}, "task": task, "round": 1,
                       "contract": 2}
            owner.preparation["reference_request"] = request
            await run_io(self.save, project)
        remaining = batch
        while True:
            await run_io(self.checkpoint, job, "整理参考图：校验主体依据、单帧状态与模型容量")
            mock = {"frames": [
                {"asset_id": a.id, "subject": a.name[:120],
                 "setting": a.name[:120],
                 "state": "动作刚开始，主体清晰可见",
                 "subject_anchor": {"source": "asset", "quote": a.name[:120]},
                 "setting_anchor": {"source": "asset", "quote": a.name[:120]},
                 "evidence": [{"source": "asset", "quote": frame_sources(project, a)["asset"][:200]}],
                 **({"appearance_revision": (a.feedback or content["visual_revision_input"])[:600]}
                    if "visual_revision_input" in content else {}),
                 **({"revision_focus": a.feedback.strip()[:300],
                     "render_subject": a.name[:120],
                     "composition": "主体和改动部位清晰入画", "lighting": "改动部位照明清晰",
                     **({"revised_silhouette": a.form.silhouette} if a.form else {})}
                    if content.get("feedback") and "visual_revision_input" in content else {})}
                for a, content, *_ in batch]}
            issues, compiled = {}, {}
            try:
                result = await self.text(project, request["task"], ReferencePlan, mock)
                frames = {f.asset_id: f for f in result.frames}
                current = result.model_dump()
                duplicates = {f.asset_id for f in result.frames
                              if sum(other.asset_id == f.asset_id for other in result.frames) > 1}
            except TextOutputError as error:
                # Only a confirmed received response is eligible for bounded schema repair.
                frames, duplicates = {}, set()
                current = {"received_output": error.output[-16000:]}
                issues["schema"] = [str(error)]
            unresolved = []
            for asset, content, fingerprint, legacy in remaining:
                saved = asset.preparation.get("reference_frame", {})
                if saved.get("fingerprint") == fingerprint and saved.get("frame"):
                    try:
                        saved_frame = Frame.model_validate(saved["frame"])
                        if variants:
                            validate_variant_capacity(project, asset, saved_frame, spec, job.get("_variant_slots"))
                        else:
                            compile_asset_frame(asset, saved_frame, spec.max_prompt_chars, feedback=asset.feedback)
                        asset.preparation.pop("reference_plan_issue", None)
                        continue
                    except ValueError:
                        pass
                frame = frames.get(asset.id)
                if frame is None or asset.id in duplicates:
                    issues[asset.id] = ["缺少此素材的 frame" if frame is None else "此素材的 asset_id 重复"]
                    unresolved.append((asset, content, fingerprint, legacy))
                    continue
                sources = frame_sources(project, asset)
                if "visual_revision_input" not in content:
                    frame.appearance_revision = None
                focused = (content.get("feedback") and "visual_revision_input" in content
                           and REVISION_FOCUS_RULE in request["task"])
                if not focused:
                    frame.revision_focus = None
                    frame.revised_silhouette = None
                elif not asset.form:
                    frame.revised_silhouette = None
                render = focused and REVISION_RENDER_RULE in request["task"]
                if not render:
                    frame.render_subject = None
                if not render or not last_reference_findings(asset):
                    frame.local_edit = None
                frame, metadata_repairs = normalize_frame_metadata(frame, sources, frame_anchor_candidates(project))
                problems = frame_issues(frame, sources)
                if "visual_revision_input" in content and frame.appearance_revision is None:
                    problems.append("修改后的素材须填写 appearance_revision，仅修改本图取景时填空字符串")
                if focused:
                    if not frame.revision_focus:
                        problems.append("缺少 revision_focus，须写出本次修改后能看见的具体结果")
                    if asset.form and not frame.revised_silhouette:
                        problems.append("缺少 revised_silhouette，须保留未改的阶段轮廓并更新冲突部分")
                    if not frame.composition.strip() or not frame.lighting.strip():
                        problems.append("修改后的构图与光线均须明确，让改动部位可见")
                if render and not frame.render_subject:
                    problems.append("缺少 render_subject，须正向描述实际外形，避免旧造型名称")
                try:
                    prompt, omitted = compile_asset_frame(asset, frame, spec.max_prompt_chars,
                                                          feedback=asset.feedback if not variants else "")
                    if frame.local_edit and frame.revision_focus:
                        compile_reference_edit(frame, spec.max_prompt_chars)
                    if variants:
                        validate_variant_capacity(project, asset, frame, spec, job.get("_variant_slots"))
                    compiled[asset.id] = (prompt, omitted)
                except FrameCapacity as error:
                    problems.append(str(error))
                if problems:
                    issues[asset.id] = problems
                    unresolved.append((asset, content, fingerprint, legacy))
                else:
                    prompt, omitted = compiled[asset.id]
                    asset.preparation.pop("reference_plan_issue", None)
                    asset.preparation["reference_frame"] = {
                        "fingerprint": fingerprint, "frame": frame.model_dump(exclude_none=True), "prompt": prompt,
                        "checks": {"status": "validated", "scope": "text_contract",
                                   "omitted_optional_fields": omitted, "planning_rounds": request["round"],
                                   "metadata_repairs": metadata_repairs}}
            if not unresolved:
                owner.preparation.pop("reference_request", None)
                await run_io(self.save, project)
                return set()
            # Inventory omissions get one bounded split into single-asset work. Never split an
            # unknown request, or turn a persistent single-asset conflict into an infinite retry.
            inventory_failure = bool(duplicates or issues.get("schema")
                                     or any(a.id not in frames for a, *_ in unresolved))
            if request["round"] >= 2 and (request.get("contract") != 2
                                         or len(request["fingerprints"]) > 1 and inventory_failure):
                owner.preparation.setdefault("reference_request_history", []).append({
                    "request": deepcopy(request),
                    "input_key": hashlib.sha256((request["task"] + ReferencePlan.__name__).encode()).hexdigest(),
                    "reset_asset_ids": []})
                owner.preparation.pop("reference_request", None)
                await run_io(self.save, project)
                blocked = set()
                for item in unresolved:
                    blocked.update(await self.plan_reference_batch(project, job, [item], spec, variants=variants))
                return blocked
            if request["round"] >= 2:
                request["issues"] = issues
                for asset, *_ in unresolved:
                    asset.preparation["reference_plan_issue"] = {
                        "job_id": job["id"], "reasons": planning_issue_codes(issues[asset.id])}
                await run_io(self.save, project)
                return {asset.id for asset, *_ in unresolved}
            remaining = unresolved
            request = {**request, "round": 2,
                       "task": planning_task(project, remaining, spec.max_prompt_chars,
                                             issues=issues, current=current)}
            owner.preparation["reference_request"] = request
            await run_io(self.save, project)

    async def reference_edit_input(self, asset, spec, contract, *, boxes=()):
        """Use archived pixels instead of an expiring provider URL for a localized redraw."""
        previous = preceding_reference(asset)
        filename = previous.get("file")
        if (not filename or not (contract.get("frame") or {}).get("local_edit") or not last_reference_findings(asset)
                or spec.provider != "seedream" or not getattr(spec, "max_reference_images", 0)):
            return None
        data = await self.reference_edit_pixels(filename, boxes=boxes)
        return (filename, data) if data else None

    async def reference_edit_pixels(self, filename, *, boxes=()):
        frame = self.media.new(".jpg")
        try:
            path = await self.media.path_async(filename)
            if not path.is_file():
                return None
            filters = [box.ffmpeg_box() for box in boxes] + ["scale=2048:2048:force_original_aspect_ratio=decrease"]
            await self.media.run("-i", path, "-frames:v", 1, "-vf", ",".join(filters), "-q:v", 2, frame)
            data = await run_io(frame.read_bytes)
            return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
        except (KeyError, OSError, ValueError):
            # The regular text path is still available if the source cannot be restored.
            return None
        finally:
            frame.unlink(missing_ok=True)

    async def prepare_reference_edit(self, project, job, asset, spec, contract, lock):
        local = (contract.get("frame") or {}).get("local_edit")
        history = asset.preparation.get("reference_history", [])[-3:]
        mask_required = bool(local and last_reference_findings(asset) and any(
            (item.get("reference", {}).get("reference_contract") or {}).get("local_edit_source")
            for item in history))
        source = await self.reference_edit_input(asset, spec, contract)
        if not source:
            if mask_required and self.settings.mode != "mock":
                raise Conflict(LOCAL_EDIT_UNAVAILABLE)
            return None
        if not mask_required:
            return (*source, [])
        _, vision = self.settings.choose("text", project.brief)
        if not getattr(vision, "supports_vision", False) or self.settings.mode == "mock":
            if self.settings.mode == "mock":
                return None
            raise Conflict(LOCAL_EDIT_UNAVAILABLE)
        task = (
            "为局部重建定位输入图中应替换的实际结构。只返回 JSON regions 数组，无法确定时返回空数组。"
            "left/top/right/bottom 为相对当前完整输入图的千分比整数，左上角 0,0，右下角 1000,1000。"
            "每个分离部位单独框选，最多四框，任何单框和所有框的面积总和不得超过整图四分之一"
            "（所有 bbox 宽×高合计 <= 250000）；不能用一个大框跨过中间要保留的身体。"
            "每框完整覆盖相应旧结构并可少量留边。只局部留灰，其他区域保持不变。"
            "例如只重建面部，就框住完整额头、眼鼻嘴和下颌；若旧耳或头骨轮廓也需替换，可纳入它们；"
            "保留位于颈肩的装饰及身体。只根据实际图片定位目标，不根据文字猜坐标。"
            "\n目标：" + local
        )
        async with lock:
            await run_io(self.checkpoint, job, "定位并遮住上一版未改成功的区域：" + asset.name)
            for attempt in range(2):
                try:
                    instruction = task if not attempt else task + "\n校正：为各分离部位分别给紧贴目标的小框。"
                    result = await self.text(project, instruction, EditLocalization, {"regions": []}, images=[source[1]])
                except (InterruptedError, Pending, TextSubmissionUnconfirmed):
                    raise
                except TextOutputError as error:
                    self.failure_message(project, error, stage="reference_edit_localization", asset_id=asset.id)
                    continue
                if result.boxes():
                    masked = await self.reference_edit_input(asset, spec, contract, boxes=result.boxes())
                    if masked:
                        return (*masked, result.boxes())
                    break
        raise Conflict(LOCAL_EDIT_UNAVAILABLE)

    def reference_image_prompt(self, asset, limit, variation="", *, local_edit_source="", edit_boxes=()):
        if asset.reference.get("prompt"):
            return asset.reference["prompt"], asset.reference.get("reference_contract")
        saved = asset.preparation.get("reference_frame", {})
        if saved.get("frame"):
            frame = Frame.model_validate(saved["frame"])
            feedback = asset.feedback.strip() if fresh_record(asset.reference) else ""
            if local_edit_source:
                prompt, omitted = compile_reference_edit(frame, limit, masked=bool(edit_boxes)), []
            else:
                prompt, omitted = compile_asset_frame(asset, frame, limit, variation, feedback=feedback)
            return prompt, {"frame": frame.model_dump(exclude_none=True), "variation": variation,
                            "fingerprint": saved["fingerprint"], "omitted_optional_fields": omitted,
                            **({"local_edit_source": local_edit_source} if local_edit_source else {}),
                            **({"local_edit_regions": [box.model_dump() for box in edit_boxes]} if edit_boxes else {}),
                            **({"form": effective_form(asset, frame.model_dump())} if asset.form else {}),
                            **({"revision_feedback": feedback} if feedback else {})}
        # Old paid requests keep their original prompt and recovery identity.
        base = saved.get("prompt") or prompts.render("production/reference.md", visual=asset.visual_prompt,
                                                   invariants=asset.invariants, feedback=asset.feedback)
        return base + (f"。变体：{variation}，保持上述特征。" if variation else ""), None
