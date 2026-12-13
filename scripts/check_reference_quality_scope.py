# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Replay reference evidence routing and local video preflight without model calls."""
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

from app.config.settings import Settings
from app.domain import Asset, Brief, Episode, EpisodeScript, Project, Shot, Submit
from app.domain.errors import TextSubmissionUnconfirmed
from app.server.service.production_service import ProductionService
from app.storage.local_store import Storage
from scripts.verification_logs import temporary_directory


async def main():
    with temporary_directory(prefix="reference-quality-scope-") as temp:
        service = ProductionService(Storage(Path(temp) / "studio.sqlite3"), Settings(mode="mock", data_dir=temp))
        scene = Asset(id="window", kind="scene", name="舷窗", description="弧形窗", visual_prompt="弧形窗",
                      invariants="弧形窗", approved=True,
                      reference={"status": "ready", "url": "https://offline.invalid/window-main.png",
                                 "visual_review": {"status": "sampled", "checks": [
                                     {"status": "clear", "evidence": "可见完整弧形窗"}]}},
                      variants=[{"status": "ready", "url": "https://offline.invalid/window-variant.png",
                                 "visual_review": {"status": "review", "checks": [
                                     {"status": "issue", "evidence": "窗框被裁切",
                                      "fix": "让完整弧形窗入画"}]}}])
        episode = Episode(script=EpisodeScript(number=1, title="观察", synopsis="弧形窗", script="观察弧形窗",
                                               hook="窗外升起一道光"), storyboard_approved=True, shots=[
            Shot(id="window-shot", order=1, duration=5, beat="窗外", visual="窗框被裁切，窗外光线升起",
                 camera="固定", start_state="窗框被裁切", asset_ids=[scene.id], asset_variants={scene.id: 0}),
            Shot(id="sibling", order=2, duration=5, beat="远景", visual="窗外光线散开",
                 camera="固定", asset_ids=[scene.id])])
        project = Project(brief=Brief(title="观察", source="观察弧形窗", episode_seconds=10, shot_seconds=5,
                                      variants_per_asset=1,
                                      voiceover=False, native_audio=False, resolution="720p",
                                      model_overrides={"video": "seedance-pro"}),
                          selected_script="offline", assets=[scene], episodes=[episode])
        shot, sibling = episode.shots
        for current in episode.shots:
            current.request = {"_model_id": "seedance-pro"}
        issue = {"severity": "major", "category": "execution", "location": shot.id, "reference_asset_id": scene.id,
                 "evidence": "窗框被裁切，文字和图像不一致", "fix": "改分镜写成窗框被裁切，或替换 window 并同步改分镜"}
        shot.preflight = {"status": "blocked", "issues": [issue["evidence"]], "technical_issues": [issue],
                          "structural_review_version": service.QUALITY_STRUCTURAL_REVIEW_VERSION - 1}
        state = {"version": service.QUALITY_OPTIMIZATION_VERSION, "status": "needs_edit",
                 "directions": service.build_quality_directions(episode, [issue], {shot.id})}
        episode.storyboard_draft["quality_optimization"] = state
        service.storage.save("projects", project.model_dump())
        job = service.new_job(project, Submit(stage="video", episode_numbers=[1]), "verify-reference-scope", [1])
        service.storage.save("jobs", job)

        assert service.storyboard_reference_repairs(project, shot)["window:variant:0"]["fixes"] == [
            "修复参考图 window：让完整弧形窗入画"]
        assert not service.storyboard_reference_repairs(project, sibling)
        service.verify_quality_blockers = AsyncMock(side_effect=AssertionError("Do not reverify obsolete evidence"))
        service.image = AsyncMock(side_effect=AssertionError("Do not regenerate a usable reference"))
        assert await service.recover_quality_gate(project, episode, [shot], job)
        assert shot.reference_overrides["window:variant:0"] == scene.reference
        assert state["status"] == "reference_recheck" and not state["directions"]

        # A model or selection can already have stopped using a flagged slot, with
        # no override to announce it. Recover the old finding the same way.
        shot.reference_overrides = {}
        selected = service.video_reference_records
        service.video_reference_records = lambda p, s: (
            [(scene.id, scene.reference)] if s.id == shot.id else selected(p, s))
        state.update(status="needs_edit", directions=service.build_quality_directions(episode, [issue], {shot.id}))
        assert service.superseded_mixed_reference_assets(project, shot) == {scene.id}
        evidence = service.bound_reference_evidence(project, [shot.model_dump()], video=True)
        assert [row["observed_content"] for row in evidence] == ["可见完整弧形窗"]
        assert not any("observed_issue" in row for row in evidence)
        state.update(pending_input_key="unknown", pending_shot_ids=[shot.id])
        project.text_cache["unknown"] = {"status": "submitting"}
        try:
            await service.recover_quality_gate(project, episode, [shot], job)
        except TextSubmissionUnconfirmed:
            pass
        else:
            raise AssertionError("An unknown paid repair must survive reference reconciliation")
        assert state["directions"] and state["status"] == "needs_edit"
        state.pop("pending_input_key")
        project.text_cache.clear()
        assert await service.recover_quality_gate(project, episode, [shot], job)
        assert not state["directions"] and shot.visual == "窗框被裁切，窗外光线升起"
        assert shot.preflight["status"] == "blocked"  # Evidence refresh alone never passes the shot.
        service.video_reference_records = selected

        # A genuine, unchanged stalled shot must not block a clean sibling's
        # first preflight in the explicit video worker, including after reload.
        shot.preflight = {"status": "blocked", "issues": ["真实动作冲突"]}
        state.update(status="needs_edit", fingerprint=service.quality_optimization_fingerprint(project, episode),
                     stalled_scope=service.quality_edit_scope(episode, {shot.id}))
        service.verify_quality_blockers = AsyncMock(return_value=False)
        service.video_preflight = AsyncMock(return_value=[])
        await service.production_preflight(project, {**job, "_quality_structural_repair": True},
                                           [(episode, episode.shots)], strict=False)
        service.require_video_preflight(project, sibling)
        assert shot.preflight["status"] == "blocked"
        assert [s.id for s in service.video_preflight.await_args.args[-1]] == [sibling.id]
        service.image.assert_not_awaited()
        submitted = []

        async def video(current_project, current_shot):
            service.require_video_preflight(current_project, current_shot)
            submitted.append(current_shot.id)
            current_shot.clip = {"file": "offline.mp4"}
            service.save(current_project)

        service.video = video
        try:
            await service.execute(job)
        except ValueError as error:
            assert str(error) == service.quality_pause_message(state)
        else:
            raise AssertionError("A genuine stalled shot must still be reported")
        assert submitted == [sibling.id]
        saved = service.project(project.id).episodes[0]
        assert not saved.shots[0].clip and saved.shots[1].clip["file"] == "offline.mp4"
        print("PASS: mixed feedback routes to image evidence; superseded variants force fresh review; "
              "unknown receipts survive; only the checked sibling is submitted and saved")


if __name__ == "__main__":
    asyncio.run(main())
