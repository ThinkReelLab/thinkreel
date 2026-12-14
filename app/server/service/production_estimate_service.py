# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Estimate the whole production from recorded costs and work still to submit."""
import math
from app.domain.production_scope import needed_variant_slots

from app.domain.narration import needs_voice, generated_audio
from app.server.service.budget_service import budget_totals
from app.model.text_tasks import script_output_limit, storyboard_batch_size


def production_estimate(project, catalog):
    brief = project.brief
    costs = budget_totals(project)
    committed = costs["known_cny"] + costs["estimated_cny"]
    remaining = {"image": 0.0, "video": 0.0, "speech": 0.0, "text": 0.0}
    unknown = set()
    assumptions = set()
    try:
        _, text_spec = catalog.choose("text", brief)
        storyboard_size = storyboard_batch_size(text_spec)
    except ValueError:
        storyboard_size = 1

    def priced(kind, units, model_id=None):
        if units <= 0:
            return
        try:
            if model_id:
                if model_id not in catalog.models or catalog.models[model_id].kind != kind:
                    raise ValueError("模型不存在或类型不匹配")
                spec = catalog.models[model_id]
                if catalog.mode == "real" and not catalog.configured(spec):
                    raise ValueError("模型未配置")
            else:
                _, spec = catalog.choose(kind, brief)
            price = (spec.price_for_resolution(brief.resolution, generated_audio(brief, spec))
                     if kind == "video" else spec.unit_price)
            if price <= 0:
                unknown.add(kind)
                return
            remaining[kind] += units * price
        except ValueError:
            unknown.add(kind)

    def image(record):
        if record.get("status") not in {"ready", "submitting", "generating", "saving"} and not record.get("url"):
            priced("image", 1)

    if not project.assets:
        unknown.add("assets")
    slots = needed_variant_slots(project)
    for asset in project.assets:
        image(asset.reference)
        for index in slots.get(asset.id, ()):
            record = asset.variants[index] if index < len(asset.variants) else {}
            image(record)

    planned_shots = brief.episode_seconds // brief.shot_seconds
    episodes = {episode.script.number: episode for episode in project.episodes}
    storyboard_calls = prompt_calls = review_calls = 0
    for number in range(1, brief.episodes + 1):
        episode = episodes.get(number)
        shots = episode.shots if episode else []
        missing = max(0, planned_shots - len(shots))
        priced("video", missing * brief.shot_seconds)
        if missing and brief.voiceover:
            # Until narration exists, use the shared timing policy's three spoken
            # units/sec (English words are estimated at five characters each).
            chars_per_second = 7.5 if brief.content_language == "en" else 3
            priced("speech", missing * brief.shot_seconds * chars_per_second / 1000)
            assumptions.add("narration")
        for shot in shots:
            if not shot.clip and not shot.remote:
                priced("video", shot.duration, shot.request.get("_model_id"))
            if needs_voice(shot, brief) and not shot.voice:
                priced("speech", len(shot.narration) / 1000,
                       shot.voice_config.model_code if shot.voice_config else None)
        storyboard_calls += math.ceil(missing / storyboard_size)
        prompt_calls += math.ceil((missing + sum(not shot.request for shot in shots)) / 20)
        review_calls += math.ceil((missing + sum(not shot.remote and not shot.clip for shot in shots)) / 20)

    option_calls = script_episodes = 0
    if not project.selected_script:
        completed = len(project.candidates[0].episodes) if project.candidates else 0
        legacy = not project.script_options and (project.candidates or any(
            entry.get("schema") == "ScriptResult" for entry in project.text_cache.values()))
        option_calls = int(not legacy and not project.script_options)
        script_episodes = brief.episodes - completed
    other_calls = storyboard_calls + prompt_calls + review_calls + (not project.assets)  # Includes draft reviews.
    if option_calls or script_episodes or other_calls:
        try:
            _, spec = catalog.choose("text", brief)
            if spec.unit_price <= 0:
                unknown.add("text")
            else:
                # A conservative input allowance plus configured output allowance.
                # Token counts, optional revisions and future retries are unknown.
                context_bytes = len(brief.source.encode("utf-8"))
                context_bytes += sum(len(episode.script.model_dump_json().encode("utf-8"))
                                     for episode in project.episodes)
                context_bytes += sum(len(asset.model_dump_json(exclude={"reference", "variants"}).encode("utf-8"))
                                     for asset in project.assets)
                input_allowance = context_bytes + 4096
                tokens = (option_calls * (input_allowance + script_output_limit(spec, "script_options"))
                          + script_episodes * (2 * input_allowance + script_output_limit(spec, "script_review")
                                               + (spec.script_max_tokens or spec.max_tokens))
                          + storyboard_calls * (input_allowance + (
                              getattr(spec, "storyboard_max_tokens", None) or spec.max_tokens))
                          + other_calls * (input_allowance + spec.max_tokens))
                remaining["text"] = tokens * spec.unit_price / 1_000_000
                assumptions.add("text")
        except ValueError:
            unknown.add("text")
    total = committed + sum(remaining.values())
    return {"total_cny": round(total, 6), "committed_cny": round(committed, 6),
            "remaining_cny": round(sum(remaining.values()), 6),
            "remaining_by_kind": {kind: round(value, 6) for kind, value in remaining.items()},
            "partial": bool(unknown), "unknown": sorted(unknown),
            "assumptions": sorted(assumptions)}
