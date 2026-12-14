# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Resolve production dependencies without guessing from free-form script text."""


def shot_assets(shot):
    return set(shot.asset_ids) | {line.speaker for line in shot.speech_plan or () if line.speaker != "narrator"}


def scoped_assets(project, numbers):
    selected = set(numbers or (e.script.number for e in project.episodes))
    needed = set()
    count = project.brief.episode_seconds // project.brief.shot_seconds
    for episode in project.episodes:
        if episode.script.number not in selected:
            continue
        for shot in episode.shots:
            needed.update(shot_assets(shot))
        if len(episode.shots) != count:
            catalog = [a.id for a in project.assets if not a.episode_numbers
                       or episode.script.number in a.episode_numbers]
            # A discovery result with no catalog for this episode is incomplete.
            needed.update(catalog or (a.id for a in project.assets))
    if not selected:
        return project.assets
    needed.update(member for a in project.assets if a.id in needed for member in a.cast)
    return [a for a in project.assets if a.id in needed]


def planning_assets(project, episode):
    return scoped_assets(project, [episode.script.number])


def needed_variant_slots(project, numbers=None):
    """Only missing slots actually bound to footage still to be produced."""
    assets = {a.id: a for a in project.assets if not a.cast}
    slots = {}
    for episode in project.episodes:
        if numbers and episode.script.number not in numbers:
            continue
        for shot in episode.shots:
            if shot.clip or shot.remote:
                continue
            for aid, i in shot.asset_variants.items():
                if aid in assets and 0 <= i < project.brief.variants_per_asset:
                    variants = assets[aid].variants
                    if i >= len(variants) or variants[i].get("status") != "ready":
                        slots.setdefault(aid, set()).add(i)
    return slots
