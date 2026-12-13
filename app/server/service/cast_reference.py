# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Build a compact visual input without dropping characters at provider limits."""
import base64
import hashlib
import json

from app.domain.asset_visuals import human_accepted_reference, variant_master_source
from app.server.service.async_io import run_io
from app.storage.errors import Conflict

CAST_REFRESH_REASON = "角色原图已更新或群像待复核，请先处理受影响的群像"
CAST_REVIEW_REQUIRED = "群像尚未通过当前角色原图的对照。请在参考素材区查看群像的复核结果，处理后再继续。"
CAST_VISION_REQUIRED = "群像复核需要支持图片输入的文本模型。请在制作设置中切换模型后继续。"
CAST_IMAGE_REQUIRED = "群像重建需要支持参考图输入的图片模型。请在制作设置中切换模型后继续。"
CAST_REQUEST_UNRESOLVED = "群像图片请求结果待核实。请在参考素材区处理原请求；系统不会自动重复提交。"
CAST_REQUEST_FAILED = "群像图片生成失败。请在参考素材区查看原因并修改受影响的群像。"
CAST_COMPARISON_VERSION = 2


def cast_sources(project, asset):
    assets = {item.id: item for item in project.assets if item.kind == "character"}
    if len(set(asset.cast)) != len(asset.cast) or len(asset.cast) < 2:
        raise Conflict(f"「{asset.name}」的群像角色名单无效")
    result = {}
    for identity in asset.cast:
        member = assets.get(identity)
        if not member or member.reference.get("status") != "ready" or (
                not member.reference.get("file") and not member.reference.get("mock")):
            raise Conflict(f"「{asset.name}」需先生成或归档角色「{member.name if member else identity}」的参考图")
        result[identity] = member
    return result


def cast_snapshot(members):
    return [{"id": identity, "name": asset.name, **variant_master_source(asset.reference)}
            for identity, asset in members.items()]


def cast_confirmation_key(project, asset):
    """Bind an explicit human decision to these pixels and this ordered set of approved sources."""
    record = asset.reference
    if not asset.cast or record.get("status") != "ready" or not record.get("file") or record.get("mock"):
        return None
    try:
        members = cast_sources(project, asset)
    except Conflict:
        return None
    sources = cast_snapshot(members)
    if (not all(member.approved for member in members.values())
            or (record.get("reference_contract") or {}).get("cast") != sources):
        return None
    value = json.dumps([asset.id, variant_master_source(record), sources], sort_keys=True, ensure_ascii=False)
    return "cast:" + hashlib.sha256(value.encode()).hexdigest()


def human_accepted_production_reference(project, asset, record):
    if not asset.cast:
        return human_accepted_reference(asset, record)
    key = asset.reference.get("cast_manual_approval")
    return bool(asset.approved and key and key == cast_confirmation_key(project, asset)
                and record.get("status") == "ready"
                and variant_master_source(asset.reference) == variant_master_source(record))


def cast_reference_state(project, asset):
    """Describe whether a saved group still matches its actual source images."""
    record = asset.reference
    if not asset.cast or (project.mode == "mock" and record.get("mock")):
        return "current"
    if record.get("status") != "ready":
        return "unfinished"
    try:
        snapshot = cast_snapshot(cast_sources(project, asset))
    except Conflict:
        return "sources"
    if (record.get("reference_contract") or {}).get("cast") != snapshot:
        return "stale"
    if (key := record.get("cast_manual_approval")) and asset.approved and key == cast_confirmation_key(project, asset):
        return "current"
    review = record.get("visual_review") or {}
    if (review.get("status") == "sampled" and review.get("visible_count") == len(asset.cast)
            and review.get("cast_reference") == snapshot):
        return "current"
    return "unverified" if review else "unreviewed"


