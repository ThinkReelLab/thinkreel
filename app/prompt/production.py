# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""制作提示词只描述转换逻辑，模型 API 细节留在供应商层。

Production prompts describe conversion logic only; provider layers own model API details.
"""
import hashlib
import json
import re
from typing import Literal

from app.domain import Schema
from app.domain.asset_visuals import VISUAL_REVISION_RULE, asset_prompt_context, related_form_revision
from app.domain.entities import SpeechBeat
from app.domain.production_scope import planning_assets
from app.domain.commands import Cue
from app.domain.narration import narration_budget, voice_window
from pydantic import AliasChoices, ConfigDict, Field, field_validator
from app.prompt.loader import load, render as render_template


GENRE_TEMPLATES = {
    "production/discover.md", "production/creative_review.md",
    "production/creative_revision.md", "production/storyboard_visual_repair.md",
    "production/script_patch.md",
    "production/script_review.md", "production/script_recheck.md",
}
DISCOVERY_SCOPE = "\n每项素材用 episode_numbers 列出剧本明确需要它的集号；共享风格或归属不确定时留空。"
ANGLE_GUIDE = "\n按需参考角度：默认使用主图或已有变体，普通对白不另制图。仅在关键动作确实需要不同视角时，才可用 asset_variants 绑定下表对应的索引（从0起）；系统会在分镜校验后生成。"
TAKE_DIRECTION = (
    "\n为每个镜头选择能让观众看清故事变化的拍法。连续形变拍同一主体的触发、结构改变、用新结构完成动作，"
    "保持关键部位可见；只有剧本要求跳过时间才在镜间切换。群像收束交代人物各自位置与共同动作。"
    "运镜写触发、方向和停点；口播或对白可固定观察，避免为运镜而运镜。"
)
CRAFT_TEMPLATES = GENRE_TEMPLATES | {
    "production/script.md", "production/storyboard.md",
    "production/storyboard_plan_repair.md", "production/script_revision.md",
    "production/script_revision_repair.md",
}


def craft_guidance():
    return "\n\n" + render_template("production/craft.md")

REVIEW_CONCISE_GUIDANCE = (
    "\n\n审查标准不变，最终反馈精简：每段 evidence/fix 尽量控制在120字以内，"
    "直接引用冲突与可执行改法，不复述整段剧本。"
    "同一问题不要在 issues 与 assessments 重复展开；不同问题、技术冲突及方向检查不得省略。")

SCRIPT_REVIEW_CLOSURE_GUIDANCE = (
    "\n剧本复审销项证据：resolved 的 evidence 必须用中文引号“”或英文双引号逐字引用当前"
    "候选正文、梗概或开场中的至少四个连续字符，再说明为何解决原问题。"
    "不得只说已修改、已清楚、已落实。original_status=resolved 的问题也须复查，"
    "如果后续改动让它复发，返回 unresolved。误判可凭当前文本证据撤销。"
    "最后从第一次观看者视角通读完整稿，核对谁、在哪、发生什么、为何接到下一镜、"
    "声音身份与可用配置、核心信息与结尾兑现；不要用新增隐喻或道具掩盖缺失的因果。")

SCRIPT_REVISION_CLOSURE_GUIDANCE = (
    "\n本轮一次处理全部关联冲突，优先解决明确的理解、因果与执行问题，再改善观赏性。"
    "已成立的表达保留；审稿意见相互冲突时按用户约束与当前实际配置选择等效拍法，"
    "不要同时照搬矛盾建议。声音问题同时核对台词身份、时间窗和字幕；"
    "时空问题同时核对人物露脸、场景变化与前后镜承接。"
    "script_resolved_directions 是已解决问题的记录，不能把这些问题重新引入。")

SCRIPT_COORDINATED_REPAIR_GUIDANCE = (
    "\n按 script_repair_batches 逐候选处理，每组 issues 是本轮要解决的缺陷，不是逐条照抄的改法。"
    "先在同一候选内核对原需求和已确认设置，选择一套相容的改法，先解决 blocker，再解决 major。"
    "同一问题的画面、台词、声音和字幕按同一时间轴处理；变动涉及事件、出场时点或道具时，"
    "检查相邻镜头、梗概、开场、结尾和可编辑的 rationale，只同步有矛盾的字段。"
    "如果建议要求添加用户没要求的拍法或支线，优先用现有镜头和可见动作解决。"
    "如果先前改过而本轮证据仍显示原缺陷，换一种实际改法；不要再加解释文字或恢复已删除的元素。"
    "返回前将补丁代入完整剧本，逐组核对每条缺陷、明确约束、相邻衔接与结尾兑现。"
    "同一组一次返回所需的全部字段；不要把关联修改留到下一轮。episodes 为空表示该候选整体范围。"
    "previous_attempts 只记录实改字段与仍未解决的问题编号，没有实改的字段不能视为已经处理。")

SCRIPT_DRAFT_METADATA_GUIDANCE = (
    "\n本次是尚未确认的首集候选自动优化：候选 id/title、集号、时长和用户明确要求保持不变。"
    "允许同步修订 rationale、synopsis、hook，使其与修订后正文一致；"
    "正文已删去自行添加的道具或支线时，应同步删除这些字段中的旧承诺，不能要求恢复旧动作。"
    "此规则优先于类型指南中的已有候选 rationale 不可修改规则。"
    "不适用于用户指定范围的剧本修订或后续集。")

SCRIPT_CONFLICT_GUIDANCE = (
    "\n审稿闭环优先级：用户明确要求与已确认设定 > 当前可用制作能力 > 有当前证据的缺陷 > "
    "审稿建议拍法。fix 不是新的固定需求，等效修复可通过。"
    "先逐项核对建议是否相互矛盾：要求安静留白的时间窗不得又加片尾字幕或声音；"
    "已去除的进出画、机位动作或道具不得因旧建议恢复。"
    "同一镜头的时长、画面、声音、字幕及 rationale/梗概承诺须一次同步修订。"
    "保留已解决问题对应的正文，只有修复真实当前缺陷所必需时才调整，不为新审美建议推翻。")

SCRIPT_REVIEW_IDENTITY_GUIDANCE = (
    "\n同源问题保持稳定：已列入 script_repair_directions 的缺陷只在对应 direction_checks "
    "核查，不因换措辞、时间位置或类别在 issues 再建一条。issues 只报告新的独立缺陷。"
    "同一方向不能同时 resolved 又报告相同缺陷；判断冲突时按当前全文重新裁决。"
    "所有引号内证据都必须属于对应候选和集号的当前稿，不能混入旧版句子。"
    "复查原缺陷是否消失，而非强制执行旧 fix；用户固定要求与可用能力优先，"
    "已解决方向保留有效依据，不要求反复增加/删除同一动作、字幕或旁白。")

SCRIPT_EVIDENCE_ISOLATION_GUIDANCE = (
    "\n当前正文是唯一的文本现状。script_repair_directions 中的描述来自历史审稿，"
    "[历史引文已隔离]不是正文，也不是要求恢复的动作、人物、道具、字幕或声音。"
    "先核查原缺陷是否仍存在，不存在则用当前原文销项，不按旧 fix 重造问题。"
    "strategy 是策划参考，其旧建议不覆盖当前正文、用户要求与已确认设定。"
    "尚未确认的候选 rationale 可随正文同步修订；标题的情绪语气不等于具体人物事实承诺。"
    "审稿意见的引号可以引用其他资料，但 evidence 必须明确区分当前正文、rationale 与需求来源。"
    "修订仅处理当前真实缺陷，片尾文字与声音的时间窗须分别核查，留白要求按用户原意理解。")

SCRIPT_ACCEPTANCE_GUIDANCE = (
    "\n区分镜内运动与镜间剪辑：正文明确切到固定机位，且空间锚点衔接清楚时，"
    "不能仅因前镜在运动就要求补拍减速；用户明确要求连续机位或实际空间跳变仍须报告。"
    "情绪标题或观看邀请不自动产生字面人物关系、道具或字幕义务；只按用户明确要求和正文真正承诺验收。"
    "指出提前出场时，引用被指镜头中实际写出人物入画的原文，不能把旧版人物、场景名或后镜内容当作证据。")

SCRIPT_STAGE_BOUNDARY_GUIDANCE = (
    "\n剧本验收与分镜制作分别承担职责：剧本先核对事件、因果、声音、字幕和总时长；"
    "同一机位的光线骤变、扫描带推进与短暂过曝可以在一个镜头的时间窗内发生，"
    "不能仅因先后有多个状态就要求新增镜头。真正的时间冲突须列出事件所需时长与可用窗口。"
    "镜内换地点、换机位或无法容纳的动作仍须修复；优先在原有镜头内重排或移到明确的相邻窗口，"
    "不得用增加总时长、镜头数量或删除用户核心事件作为唯一通过条件。"
    "字幕数量只计实际显示文字，“字幕：无”不算一条；字幕行未给时间不能推定整镜显示，"
    "可在分镜阶段将其绑定到对应事件，只有明确指定错误时点才构成声画错位。"
    "已报告方向只检查原缺陷，等效修复或确证误判可以销项，不能换措辞重复建立问题。")

VISUAL_JOURNEY_GUIDANCE = (
    "\n\n风光与视觉旅程专用约束：仅当用户要求风景、自然奇观或空间展示而非剧情时适用。"
    "以尺度、空间层次、运镜展开与光线变化兑现观看价值，不强加人物困境、时间压力、"
    "道具伏笔或象征支线。用户已经给出分段、人物出场时刻、服装、景别及结尾动作时，"
    "三个候选只在这些边界内变化构图、地形层次和视觉节奏，不改变固定内容。"
    "远景人物只作尺度与情绪锚点，不增加解围巾、放背包等细动作；"
    "动作超载时优先删去擅自添加的动作，保留用户要求的主动作和景观展示时间。"
    "修订者与审稿者遵守同一约束；fix 与用户要求冲突时选择合规的等效拍法，"
    "不能为了保住自行添加的支线反复增加动作。剧情、冒险等其他类型仍按各自机制创作。")

LEGACY_TECHNICAL_ASSESSMENTS = (
    "assessments 包含 audience_appeal/watchability/craft 三个维度，\n"
    "仅记录当前可见依据，缺乏审美证据可 needs_improvement，但不得由此新增技术阻塞。")
TECHNICAL_ASSESSMENTS = (
    "assessments 可省略或返回空列表；如返回 audience_appeal/watchability/craft 总评，\n"
    "仅记录当前可见依据，needs_improvement 尽量附具体 fix，但总评不得新增技术阻塞。\n"
    "真实技术冲突必须写入 issues，未解决的修复方向必须写入 direction_checks，不能仅写在总评里。")

SPEECH_REVIEW_GUIDANCE = (
    "speech_plan.end 是预留声音窗的上限，不是实测结束时间；配音提前结束并留出停顿属于正常状态。\n"
    "只有实测人声超出时间窗、字幕超出实测台词或明确画面节拍错位才构成时间冲突。\n"
    "每镜允许一条旁白或人物画外音；画外音不用对口型，也不要求人物出镜。\n"
    "声音身份按 voice 中的实际模型、voice_id 和 voice_name 判断，不能仅因 speaker=narrator\n"
    "就认定实际声音为成年人；voice_config 为用户设置，不得在自动优化中覆盖。\n")

CAPABILITY_REPAIR_GUIDANCE = (
    "如果画面明确只出现已绑定人物，其他人物参考确属冗余，可以仅清理未出镜人物的绑定，\n"
    "无需为了通过校验改写原本正确的画面。多人、匿名人物或归属不明的描述必须先明确拍法。\n"
    "反馈中的 fields/expected/actual 指出被拒绝的修改；当前分镜保留上一版有效内容，\n"
    "按反馈一次修正全部冲突，不重复已被拒绝的修改。\n")

SUBTITLE_GUIDANCE = (
    "\n\n字幕与声音分别规划：后期画面文字写入 subtitle_cues，每项只含 text/start/end，"
    "时间须有序、不重叠且位于镜内；这些文字不发声，也不交给视频模型绘制。"
    "纯字幕、无旁白镜头保持 narration 为空、speech_plan=[]、speech_beats=[]。"
    "speech_beats 仅用于同步真实旁白，片段须完整拼回 narration 原文。"
    "不得为通过声音校验而丢弃字幕，或把字幕改成旁白。\n")

BILINGUAL_GUIDANCE = (
    "\n双语字幕：同一时间窗只写一项 subtitle_cues，text 用 JSON 转义 \\n 分隔中文和英文，"
    "中文在上、英文在下。两种语言必须同时出现和消失，不要拆成两个时间窗。\n")

STORYBOARD_TIMING_GUIDANCE = (
    "每镜的所有时间均从 0 重新计时，禁止填写整集累计秒数。\n"
    "例如第 4 镜时长 10 秒时，整集 36–38 秒必须写成镜内 6–8 秒；\n"
    "narration_start、speech_plan、speech_beats、subtitle_cues 都遵守同一镜内时间轴。\n")


def genre_guidance():
    return "\n\n" + render_template("production/genres.md")


VISUAL_DESIGN = {
    "script": (
        "\n\n【可见兑现·剧本】从原文和用户要求识别本集不可替代的观看承诺。在正文相应节拍写清："
        "观众先看见什么参照或预期，随后发生什么可见变化或揭示，最后看到什么具体结果、反应或证据。"
        "剧本只约定看见什么、何时看见；必要时注明读图条件（例如必须看见整身、操作接触点或反应），"
        "具体机位与运镜留给分镜。速度、尺度、情绪或可信度各有不同的画面证据，不能仅靠题材词、旁白或标题代替。"
        "显著过程本身是承诺时保留过程和终态；只有结果重要时不强塞完整过程。纪实保留事实边界，"
        "纯观察或留白题材也不强加反转、动作和高潮。"),
    "script_review": (
        "\n\n【可见兑现·剧本审查】对每个属于当前集的核心承诺，在实际正文找到起始参照、"
        "应当可见的事件/过程、结果/反应或证据；对照开场承诺和结尾，而非只看梗概。"
        "弱化为旁白、局部细节或气氛而导致承诺无法辨认时，引用当前段落，说明静音时观众会误读什么。"
        "明确要求缺失写入 issues；已有等效画面证据则通过，不要求额外表演、运镜参数或新增题材套路。"
        "复审用同一标准核对修订后的动作和前后条件，不以换形容词销项。"),
    "storyboard": (
        "\n\n【导演设计·分镜】先决定本镜让观众发现、比较、感受或理解什么，再选择机位。"
        "用 beat 写本镜新增的信息；camera 写景别、观察方向和构图锚点。若移动有用，写起幅、由哪个可见动作触发、"
        "移动方向和收幅应让什么可辨；如果位置不变更利于比较、观察表演或积累张力，就固定机位，让主体或画内关系变化。"
        "按镜组设计信息顺序：何时建立空间，何时揭示关键证据，何时给结果或反应留出可读时间；"
        "只选适用的镜头功能，不机械轮换景别，不连续复用无信息增量的推进。"
        "沿用视线、屏幕方向和可辨锚点；确需转轴时先用中性机位或可见运动重建方位。"
        "把关键证据放在观众能看见的比例和位置，避免被裁掉、遮挡、焦点转移或太早切走。"
        "按镜头起拍状态选择实际素材和变体，按当前模型支持方式安排揭示，不用终态首帧替代尚需拍到的变化。"),
    "storyboard_review": (
        "\n\n【导演设计·分镜审查】对照剧本承诺和 draft.shots 的 beat、visual、camera、起止状态及"
        "实际绑定参考，逐组判断观众会先看到什么、何时能看到关键证据、是否有时间读出结果。"
        "检查视线和方位、画面主次、遮挡、收幅以及连续重复的拍法。只在镜头有信息损失时要求修正；"
        "例如镜头推进把唯一证据裁掉、装饰性运动反复消耗时长、没有建立方位导致反打难读。"
        "在 issues 中将有确切观看后果、值得自动修复的运镜弱点标为 major/editorial，"
        "定位具体镜头并给出等效机位、触发时点或收幅；审美偏好和合理的固定镜头不构成缺陷。"
        "绑定参考的计划不能当作实际图片证据；图片有已确认缺陷时核对它是否影响该镜功能。"),
    "revision": (
        "\n\n【导演设计·修订】保留已成立的可见承诺。只修妨碍理解、观察或情绪兑现的画面字段；"
        "如果是机位问题，指出在当前动作和时长内可实现的起幅、触发、收幅或可见证据，"
        "同步修复互相冲突的 camera/visual/起止状态以及确受影响的衔接，不额外堆运动。"
        "剧本按动作和结果修订；不因分镜问题改写用户确认的剧情、台词或声音。"),
    "execution": (
        "\n\n【导演设计·执行】保留分镜已确认的观察方向、起幅、画面证据、运动动机、触发与收幅；"
        "区分摄影机、主体和背景各自的运动。已指定全身、细节或对照参照时，"
        "不得在关键时点裁切、遮挡或用风格与额外运镜覆盖它。"),
}
VISUAL_DESIGN_TEMPLATES = {
    "production/script.md": "script",
    "production/script_review.md": "script_review",
    "production/script_recheck.md": "script_review",
    "production/storyboard.md": "storyboard",
    "production/storyboard_plan_repair.md": "revision",
    "production/storyboard_visual_repair.md": "revision",
    "production/script_patch.md": "revision",
    "production/script_revision.md": "revision",
    "production/script_revision_repair.md": "revision",
    "production/creative_revision.md": "revision",
    "production/execution.md": "execution",
    "production/prompt_review.md": "execution",
}
BOUND_REFERENCE_HEADING = "\n\n【实际绑定的参考素材】"
BOUND_REFERENCE_RULE = (
    "\n只在当前镜头确实使用该参考，且画面证据与当前任务确有冲突时引用。"
    "image_review=review 是抽样发现；pending 或缺省都不能证明图片有缺陷或已经验收。"
    "单首帧续拍优先使用上一镜真实尾帧，不把静态素材当成该镜实拍首帧。")
REFERENCE_REPAIR_GUIDANCE = (
    "\n如果修复对象是图片本身且已有当前图像缺陷证据，location 写明使用该图的镜头 ID，"
    "并返回 reference_asset_id（当前素材 ID）。fix 只描述替代图必须改变和保留的内容，"
    "不要要求同时改旁白或分镜文字。分镜自身的问题单独列为另一项，不设置 reference_asset_id。")
BOUND_REFERENCE_PATTERN = re.compile(
    re.escape(BOUND_REFERENCE_HEADING) + r"\[[^\n]*\]" + re.escape(BOUND_REFERENCE_RULE))


def without_visual_design(value):
    for guidance in VISUAL_DESIGN.values():
        value = value.replace(guidance, "")
    return BOUND_REFERENCE_PATTERN.sub("", value)


def render(name, **values):
    """同一次请求内选择类型；修订任务已带指南时不重复注入。

    Choose the type within the same request; do not reinject guides already included in revision
    tasks.
    """
    result = render_template(name, **values)
    guidance = genre_guidance() if name in GENRE_TEMPLATES else ""
    result = result + guidance if guidance and guidance not in result else result
    if name in {"production/creative_review.md", "production/script_review.md", "production/script_recheck.md"}:
        result += REVIEW_CONCISE_GUIDANCE
    if name in {"production/storyboard.md", "production/storyboard_speech_repair.md"}:
        result += SUBTITLE_GUIDANCE
    if name in {"production/storyboard.md", "production/storyboard_speech_repair.md",
                "production/storyboard_format_repair.md", "production/storyboard_visual_repair.md"}:
        if BILINGUAL_GUIDANCE not in result:
            result += BILINGUAL_GUIDANCE
    if name in CRAFT_TEMPLATES:
        guidance = craft_guidance()
        if guidance not in result:
            result += guidance
    if name in {"production/script.md", "production/script_patch.md",
                "production/creative_review.md", "production/creative_revision.md",
                "production/script_review.md", "production/script_recheck.md"}:
        if VISUAL_JOURNEY_GUIDANCE not in result:
            result += VISUAL_JOURNEY_GUIDANCE
    if name in {"production/script_review.md", "production/script_recheck.md"}:
        result += SCRIPT_REVIEW_IDENTITY_GUIDANCE
    if design := VISUAL_DESIGN.get(VISUAL_DESIGN_TEMPLATES.get(name)):
        if design not in result:
            result += design
    return result


def legacy_prompt_variants(prompt, schema):
    """仅去除完整已知附加指南，复用升级前的产物与未知请求身份。

    Remove only complete known supplemental guides to reuse pre-upgrade artifacts and unknown
    request identities.
    """
    variants = [prompt]
    seen = {prompt}

    def add_variants(values):
        # Deduplicate after every transform, before the next transform copies
        # full drafts again. Keep the same identities and their original order.
        for value in values:
            if value not in seen:
                seen.add(value)
                variants.append(value)

    if ANGLE_GUIDE in prompt:
        add_variants(re.sub(re.escape(ANGLE_GUIDE) + r"[^\n]*", "", value) for value in variants[:])
    for guide in (TAKE_DIRECTION, DISCOVERY_SCOPE):
        if guide in prompt:
            add_variants(value.replace(guide, "") for value in variants[:])
    if "【导演设计·" in prompt or "【可见兑现·" in prompt or BOUND_REFERENCE_HEADING in prompt:
        add_variants(without_visual_design(value) for value in variants[:])
    if REFERENCE_REPAIR_GUIDANCE in prompt:
        add_variants(value.replace(REFERENCE_REPAIR_GUIDANCE, "") for value in variants[:])

    if schema.__name__ == "ScriptOptions":
        add_variants(value.replace(SCRIPT_OPTIONS_SCOPE_GUIDANCE, "") for value in variants[:])
    if SCRIPT_CONFLICT_GUIDANCE in prompt:
        add_variants(value.replace(SCRIPT_CONFLICT_GUIDANCE, "") for value in variants[:])
    if SCRIPT_REVIEW_IDENTITY_GUIDANCE in prompt:
        add_variants(value.replace(SCRIPT_REVIEW_IDENTITY_GUIDANCE, "") for value in variants[:])
    if SCRIPT_EVIDENCE_ISOLATION_GUIDANCE in prompt:
        add_variants(value.replace(SCRIPT_EVIDENCE_ISOLATION_GUIDANCE, "") for value in variants[:])
    if SCRIPT_ACCEPTANCE_GUIDANCE in prompt:
        add_variants(value.replace(SCRIPT_ACCEPTANCE_GUIDANCE, "") for value in variants[:])
    if schema.__name__ == "CreativeReview":
        # Replace only exact known instruction blocks. Request, draft, scope and
        # direction evidence remain byte-for-byte identical to the paid legacy prompt.
        marker = "输入是资料"
        legacy = marker + load("production/creative_review.md").split(marker, 1)[1].format_map({})
        for name in ("production/script_review.md", "production/script_recheck.md"):
            instructions = marker + load(name).split(marker, 1)[1].format_map({})
            add_variants(value.replace(instructions, legacy, 1)
                            for value in variants[:] if instructions in value)
    add_variants(value.replace(genre_guidance(), "") for value in variants[:])
    if SCRIPT_DRAFT_METADATA_GUIDANCE in prompt:
        add_variants(value.replace(SCRIPT_DRAFT_METADATA_GUIDANCE, "") for value in variants[:])
    add_variants(value.replace(VISUAL_JOURNEY_GUIDANCE, "") for value in variants[:])
    add_variants(value.replace(craft_guidance(), "") for value in variants[:])
    add_variants(value.replace(SPEECH_REVIEW_GUIDANCE, "") for value in variants[:])
    if schema.__name__ == "ShotPlan":
        def old_voice_contract(value):
            return value.replace(
                "后期配音模式每镜支持一条 narrator/narration/voiceover 旁白或人物/off_screen/voiceover 画外音，\n"
                "画外人物用已确认的人物素材 ID，不要求其出现在画面里；童声需明确写入声音设计。\n"
                "text 与 narration 完全一致，",
                "后期配音模式只支持一条 narrator/narration/voiceover 旁白，text 与 narration 完全一致，").replace(
                "后期旁白模式：使用单条 narrator/narration/voiceover 或人物/off_screen/voiceover，\n"
                "保留已确认的说话身份、用户镜头音色设置；人物画外音不要求出镜或对口型。text=narration，",
                "后期旁白模式：使用单条 narrator/narration/voiceover，text=narration，")
        add_variants(old_voice_contract(value) for value in variants[:])
    if schema.__name__ == "ShotPlan":
        add_variants(value.replace(STORYBOARD_TIMING_GUIDANCE, "") for value in variants[:])
        add_variants(value.replace(SUBTITLE_GUIDANCE, "") for value in variants[:])
    if schema.__name__ in {"ShotPlan", "StoryboardVisualRepair"} and BILINGUAL_GUIDANCE in prompt:
        add_variants(value.replace(BILINGUAL_GUIDANCE, "") for value in variants[:])
    if schema is NarrationRevision and "上一版具体反馈：无。" in prompt:
        legacy = re.sub(r"^当前配音实测：.*\n上一版具体反馈：.*\n", "", prompt, flags=re.MULTILINE)
        legacy = re.sub(r"(可用时长：\d+)\.0( 秒)", r"\1\2", legacy)
        add_variants([legacy])
    if schema is CreativeReview:
        add_variants(value.replace(SCRIPT_REVIEW_CLOSURE_GUIDANCE, "") for value in variants[:])
        add_variants(value.replace(TECHNICAL_ASSESSMENTS, LEGACY_TECHNICAL_ASSESSMENTS)
                        for value in variants[:])
        add_variants(value.replace(REVIEW_CONCISE_GUIDANCE, "") for value in variants[:])
        add_variants(legacy_creative_review_prompt(value) for value in variants[:])
    if schema is ScriptRevision:
        add_variants(value.replace(SCRIPT_REVISION_CLOSURE_GUIDANCE, "") for value in variants[:])
        for value in variants[:]:
            prefix, marker, tail = value.rpartition("\nscript_resolved_directions=")
            if not marker:
                continue
            try:
                archived = json.loads(tail)
            except json.JSONDecodeError:
                continue
            if isinstance(archived, list) and all(
                    isinstance(item, dict) and isinstance(item.get("direction_id"), str)
                    and item["direction_id"].startswith("script-") for item in archived):
                add_variants([prefix])
    if schema.__name__ == "ShotPlan" and prompt.startswith("按实际视频参考容量调整分镜拍法，"):
        add_variants(value.replace(CAPABILITY_REPAIR_GUIDANCE, "").replace(
            "保持每镜原生台词原文、说话人物、顺序及声音方案，不跨镜头移动已确认台词，",
            "保持原生台词原文、说话人物、顺序及声音方案；必要时跨相邻镜头分配台词，")
            for value in variants[:])
    # New optional caption metadata must not invalidate paid requests for
    # existing shots which have no authored captions.
    add_variants(re.sub(r', ?"subtitle_cues": ?\[\]', "", value) for value in variants[:])
    add_variants(re.sub(r', ?"voice_config": ?null|, ?"voice_history": ?\[\]', "", value)
                    for value in variants[:])
    # A new environment-audio option must not lose the identity of older paid
    # text requests; actual video submission still rechecks the current settings.
    add_variants(re.sub(r', ?"ambient_audio": ?(?:true|false)', "", value) for value in variants[:])
    return variants


class Summary(Schema):
    summary: str = Field(min_length=1)
    facts: list[str]
    characters: list[str]
    timeline: list[str]


class CutConflict(Schema):
    earlier_shot_id: str
    later_shot_id: str
    earlier_quote: str = Field(min_length=4, max_length=220)
    later_quote: str = Field(min_length=4, max_length=220)
    kind: Literal["fact_reversal", "presentation_change", "omitted_transition", "uncertain"] = "uncertain"


class CreativeIssue(Schema):
    severity: Literal["blocker", "major", "minor"]
    category: Literal["editorial", "timing", "identity", "execution", "continuity"] = "editorial"
    location: str = Field(min_length=1, max_length=160)
    evidence: str = Field(min_length=1, max_length=500)
    fix: str = Field(min_length=1, max_length=500)
    cut_conflict: CutConflict | None = None
    reference_asset_id: str | None = Field(default=None, max_length=200)

    @field_validator("category", mode="before")
    @classmethod
    def normalize_category(cls, value):
        if not isinstance(value, str):
            return value
        value = value.strip().lower()
        # These are the three editorial assessment dimensions, never technical aliases.
        return "editorial" if value in {"audience_appeal", "watchability", "craft"} else value


class EpisodeRevision(Schema):
    number: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1)
    synopsis: str | None = Field(default=None, min_length=1)
    script: str | None = Field(default=None, min_length=1)
    hook: str | None = Field(default=None, min_length=1)
    cliffhanger: str | None = None


class CandidateRevision(Schema):
    candidate_id: str = Field(min_length=1)
    rationale: str | None = Field(default=None, min_length=1)
    episodes: list[EpisodeRevision] = Field(default_factory=list, max_length=100)


class ScriptRevision(Schema):
    """Only changed script fields; omitted fields are retained from the complete draft."""
    patches: list[CandidateRevision] = Field(max_length=3)


class CreativeAssessment(Schema):
    dimension: Literal["audience_appeal", "watchability", "craft"]
    level: Literal["strong", "needs_improvement"]
    evidence: str = Field(min_length=1, max_length=400)
    fix: str = Field(default="", max_length=400)


QUALITY_DIMENSIONS = {"audience_appeal": "吸引力", "watchability": "观赏性", "craft": "创作质量"}
TECHNICAL_CATEGORIES = {"timing", "identity", "execution", "continuity"}

# 仅分类契约扩展，审阅内容和标准不变；保留此前已付费结果及未知 POST 的缓存身份。
# Extend only the classification contract, retaining review content and criteria, previously paid
# results and cache identities for unknown POSTs.
LEGACY_REVIEW_CATEGORY_GUIDANCE = (
    "execution（动作/素材不可执行）。视频生成前仍存在 blocker，或 timing/identity/execution 的 major，")
REVIEW_CATEGORY_GUIDANCE = (
    "execution（动作/素材不可执行）、continuity（跨镜头动作/空间/道具连续性冲突）。\n"
    "视频生成前仍存在 blocker，或 timing/identity/execution/continuity 的 major，")


def legacy_creative_review_prompt(prompt):
    return prompt.replace(REVIEW_CATEGORY_GUIDANCE, LEGACY_REVIEW_CATEGORY_GUIDANCE)


class DirectionCheck(Schema):
    direction_id: str = Field(min_length=1, max_length=80)
    status: Literal["resolved", "unresolved"]
    evidence: str = Field(min_length=1, max_length=500)
    # 模型有时随复查证据返回可执行建议；保留并用于下一轮，不应因此拒绝整稿。
    # Models may return actionable suggestions with recheck evidence; retain them for the next round
    # rather than rejecting the whole draft.
    fix: str = Field(default="", max_length=500)


class CreativeReview(Schema):
    issues: list[CreativeIssue] = Field(max_length=12)
    # 兼容已经保存的仅 issues 审稿结果；新提示词要求完整三维评价。
    # Support saved issues-only reviews; new prompts require a complete three-dimensional evaluation.
    assessments: list[CreativeAssessment] = Field(default_factory=list, max_length=3)
    # 普通审稿和历史缓存不需要此字段；定向修复复查逐项核对输入中的方向。
    # Ordinary reviews and historical caches do not need this field; targeted rechecks verify each
    # input direction.
    direction_checks: list[DirectionCheck] = Field(default_factory=list, max_length=360)

    @property
    def optimization_issues(self):
        return self.issues + [
            CreativeIssue(severity="major", location=QUALITY_DIMENSIONS[a.dimension],
                          evidence=a.evidence, fix=a.fix)
            for a in self.assessments if a.level == "needs_improvement" and a.fix.strip()]

    @property
    def incomplete_assessments(self):
        """Technical reviews retain optional commentary without inventing fixes."""
        return [a for a in self.assessments if a.level == "needs_improvement" and not a.fix.strip()]

    @property
    def blocking(self):
        return [issue for issue in self.optimization_issues if issue.severity in {"blocker", "major"}]


class ShotVisualPatch(Schema):
    """模型仅提出局部拍法；回显的台词、时长及运行状态不参与合并。

    Models propose only local filming changes; exclude echoed dialogue, duration and runtime state
    from merging.
    """
    model_config = ConfigDict(extra="ignore")
    shot_id: str = Field(validation_alias=AliasChoices("shot_id", "id"))
    direction_ids: list[str] = Field(default_factory=list, max_length=360)
    visual: str | None = Field(default=None, min_length=1)
    camera: str | None = Field(default=None, min_length=1)
    start_state: str | None = None
    end_state: str | None = None
    continuity: Literal["cut", "continue"] | None = None
    beat: str | None = Field(default=None, min_length=1)
    sound: str | None = None
    speech_beats: list[SpeechBeat] | None = Field(default=None, max_length=200)
    subtitle_cues: list[Cue] | None = Field(default=None, max_length=200)
    asset_ids: list[str] | None = Field(default=None, min_length=1)
    asset_variants: dict[str, int] | None = None


class StoryboardVisualRepair(Schema):
    patches: list[ShotVisualPatch] = Field(max_length=360, validation_alias=AliasChoices("patches", "shots"))


def context(project, *, include_source=False):
    selected = next((c for c in project.candidates if c.id == project.selected_script), None)
    source = project.brief.source
    return json.dumps({
        "content_language": project.brief.content_language,
        "output_language": "English" if project.brief.content_language == "en" else "简体中文",
        "title": project.brief.title, "requirements": project.brief.requirements,
        "style": project.brief.style, "episodes": project.brief.episodes,
        "episode_seconds": project.brief.episode_seconds,
        "shot_seconds": project.brief.shot_seconds,
        "ratio": project.brief.ratio, "resolution": project.brief.resolution,
        "voiceover": project.brief.voiceover, "native_audio": project.brief.native_audio,
        "ambient_audio": project.brief.delivery.ambient_audio,
        "creative_direction": {"title": selected.title, "rationale": selected.rationale} if selected else None,
        **({"original_source_excerpt": (source if len(source) <= 2400 else
                                       source[:1800] + "\n[…]\n" + source[-600:]),
            "original_source_truncated": len(source) > 2400} if include_source else {}),
    }, ensure_ascii=False)


def script_anchors(project):
    """保留首集设定与最近三集完整剧情，不把全剧正文重复加入每次请求。

    Retain first-episode settings and complete plots from the latest three episodes instead of
    repeating the entire script per request.
    """
    return [{"id": c.id, "title": c.title, "rationale": c.rationale,
             "first_episode": c.episodes[0].model_dump(),
             "previous": [e.model_dump() for e in c.episodes[-3:]]}
            for c in project.candidates]


SCRIPT_OPTIONS_SCOPE_GUIDANCE = (
    "\n三个候选的 episodes 都必须是仅一个元素的数组，number 都为 1；候选序号不是集号。"
    "\n不要在同一候选内输出三个代表场景或第 2、3 集。代表场景分别放在三个候选各自的唯一首集里。"
)


def script_options_prompt(project, source, notes):
    return render("production/script_options.md", request=context(project), episodes=project.brief.episodes,
                  source=source, notes=json.dumps(notes, ensure_ascii=False)) + SCRIPT_OPTIONS_SCOPE_GUIDANCE


def script_prompt(project, source, number=1, anchors=None, notes=None, *, option=None):
    body = render("production/script.md", request=context(project), episodes=project.brief.episodes,
                  episode_seconds=project.brief.episode_seconds, source=source, number=number,
                  anchors=json.dumps(script_anchors(project) if anchors is None else anchors, ensure_ascii=False),
                  notes=json.dumps(notes or [], ensure_ascii=False),
                  script_goal=("把用户选中的方向扩写为当前集的完整可制作剧本。" if option else
                               "把原文改编成三个有明显差异、可执行的短视频剧本候选。"),
                  script_scope=(f"返回一个分集对象，number={number}。承接下列已验收的人物设定及前集结尾："
                                if option else f"每个候选的 episodes 只含当前这一集，number={number}。首集建立候选 id、标题和方向；\n"
                                "之后严格复用下面的 id、标题、rationale 与人物设定，承接此前结尾："),
                  script_compare="" if option else "三个方向比较、",
                  script_mechanism=("沿用选定方案的叙事机制、核心选择、信息揭示和场景表达；" if option else
                                    "三个方案按题材选择不同叙事机制，核心选择、信息揭示和场景表达须有实质差异；"),
                  script_output="再输出本集的一份完整剧本。" if option else "再输出三个候选。")
    if option is not None:
        body = (
            "用户已选择以下初稿。遵循其中的创作方向和全剧走向，沿用通过验收的前集设定；"
            "保留开场承诺和结尾兑现，发现不可执行细节时用等效拍法实现。"
            "只输出当前集 EpisodeScript 对应的字段 number、title、synopsis、script、hook、cliffhanger，"
            "不要输出 candidates、episodes 或其他候选。\n" + option.model_dump_json() + "\n" + body)
    return body + "\n" + render("production/directing.md") + genre_guidance()


def discover_prompt(project, notes=None):
    scripts = [e.script.model_dump() for e in project.episodes]
    return render("production/discover.md", request=context(project, include_source=True), scripts=json.dumps(scripts, ensure_ascii=False),
                  notes=json.dumps(notes or [], ensure_ascii=False)) + DISCOVERY_SCOPE


def storyboard_prompt(project, episode, start=1, batch_size=None, notes=None, video_constraints=None):
    count = project.brief.episode_seconds // project.brief.shot_seconds
    batch_size = batch_size or count
    assets = [asset_prompt_context(a, variants=True, include_form=True) for a in planning_assets(project, episode)]
    result = render("production/storyboard.md", request=context(project, include_source=True), number=episode.script.number,
                  script=episode.script.model_dump_json(), assets=json.dumps(assets, ensure_ascii=False),
                  count=count, start=start, end=start + batch_size - 1, duration=project.brief.shot_seconds,
                  notes=json.dumps(notes or [], ensure_ascii=False),
                  video_constraints=json.dumps(video_constraints or {}, ensure_ascii=False),
                  history=json.dumps([s.model_dump(include={'order', 'visual', 'camera', 'start_state', 'end_state', 'continuity', 'beat', 'sound',
                                                          'narration', 'narration_start', 'audio_source', 'speech_plan', 'asset_ids', 'asset_variants'})
                                      for s in episode.shots[-12:]], ensure_ascii=False)) + "\n" + render("production/directing.md") + genre_guidance()
    if any(a.get("appearance_revision") for a in assets):
        result += "\n" + VISUAL_REVISION_RULE
    quality = project.script_quality.get(project.selected_script, {}).get(str(episode.script.number), {})
    if (quality.get("script_fingerprint") == hashlib.sha256(episode.script.model_dump_json().encode()).hexdigest()
            and quality.get("status") == "review"):
        result += (
            "\n剧本创作意见（待复核，不是新增要求）："
            + json.dumps({"suggestions": quality.get("suggestions", []),
                          "review_pending": quality.get("review_pending", False)}, ensure_ascii=False)
            + "\n先结合当前完整剧本核查原问题是否成立，仅处理当前真实问题。"
            "优先用明确空间锚点、镜内节拍和可见动作落实；不照搬旧 fix，不恢复已删除动作，"
            "不得改变用户固定内容或声音设置。已成立表达保留，相互矛盾的建议按用户要求裁决。")
    from app.server.service.reference_prompt_service import variant_labels
    angles = {a.id: variant_labels(a.kind, form=bool(a.form))[:project.brief.variants_per_asset]
              for a in planning_assets(project, episode) if not a.cast}
    return result + TAKE_DIRECTION + ANGLE_GUIDE + json.dumps(angles, ensure_ascii=False)


class PromptItem(Schema):
    shot_id: str
    prompt: str = Field(min_length=1, max_length=1800)
    # 有些模型会回显输入时长；由阶段编排核对，不能覆盖已确认的镜头安排。
    # Some models echo input durations; stage orchestration verifies them without overriding confirmed
    # shot arrangements.
    duration: int | None = Field(default=None, strict=True, ge=1, le=3600)


class PromptResult(Schema):
    prompts: list[PromptItem] = Field(min_length=1)


class NarrationRevision(Schema):
    narration: str = Field(min_length=1, max_length=200)


def narration_revision_prompt(project, episode, shot, target_seconds=None, *, feedback=""):
    neighbors = [s.model_dump(include={"order", "beat", "narration"})
                 for s in episode.shots if abs(s.order - shot.order) == 1]
    target = target_seconds or voice_window(shot) * 0.85
    measured = shot.voice.get("seconds")
    budget = narration_budget(shot.narration, target, measured)
    return render("production/narration_revision.md", request=context(project),
                  context=json.dumps({"shot_id": shot.id, "order": shot.order,
                                      "当前待压缩旁白": shot.narration,
                                      "由画面保留、不必重复朗读": shot.visual,
                                      "相邻镜头仅用于核对上下文、不得改写": neighbors}, ensure_ascii=False),
                  duration=round(voice_window(shot), 2), target_seconds=round(target, 2),
                  max_units=budget["max_units"], measured_seconds=measured or "尚未实测", feedback=feedback or "无")


def execution_prompt(project, episode, context_episode=None):
    from app.server.service.storyboard_capability_service import camera_image_text, image_instruction_text

    neighbors = {s.order: s for s in (context_episode or episode).shots}
    def boundary(order):
        shot = neighbors.get(order)
        return shot.model_dump(include={"order", "visual", "camera", "start_state", "end_state", "continuity",
                                        "beat", "narration", "asset_ids"}) if shot else None
    def visual_assets(shot):
        bound = [a for a in project.assets if a.id in shot.asset_ids]
        return [asset_prompt_context(a, fields=("name", "invariants")) for a in project.assets
                if a.id in shot.asset_ids or related_form_revision(a, bound)]
    shots = [{'shot_id': s.id, 'duration': s.duration,
                     'visual': image_instruction_text(s.visual, project.assets),
                     'camera': camera_image_text(s, project.assets),
                     'start_state': image_instruction_text(s.start_state, project.assets),
                     'end_state': image_instruction_text(s.end_state, project.assets), 'continuity': s.continuity,
                     'previous_shot': boundary(s.order - 1), 'next_shot': boundary(s.order + 1),
                     'beat': s.beat, 'sound': s.sound, 'narration': s.narration,
                     'speech_plan': [line.model_dump() for line in s.speech_plan] if s.speech_plan is not None else None,
                     'speech_beats': [beat.model_dump() for beat in s.speech_beats],
                     'dialogue': s.narration if project.brief.native_audio else "",
                     'assets': visual_assets(s)} for s in episode.shots]
    result = render("production/execution.md", request=context(project), shots=json.dumps(shots, ensure_ascii=False))
    result += "\n" + render("production/directing.md") + genre_guidance()
    if any(a.get("appearance_revision") for s in shots for a in s["assets"]):
        result += "\n" + VISUAL_REVISION_RULE
    return result + TAKE_DIRECTION
