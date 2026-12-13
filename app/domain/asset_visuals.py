# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""The active visual setting, separate from image framing and narrative text."""


VISUAL_REVISION_RULE = (
    "素材 appearance_revision 是当前视觉设定：只对该素材对应的主体和形态阶段生效。"
    "与旧剧本文字或旧镜头冲突时，按这份设定更新该阶段出镜的造型、视觉动作与起止状态；"
    "镜头从初态演变到终态时，把终态设定写入演变结果，即使首帧没有绑定终态素材。"
    "保留剧情因果、其他形态、台词与声音计划。参考图的取景不限定视频机位。"
)

VARIANT_IDENTITY_VERSION = 2
FACE_IDENTITY_REGIONS = ("head_outline", "eyes_and_brow", "nose_and_mouth", "jaw")


def requires_variant_identity(asset, record):
    return asset.kind == "character" and not (record.get("reference_contract") or {}).get("variant_brief")


def variant_master_source(master):
    return {key: master[key] for key in ("file", "sha256", "mock") if master.get(key)} or (
        {"url": master["url"]} if master.get("url") else {})


def human_accepted_reference(asset, record):
    """An editorial decision applies only to the explicitly confirmed master."""
    source = variant_master_source(record)
    accepted = asset.preparation.get("accepted_reference")
    return bool(not asset.cast and asset.approved and record.get("status") == "ready"
                and source and source == variant_master_source(asset.reference)
                and (accepted is None or source == accepted))


def appearance_revision(asset, reference=None):
    """Read approved or pending production intent without changing the image's receipt."""
    if override := asset.preparation.get("appearance_override"):
        return override
    reference = asset.reference if reference is None else reference
    if reference.get("status") != "ready" or reference.get("imported"):
        return ""
    contract = reference.get("reference_contract") or {}
    frame = contract.get("frame") or {}
    if frame.get("appearance_revision") is not None:
        return frame["appearance_revision"]
    # Older images stored the request and effective single frame but did not separate
    # portable appearance changes. Scope those old inputs to their own asset.
    feedback = contract.get("revision_feedback") or reference.get("revision_feedback")
    if not feedback:
        return ""
    return "；".join(dict.fromkeys(filter(None, [feedback.strip(), frame.get("subject", "")])))


def variant_comparison_failed(record):
    review = record.get("visual_review") or {}
    return bool(review.get("identity_reference") and any(
        check.get("status") == "issue" and not check.get("sample_id", "").endswith(":master")
        for check in review.get("checks", [])))


def variant_rejected(asset, record):
    """Only current, positively verified character variants may replace the master."""
    if variant_comparison_failed(record):
        return True
    if not requires_variant_identity(asset, record) or record.get("mock"):
        return False
    source = variant_master_source(asset.reference)
    review = record.get("visual_review") or {}
    return (variant_master_rejected(asset) or bool(asset.preparation.get("appearance_override"))
            or not source or review.get("identity_reference") != source
            or review.get("identity_version") != VARIANT_IDENTITY_VERSION or review.get("status") != "sampled")


def variant_master_rejected(asset):
    return (asset.kind == "character" and not asset.approved
            and (asset.reference.get("visual_review") or {}).get("status") == "review")


def variant_has_pending_request(record):
    return record.get("status") in {"submitting", "generated", "adapting", "repairing"}


def variant_batch_deferred(asset):
    # A failed visual review must not trigger a text-only redraw, but receipts
    # already submitted still need to be recoverable.
    return variant_master_rejected(asset) and not any(map(variant_has_pending_request, asset.variants))


def variants_complete(asset, count):
    return bool(asset.cast) or variant_batch_deferred(asset) or (
        len(asset.variants) == count and all(v.get("status") == "ready" for v in asset.variants))


def shot_asset_image(asset, index):
    if index is not None:
        variant = asset.variants[index]
        if not variant_rejected(asset, variant):
            return variant
    return asset.reference


def asset_prompt_context(asset, *, fields=("id", "kind", "name", "description", "invariants"), variants=False,
                         include_form=False):
    result = asset.model_dump(include=set(fields))
    revision = appearance_revision(asset)
    contract = asset.reference.get("reference_contract") or {}
    if asset.form and (include_form or revision):
        result["form"] = (contract.get("form") if asset.reference.get("status") == "ready" else None
                          ) or asset.form.model_dump()
    if revision:
        result["appearance_revision"] = revision
        anchors = (contract.get("frame") or {}).get("must_keep")
        if "invariants" in result and anchors:
            result["invariants"] = "；".join(anchors)
    if variants:
        result["variants"] = [{"index": i, "label": v.get("label"),
                               **({"visual_direction": direction} if (direction := (v.get(
                                   "reference_contract") or {}).get("variant_brief")) else {})}
                              for i, v in enumerate(asset.variants)
                              if v.get("status") == "ready" and not variant_rejected(asset, v)]
    return result


def related_form_revision(asset, bound_assets):
    """A transformation's final appearance can be relevant without a final-form first frame."""
    return bool(asset.form and appearance_revision(asset) and any(
        bound.form and bound.form.identity == asset.form.identity for bound in bound_assets))
