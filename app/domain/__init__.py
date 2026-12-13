# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""领域公共导出，兼容既有导入；实体、值与操作命令各自维护。

Common domain exports compatible with existing imports; maintain entities, values and commands
separately.
"""
from app.domain.values import Schema, Stage, uid
from app.domain.entities import (
    Brief, EpisodeScript, ScriptCandidate, ScriptResult, AssetSpec, Discovery,
    Asset, Shot, ShotPlan, Episode, Project, SpeechLine,
)
from app.domain.commands import (
    Submit, Decision, ReferenceOptimization, SelectScript, ScriptRevision, Recovery, Cue, PostProcess, Retry,
    ImportReference, BudgetUpdate, NarrationUpdate, EpisodeNarrationUpdate, NarrationVoiceUpdate, CheckVideo, DialogueReview,
)

__all__ = [
    "Schema", "Stage", "uid", "Brief", "EpisodeScript", "ScriptCandidate",
    "ScriptResult", "AssetSpec", "Discovery", "Asset", "Shot", "ShotPlan",
    "Episode", "Project", "Submit", "Decision", "ReferenceOptimization", "SelectScript", "Recovery",
    "Cue", "PostProcess", "Retry", "ImportReference", "BudgetUpdate", "NarrationUpdate", "CheckVideo",
    "SpeechLine", "DialogueReview", "ScriptRevision", "EpisodeNarrationUpdate", "NarrationVoiceUpdate",
]
