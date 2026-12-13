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
        service.review_visual_media = AsyncMock(return_value={"status": "sampled", "checks": []})
        service.require_quality_recovery_finished = lambda *args, **kwargs: None
        submitted = []

        async def video(project, shot):
            if shot.clip:
                return
            if not shot.remote:
                submitted.append(shot.id)
                if shot.id == "1":
                    shot.remote = {"status": "submitted", "task_id": "pilot"}
                    service.save(project)
                    raise Pending("queued")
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
        assert submitted == ["1", "3", "2"] and service.review_visual_media.await_count == 1
        p = service.project(project.id)
        assert p.episodes[0].shots[0].clip["first_take_review"]["status"] == "sampled"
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
        job = service.submit(p.id, Submit(stage=Stage.AUTO, episode_numbers=[1]), "only-one")
        await service.execute(job)
        loaded = service.project(p.id)
        assert [s.asset_ids for s in loaded.episodes[0].shots] == [["forest"], ["forest"]]
        service.save_job({**service.storage.get("jobs", job["id"]), "status": "succeeded"})
        service.decide_storyboard(p.id, 1, Decision(approved=True))
        job = service.submit(p.id, Submit(stage=Stage.AUTO, episode_numbers=[1]), "export")
        await service.execute(job)
        loaded = service.project(p.id)
        assert loaded.episodes[0].output["file"] and not loaded.assets[1].reference
        assert not loaded.episodes[1].shots
        service.storage.close()
    print("PASS: scoped image job, persisted scope, independent shot, pilot polling and review reuse")


if __name__ == "__main__":
    asyncio.run(main())
