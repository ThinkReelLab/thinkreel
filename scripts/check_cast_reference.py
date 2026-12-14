# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Check group source packing, count and identity gates with offline media."""
import asyncio
from pathlib import Path
from unittest.mock import patch

from app.config.settings import Settings
from app.domain import Asset, Brief, Decision, Episode, EpisodeScript, Stage, Submit
from app.domain.visual import CastReview
from app.server.service.cast_reference import (
    CAST_REFRESH_REASON, CAST_REQUEST_UNRESOLVED, cast_confirmation_key, cast_input_groups, cast_snapshot,
    cast_sources, human_accepted_production_reference,
)
from app.server.service.production_service import ProductionService
from app.storage.errors import Conflict
from app.storage.local_store import Storage
from app.utils.public_errors import DEFAULT_MESSAGE, public_error
from scripts.verification_logs import temporary_directory


async def verify():
    with temporary_directory() as temp:
        settings = Settings(data_dir=temp, mode="mock")
        service = ProductionService(Storage(Path(temp) / "studio.sqlite3"), settings)
        project = service.create(Brief(title="群像", source="八位终态在舱内列队"))
        model, spec = settings.choose("text", project.brief)
        spec.supports_vision = True
        settings.choose = lambda *_: (model, spec)
        settings.mode = "real"
        assets = []
        for i in range(9):
            file = service.media.new(".png")
            await service.media.run("-f", "lavfi", "-i", f"color=c=0x{i+1:02x}4477:s=72x128",
                                    "-frames:v", 1, file)
            assets.append(Asset(id=f"subject-{i}", name=f"角色{i}", kind="character" if i < 8 else "metaphor",
                                description="舱内直立", visual_prompt="全身", invariants="舱内",
                                reference={"status": "ready", **service.media.artifact(file)}))
        group = assets[-1]
        group.cast = [asset.id for asset in assets[:-1]]
        assert cast_input_groups(range(8), 4) == [[0, 1], [2, 3], [4, 5], [6, 7]]
        assert cast_input_groups(range(5), 4) == [[0, 1], [2, 3, 4]]
        assert cast_input_groups(range(3), 1) == [[0, 1, 2]]
        project.assets = assets
        project.mode = "real"
        project.selected_script = "selected"
        for member in assets[:-1]:
            member.approved = True
        members = cast_sources(project, group)
        group.reference["reference_contract"] = {"cast": cast_snapshot(members)}
        group.feedback = "这里包含历史审阅意见，不能作为源图证据"
        visible = 7

        async def text(_project, task, schema, _mock, *, images):
            assert task.index("slot-1") < task.index("slot-8")
            assert group.feedback not in task and group.cast[0] not in task
            assert len(images) == 3 and all(data.startswith("data:image/jpeg;base64,/9j/") for data in images)
            assert len(set(images)) == 3 and schema is CastReview
            return schema(visible_count=visible, checks=[{"sample_id": i, "status": "clear",
                                                         "evidence": "原图和群像中头颈与四肢一致"}
                                                        for i in (f"slot-{n}" for n in range(1, 9))])

        with patch.object(service, "text", side_effect=text):
            failed = await service.review_cast_reference(project, group, group.reference)
            assert failed["status"] == "review" and failed["checks"][-1]["sample_id"] == "cast-count"
            group.reference["visual_review"] = failed
            service.save(project)
            for approve in (lambda: service.confirm_assets(project.id, [group.id]),
                            lambda: service.decide_asset(project.id, group.id, Decision(approved=True))):
                try:
                    approve()
                except ValueError:
                    pass
                else:
                    raise AssertionError("A flagged group requires explicit approval of its version")
            key = cast_confirmation_key(project, group)
            assert key
            project = service.decide_asset(project.id, group.id, Decision(approved=True, expected_reference=key))
            project = service.project(project.id)
            assets, group = project.assets, project.assets[-1]
            assert group.approved and group.reference["visual_review"] == failed
            service.require_cast_reference(project, group)
            assert service.next_action(project)[0] == Stage.VARIANTS
            assert human_accepted_production_reference(project, group, group.reference)
            assert not human_accepted_production_reference(project, group, {**group.reference, "file": "new.png"})
            visible = 8
            group.reference["visual_review"] = await service.review_cast_reference(project, group, group.reference)
            service.require_cast_reference(project, group)
            assets[1].reference["sha256"] = "new-version"
            assert not human_accepted_production_reference(project, group, group.reference)
            assert not cast_confirmation_key(project, group)
            try:
                service.apply_asset_decision(project, group, Decision(approved=True, expected_reference=key))
            except Conflict:
                pass
            else:
                raise AssertionError("Old approval must not apply after a character reference changes")
            try:
                service.require_cast_reference(project, group)
            except Conflict as error:
                assert public_error(error) != DEFAULT_MESSAGE
            else:
                raise AssertionError("更换单个角色主图后旧群像不得继续使用")

            # Reproduce the persisted shape of the incident: all assets still
            # approved, no storyboard, and one member changed after group approval.
            project.mode = "real"
            project.selected_script = "selected"
            project.episodes = [Episode(script=EpisodeScript(number=1, title="列队", synopsis="进入舱内",
                                                             script="八位终态在舱内列队", hook="舱门缓缓开启"))]
            for asset in assets:
                asset.approved = True
            service.save(project)
            assert service.next_action(service.project(project.id)) == (Stage.REFERENCES, CAST_REFRESH_REASON)
            scoped = service.refresh_cast_reference(project.id, group.id, "scoped-cast")
            assert scoped["payload"]["asset_ids"] == [group.id]
            scoped["status"] = "cancelled"
            service.save_job(scoped)
            job = service.submit(project.id, Submit(stage=Stage.AUTO, episode_numbers=[1], stop_after_storyboard=True),
                                 "recover-stale-cast")
            original = group.reference["file"]
            latest = service.media.new(".png")
            await service.media.run("-f", "lavfi", "-i", "color=white:s=72x128", "-frames:v", 1, latest)
            generation_count = 0

            async def image(project, _job, asset, record, prompt, purpose, *, references):
                nonlocal generation_count
                generation_count += 1
                assert asset.id == group.id and purpose == f"reference:{group.id}"
                assert len(references) == 4 and len(set(references)) == 4 and "严格8位" in prompt
                assert "输入图 4 的格子对应成图第 7 至 8 位" in prompt
                assert group.feedback not in prompt
                record.update(service.media.artifact(latest), status="ready")
                service.save(project)
                raise InterruptedError("simulate interruption after the image was archived")

            choose = settings.choose
            image_spec = type("Seedream", (), {"provider": "seedream", "max_reference_images": 4,
                                                "max_prompt_chars": 6000})()
            settings.choose = lambda kind, brief: ("image", image_spec) if kind == "image" else choose(kind, brief)
            with patch.object(service, "image_with_recovery", side_effect=image):
                try:
                    await service.execute(job)
                except InterruptedError:
                    pass
                else:
                    raise AssertionError("expected simulated interruption")
                # Resume the actual AUTO entry point: compare the saved image, no second image charge.
                await service.execute(job)
                assert generation_count == 1
            p = service.project(project.id)
            g = service.asset(p, group.id)
            assert g.reference["file"] != original and not g.approved
            assert g.preparation["reference_history"][-1]["reference"]["file"] == original
            assert "cast_refresh" not in g.preparation and not p.episodes[0].shots
            service.require_cast_reference(p, g)
            assert service.next_action(p)[0] is None
            saved_job = service.storage.get("jobs", job["id"])
            saved_job["status"] = "succeeded"
            service.save_job(saved_job)
            p = service.decide_asset(p.id, g.id, Decision(approved=True))
            assert service.next_action(p)[0] == Stage.STORYBOARD
            assert all(a.approved for a in p.assets)
            g = service.asset(p, group.id)
            g.approved = False
            legacy_review = {**failed, "cast_reference": g.reference["reference_contract"]["cast"]}
            legacy_review.pop("comparison_version", None)
            g.reference["visual_review"] = legacy_review
            service.save(p)
            recheck = service.recheck_cast_reference(p.id, g.id, "recheck-existing",
                                                     expected_reference=g.reference["sha256"])
            with patch.object(service, "image_with_recovery", side_effect=AssertionError("Review only")):
                await service.execute(recheck)
            p = service.project(p.id)
            g = service.asset(p, group.id)
            assert g.reference["file"] == latest.name and g.preparation["cast_review_history"][-1]["review"] == legacy_review
            service.require_cast_reference(p, g)
            g.approved = False
            g.preparation["cast_refresh"] = True
            g.reference = {"status": "submitting"}
            assert service.next_action(p) == (None, CAST_REQUEST_UNRESOLVED)
    print("PASS: explicit versioned group adoption, stale source recovery, original preservation and no duplicate image request")


if __name__ == "__main__":
    asyncio.run(verify())