def cast_refresh_targets(project):
    """Only schedule useful work; an unchanged negative review needs a user revision."""
    approved = {asset.id for asset in project.assets if asset.approved}
    targets = []
    for asset in project.assets:
        if not asset.cast or not set(asset.cast) <= approved:
            continue
        state = cast_reference_state(project, asset)
        if (state in {"stale", "unreviewed"} or (asset.approved and state == "unverified")
                or (state == "unfinished" and asset.preparation.get("cast_refresh")
                    and not cast_refresh_block(asset))):
            targets.append(asset)
    return targets


def cast_refresh_block(asset):
    if not asset.preparation.get("cast_refresh"):
        return None
    record = asset.reference
    if record.get("status") == "submitting" and not record.get("url"):
        return CAST_REQUEST_UNRESOLVED
    if record.get("status") == "failed":
        return CAST_REQUEST_FAILED
    return None


def cast_input_groups(values, max_images):
    """Keep each tile large while staying within the selected image model's input limit."""
    values = list(values)
    count = len(values)
    boards = min(max(1, max_images), max(1, count // 2))
    return [values[i * count // boards:(i + 1) * count // boards] for i in range(boards)]


def cast_prompt(asset, members, limit, max_images=1, *, include_feedback=True):
    groups = cast_input_groups(range(1, len(members) + 1), max_images)
    mapping = "；".join(f"输入图 {index} 的格子对应成图第 {group[0]} 至 {group[-1]} 位"
                       for index, group in enumerate(groups, 1))
    prompt = (
        f"每张输入都是角色对照板，按从左到右、从上到下读取。{mapping}。"
        f"生成同一个连续空间里的单张群像，严格{len(members)}位，每位只出现一次，依照编号横向排开。"
        "每一位都当成已有角色移入同一场景，脸与身体均来自自己的格子。"
        "逐格保留实际可见的额头、眉眼、耳、鼻口、下颌、头颈姿势、体型、承重肢体和尾翼。"
        "画面要求中的名字只作称呼，造型以格子实图为准；没有的长鼻、兽耳、吻、羽毛或角不要添加。"
        "不要画回原始动物、换成泛用人脸或交换不同格子的姿态。"
        "全身入镜，相邻主体、手和尾留出可辨空隙；边缘光之外，额头、眼鼻口与胸腹也必须可读。"
        "不要复制输入格线、源背景、文字、分屏或水印。"
        f"\n群像画面：{asset.visual_prompt}\n保留：{asset.invariants}")
    if include_feedback and asset.feedback.strip():
        prompt += f"\n本次要求：{asset.feedback}"
    # Never truncate the character roster or creative requirements silently.
    if len(prompt) > limit:
        raise Conflict(f"「{asset.name}」的群像画面要求超出所选图片模型提示词上限，请精简描述")
    return prompt


async def cast_board(media, records):
    """Use ffmpeg already shipped with the media pipeline; one tile per actual source."""
    files = [await media.path_async(record["file"]) for record in records]
    count = len(files)
    columns = min(count, 4)
    cell = 512
    filters = [f"[{i}:v]scale={cell}:{cell}:force_original_aspect_ratio=decrease,"
               f"pad={cell}:{cell}:(ow-iw)/2:(oh-ih)/2:color=0x282828,setsar=1[v{i}]"
               for i in range(count)]
    layout = "|".join(f"{i % columns * cell}_{i // columns * cell}" for i in range(count))
    filters.append("".join(f"[v{i}]" for i in range(count))
                   + f"xstack=inputs={count}:layout={layout}:fill=0x282828[out]")
    output = media.new(".jpg")
    try:
        await media.run(*(arg for file in files for arg in ("-i", file)), "-filter_complex_threads", "1",
                        "-filter_complex", ";".join(filters), "-map", "[out]", "-frames:v", "1", "-q:v", "2", output)
        return "data:image/jpeg;base64," + base64.b64encode(await run_io(output.read_bytes)).decode("ascii")
    finally:
        output.unlink(missing_ok=True)
