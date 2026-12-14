# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel
"""Offline integration: an unrelated episode must not buy media or hold a first take."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock

from app.config.settings import Settings
from app.domain import Asset, Brief, Decision, Episode, EpisodeScript, Shot, Stage, Submit
from app.domain.errors import Pending
from app.prompt.production import storyboard_prompt
from app.server.service.production_service import ProductionService
from app.server.service.continuous_motion import TAKE_ADJUSTMENTS, first_takes, take_adjustment
from app.storage.local_store import Storage


async def main():
    with TemporaryDirectory() as temp:
        service = ProductionService(Storage(Path(temp) / "studio.sqlite3"), Settings(data_dir=temp, mode="mock"))
        project = service.create(Brief(title="观察", source="观察动物活动", episodes=2,
                                       episode_seconds=15, shot_seconds=5, voiceover=False))
        project.selected_script = "selected"
        project.episodes = [Episode(script=EpisodeScript(number=n, title=f"第{n}集", synopsis="观察",
                                script="观察动物", hook="足迹")) for n in (1, 2)]
        project.assets = [Asset(id=aid, kind="scene", name=aid, description=aid, visual_prompt=aid,
                                invariants=aid, episode_numbers=[n])
                          for n, aid in enumerate(("forest", "ocean"), 1)]
        service.save(project)
        job = service.submit(project.id, Submit(stage=Stage.AUTO, episode_numbers=[1]), "references")
        await service.execute(job)
        p = service.project(project.id)
        assert p.assets[0].reference["status"] == "ready" and not p.assets[1].reference
        p.assets[0].approved = True
        assert service.next_action(p, [1])[0] == Stage.STORYBOARD
        single = p.model_copy(deep=True)
        single.episodes = single.episodes[:1]
        single.assets = single.assets[:1]
        single.brief.episodes = 1
        assert service.next_action(single)[0] == Stage.STORYBOARD
        assert '"ocean"' not in storyboard_prompt(p, p.episodes[0])
        episode = p.episodes[0]
        episode.shots = [Shot(id=str(i), order=i, beat=beat, visual=beat, camera="固定观察",
                              duration=5, asset_ids=["forest"], speech_plan=[], request={"model": "offline"})
                         for i, beat in enumerate(("连续变形，前肢离地", "连续变形，后肢承重", "人物安静对白"), 1)]
        episode.storyboard_approved = True
        service.save(p)
        assert service.next_action(p, [1])[0] == Stage.VIDEO
        assert service.next_action(p, [2])[0] == Stage.REFERENCES
        service.validate_stage(p, Stage.VIDEO, [1])
        # Simulate a provider which needs a second poll. Keep real dispatch, persistence
        # and stage validation; only the provider work and preflight are stubbed.
        service.production_preflight = AsyncMock()
        service.review_visual_media = AsyncMock(side_effect=[
            {"status": "review", "checks": [{"sample_id": "take_1", "status": "issue", "evidence": "前肢被裁出画面",
                                             "adjustment": "keep_action_visible"}]},
            {"status": "sampled", "checks": []}])
        service.require_quality_recovery_finished = lambda *args, **kwargs: None
        submitted = []

        async def video(project, shot, *, take_hint=None):
            if shot.clip:
                return
            if not shot.remote:
                submitted.append(shot.id)
                if shot.id == "1":
                    shot.remote = {"status": "submitted", "task_id": "pilot"}
                    service.save(project)
                    raise Pending("queued")
                if shot.id == "2":
                    assert take_hint == {"shot_id": "1", "file": "1.mp4", "adjustment": "keep_action_visible"}
                    shot.remote = {"status": "succeeded", "take_hint": take_hint}
                else:
                    assert take_hint is None
            shot.clip = {"file": f"{shot.id}.mp4"}
            service.save(project)

        service.video = video
        step = {**job, "stage": "video", "_automatic": True}
        try:
            await service.execute(step)
        except Pending:
            pass
        assert submitted == ["1", "3"], submitted
        await service.execute(step)
        assert submitted == ["1", "3", "2"] and service.review_visual_media.await_count == 2
        p = service.project(project.id)
        assert p.episodes[0].shots[0].clip["first_take_review"]["status"] == "review"
        assert p.episodes[0].shots[1].clip["first_take_review"]["status"] == "sampled"
        pilot = p.episodes[0].shots[0].model_copy(deep=True)
        pilot.clip["first_take_review"]["status"] = "pending"
        assert take_adjustment(pilot, "motion") is None
        ensemble = p.assets[0].model_copy(update={"id": "ensemble", "cast": ["a", "b"]})
        closing = p.episodes[0].shots[-1].model_copy(update={"asset_ids": ["ensemble"]})
        assert set(first_takes(p.model_copy(update={"assets": [*p.assets, ensemble]}),
                               [pilot, closing])) == {"motion", "cast"}
        assert not p.assets[1].reference and not p.episodes[1].shots
        # Only the second episode's disjoint asset stays editable after filming episode one.
        service.reference_editable(p, ["ocean"])
        try:
            service.reference_editable(p, ["forest"])
        except ValueError:
            pass
        else:
            raise AssertionError("produced dependencies must remain protected")
        # One explicit, terminal rejection with just one worker must not starve a sibling.
        p.assets[0].reference = {}
        seen = []

        async def reject_first(project, job, asset, record, *args, **kwargs):
            seen.append(asset.id)
            if asset.id == "forest":
                record.update(status="failed", error={"http_status": 400, "code": "OutputImageSensitiveContentDetected"})
                raise ValueError("confirmed rejection")
            record.update(status="ready", mock=True)

        service.image_with_recovery = reject_first
        service.settings.max_inflight_images = 1
        service.prepare_reference_prompts = AsyncMock(return_value=set())
        try:
            await service.image_stage(p, job, Stage.REFERENCES)
        except ValueError as error:
            assert str(error) == "confirmed rejection", error
        else:
            raise AssertionError("rejection must stay visible")
        assert seen == ["forest", "ocean"], seen
        service.storage.close()

    with TemporaryDirectory() as temp:
        service = ProductionService(Storage(Path(temp) / "studio.sqlite3"), Settings(data_dir=temp, mode="mock"))
        p = service.create(Brief(title="观察", source="观察森林里的晨光", episodes=2, voiceover=False,
                                 episode_seconds=10, shot_seconds=5))
        p.selected_script = "selected"
        p.episodes = [Episode(script=EpisodeScript(number=n, title="晨光", synopsis="林间光线变化",
                                                    script="树影缓慢移动。", hook="晨光")) for n in (1, 2)]
        p.assets = [Asset(id="forest", kind="scene", name="森林", description="树影",
                          visual_prompt="树影", approved=True, reference={"status": "ready", "mock": True,
                          "url": "https://mock.invalid/forest.png"}, episode_numbers=[1]),
                    Asset(id="shore", kind="scene", name="海岸", description="潮汐",
                          visual_prompt="海岸", episode_numbers=[2])]
        service.save(p)
        storyboard_text = service.storyboard_text
        async def request_side_angle(*args):
            result, prompt, count = await storyboard_text(*args)
            for shot in result.shots:
                shot.asset_variants = {"forest": 1}
            return result, prompt, count
        service.storyboard_text = request_side_angle
        job = service.submit(p.id, Submit(stage=Stage.AUTO, episode_numbers=[1]), "only-one")
        await service.execute(job)
        loaded = service.project(p.id)
        assert [s.asset_ids for s in loaded.episodes[0].shots] == [["forest"], ["forest"]]
        assert not loaded.assets[0].variants[0] and loaded.assets[0].variants[1]["status"] == "ready"
        service.save_job({**service.storage.get("jobs", job["id"]), "status": "succeeded"})
        service.decide_storyboard(p.id, 1, Decision(approved=True))
        loaded = service.project(p.id)
        loaded.assets[1].reference = {"status": "ready", "mock": True, "file": "pending.png"}
        service.save(loaded)
        job = service.submit(p.id, Submit(stage=Stage.AUTO, episode_numbers=[1, 2]), "export")
        await service.execute(job)
        loaded = service.project(p.id)
        assert loaded.episodes[0].output["file"] and not loaded.assets[1].approved
        assert not loaded.episodes[1].shots
        ep = loaded.episodes[0]
        first, last = ep.shots
        before = service.preflight_fingerprint(loaded, ep, first)
        last.narration = "只改另一镜的旁白"
        assert service.preflight_fingerprint(loaded, ep, first) == before
        last.start_state = "不同的镜头接点"
        assert service.preflight_fingerprint(loaded, ep, first) != before
        hint = {"adjustment": "keep_action_visible"}
        body = await service.build_shot_video(loaded, first, submission=True, take_hint=hint)
        assert TAKE_ADJUSTMENTS["keep_action_visible"] in str(body) and hint
        service.storage.close()
    print("PASS: scoped image job, persisted scope, independent shot, pilot polling and review reuse")


if __name__ == "__main__":
    asyncio.run(main())
