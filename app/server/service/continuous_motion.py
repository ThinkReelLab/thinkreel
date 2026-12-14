# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Keep requests for continuous on-screen changes out of the still montage route."""
import re

from app.domain.asset_visuals import asset_prompt_context


def motion_target(project, shot):
    """Only use a confirmed, unambiguous terminal form of the subject in this shot."""
    forms = [a for a in project.assets if a.id in shot.asset_ids and a.approved and a.kind == "character"
             and a.form and a.reference.get("status") == "ready" and a.reference.get("file")]
    pairs = [(start, end) for start in forms for end in forms
             if start.form.stage == "start" and end.form.stage in {"target", "interrupted"}
             and start.form.identity == end.form.identity]
    return pairs[0][1] if len(pairs) == 1 else None


def motion_target_instruction(asset):
    context = asset_prompt_context(asset, fields=("name",), include_form=True)
    silhouette = context.get("form", {}).get("silhouette", asset.form.silhouette)
    details = "；".join(dict.fromkeys(filter(None, (silhouette, context.get("appearance_revision")))))
    return (f"终态参考「{asset.name}」：{details}。"
            "最后的动作须保留其头脸、全身轮廓与标志性结构；只延续其造型，不照搬参考图背景、机位或静止姿势。")


def wants_continuous_motion(direction):
    text = direction.casefold()
    if re.search(r"(?:(?:禁止|不要|不能|避免|别再|不用|拒绝|不做|不是)\s*(?:再\s*)?"
                 r"(?:采用|使用|用)?\s*(?:逐段|分段)?\s*(?:硬切|快切|静帧|图片切换|幻灯片)|"
                 r"(?:no|without|avoid)\s+(?:any\s+)?(?:hard cuts?|slideshows?))", text):
        return True
    if re.search(r"(?:采用|使用|逐段|改成|做成|用|改用)\s*(?:逐段|分段)?\s*(?:硬切|快切|蒙太奇)", text):
        return False
    continuous = re.search(r"连贯|流畅|连续|一镜到底|single take|seamless|continuous|fluid", text)
    subject_change = re.search(r"进化|形变|变形|变身|演变|生长|重组|转化|蜕变|老化|"
                               r"transform|morph|evolv|evolution|metamorph|growth", text)
    return bool(continuous and subject_change)


def take_challenge(project, shot):
    """Identify shots worth piloting from their own action/bindings, not the project genre."""
    bound = [a for a in project.assets if a.id in shot.asset_ids]
    action = f"{shot.beat} {shot.visual}"
    if wants_continuous_motion(action) and re.search(
        r"进化|形变|变形|变身|演变|生长|重组|转化|蜕变|老化|transform|morph|evol|growth|metamorph", action, re.I
    ):
        return "motion"
    if any(a.cast for a in bound):
        return "cast"
    return ""


def first_takes(project, shots):
    # Never move a continuation ahead of its predecessor. Ordinary dialogue and
    # already running individual-shot operations keep their original execution path.
    choices = [(s, take_challenge(project, s)) for s in shots if s.continuity == "cut"
               and s.preflight.get("status") != "blocked" and not s.remote.get("poll_issue")
               and s.remote.get("status") not in {"failed", "submitting"}]
    pilots = {}
    for shot, kind in choices:
        if kind and (kind not in pilots or kind == "cast" and shot.order == shots[-1].order):
            pilots[kind] = shot
    return pilots


TAKE_ADJUSTMENTS = {
    "keep_action_visible": "保持原定机位与景别，调整构图留白让关键动作部位在变化时持续可见。",
    "show_intermediate_motion": "沿已定动作在同一空间呈现受力、过渡和结果，让中间过程可见，不用姿势跳切替代。",
    "separate_figures": "按已定站位错开主体轮廓，避免人物相互遮挡，保留全体共同动作。",
}


def take_adjustment(pilot, kind):
    review = pilot.clip.get("first_take_review", {})
    if review.get("status") != "review":
        return None
    allowed = {"keep_action_visible", "show_intermediate_motion"} if kind == "motion" else {"separate_figures"}
    return next((c["adjustment"] for c in review.get("checks", [])
                 if c.get("status") == "issue" and c.get("sample_id", "").startswith("take_")
                 and c.get("evidence") and c.get("adjustment") in allowed), None)


MOTION_DIRECTION = (
    "在同一主体、同一空间轴内用真实画内动作呈现变化。按镜长分配两到三个可看清的因果节拍："
    "触发与承接、结构在原位置连续改变、用变化后的结构完成一个可见动作。"
    "每个关键变化保持关键部位可见，显示中间运动与接触反馈；保留身份和空间锚点。"
    "一条主运镜为动作让位，勿用摇移、变焦、闪白或叠化替代变形，不切换静态姿势。"
    "环境若需压缩时间，用固定地标旁逐渐变化的地貌、光线或植被表达，速度可递增。"
    "收幅承接上一刻的环境和光线，主体继续表演。"
)


class MotionDurationMismatch(ValueError):
    pass


async def inspect_motion(media, artifact, seconds):
    """Find clear cuts and long holds; this signal alone cannot prove biological motion."""
    path = await media.path_async(artifact["file"])
    if abs(await media.duration(path) - seconds) > .15:
        raise MotionDurationMismatch("动态候选时长与原镜头不一致")
    limit = min(1.5, seconds * .30)
    report = await media.run(
        "-i", path, "-an", "-filter_threads", 1, "-vf",
        f"scale=288:-2,freezedetect=n=-48dB:d={limit},select='gt(scene,0.55)',showinfo",
        "-f", "null", "-", capture=True,
    )
    cuts = [float(t) for t in re.findall(r"pts_time:([\d.]+)", report)]
    holds = [float(t) for t in re.findall(r"freeze_start:\s*([\d.]+)", report)]
    return {"possible_cuts": cuts, "long_holds": holds}
