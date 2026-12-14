# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Verdicts grounded in actual sampled images, separate from text preflight."""
from typing import Literal

from pydantic import Field

from app.domain.values import Schema


class IdentityFeature(Schema):
    region: Literal["head_outline", "eyes_and_brow", "nose_and_mouth", "jaw"]
    status: Literal["clear", "issue", "uncertain"]
    evidence: str = Field(min_length=1, max_length=280)


class VisualCheck(Schema):
    sample_id: str = Field(min_length=1, max_length=100)
    status: Literal["clear", "issue", "uncertain"]
    evidence: str = Field(min_length=1, max_length=500)
    fix: str = Field(default="", max_length=500)
    identity_features: list[IdentityFeature] = Field(default_factory=list, max_length=4)


class VisualReview(Schema):
    checks: list[VisualCheck] = Field(min_length=1, max_length=12)

    @classmethod
    def recover_feature_annotations(cls, value):
        """Strip only known surplus annotations; preserve evidence and verdicts."""
        if not isinstance(value, dict) or not isinstance(value.get("checks"), list):
            return None
        from copy import deepcopy
        data = deepcopy(value)
        changed = False
        for check in data["checks"]:
            features = check.get("identity_features") if isinstance(check, dict) else None
            if not isinstance(features, list):
                continue
            for feature in features:
                if isinstance(feature, dict) and {"region", "status", "evidence"} <= feature.keys():
                    for key in ("fix", "status_note"):
                        if key in feature and isinstance(feature[key], str):
                            del feature[key]
                            changed = True
        return cls.model_validate(data) if changed else None


class TakeCheck(VisualCheck):
    adjustment: Literal["none", "keep_action_visible", "show_intermediate_motion", "separate_figures"] = "none"


class TakeReview(VisualReview):
    checks: list[TakeCheck] = Field(min_length=1, max_length=12)


class CastReview(VisualReview):
    visible_count: int = Field(ge=0, le=100)
