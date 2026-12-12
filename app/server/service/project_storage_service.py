# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Project 组装与拆分：独立组件、操作恢复状态、追加账本；通用 SQL 层不含业务。

Project assembly and decomposition: separate components, operation recovery state and
append-only ledgers; keep business logic out of generic SQL.
"""
from decimal import Decimal, ROUND_HALF_UP
import hashlib

from sqlalchemy import select

from app.server.service.content_service import canonical, row_envelope
from app.storage.database.schema import components, ledger, operations
from app.storage.errors import Conflict
from app.utils.time import now

BRIEF_FIELDS = ("title", "requirements", "style", "episodes", "episode_seconds", "shot_seconds",
                "ratio", "resolution", "image_size", "variants_per_asset", "model_overrides",
                "voiceover", "voice_id", "native_audio", "content_language")


def source_envelope(root):
    return row_envelope(root, inline="source", blob="source_blob_id", prefix="source_")


def micro_cny(value):
    return int((Decimal(str(value)) * 1_000_000).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def identity(project_id, kind, key):
    return hashlib.sha256(canonical([project_id, kind, str(key)])).hexdigest()


class ProjectStorageService:
    def __init__(self, metadata, contents):
        self.metadata, self.contents = metadata, contents

    def load_many(self, ids):
        if not ids:
            return []
        with self.metadata.connect(write=False) as db:
            # 共用连接提供显式读快照，防止多次查询拼接不同修订。
            # Shared connections provide explicit read snapshots to prevent combining different revisions
            # across queries.
            roots = self.metadata.get_many("projects", ids, db=db)
            collected = {}
            for collection, table in (("components", components), ("operations", operations), ("ledger", ledger)):
                rows = []
                for start in range(0, len(ids), 200):
                    statement = select(table).where(table.c.project_id.in_(ids[start:start + 200]))
                    if collection == "operations":
                        statement = statement.where(table.c.active.is_(True))
                    rows.extend(self.metadata.decode(row, table) for row in db.execute(statement).mappings())
                collected[collection] = rows
        component_values = self.contents.unpack_many([row["payload"] for row in collected["components"]])
        sources = self.contents.unpack_many([source_envelope(root) for root in roots.values()])
        result = {}
        for root, source in zip(roots.values(), sources, strict=True):
            result[root["id"]] = dict(id=root["id"], mode=root["mode"], revision=root["revision"],
                brief={**{key: root[key] for key in BRIEF_FIELDS},
                       "delivery": root.get("delivery") or {},
                       "source": source, "budget_cny": root["budget_micro_cny"] / 1_000_000},
                reserved_cny=root["reserved_micro_cny"] / 1_000_000, selected_script=root["selected_script"],
                candidates=[], script_options=[], script_choice=None, script_alternates={},
                script_draft={}, script_quality={}, script_revisions=[], assets=[], episodes=[], ledger=[], text_cache={})
        episode_map, asset_map, shot_map = {}, {}, {}
        for row, value in zip(collected["components"], component_values, strict=True):
            project = result[row["project_id"]]
            kind = row["kind"]
            if kind == "candidate":
                project["candidates"].append(value)
            elif kind == "script_selection":
                project["script_options"] = value["options"]
                project["script_choice"] = value["choice"]
            elif kind == "script_alternate":
                project["script_alternates"][row["component_id"]] = value
            elif kind == "narration_voice":
                project["brief"]["narration_voice"] = value
            elif kind == "audio_mix":
                project["brief"]["preserve_original_audio"] = value["preserve_original_audio"]
            elif kind == "script_draft":
                project["script_draft"] = value
            elif kind == "script_quality":
                project["script_quality"] = value
            elif kind == "script_revisions":
                project["script_revisions"] = value
            elif kind == "video_remake":
                project["video_remake"] = value
            elif kind == "video_reference_rejections":
                project["video_reference_rejections"] = value
            elif kind == "asset":
                value["reference"], value["variants"] = {}, [{} for _ in range(value.pop("_variant_count"))]
                project["assets"].append(value)
                asset_map[row["project_id"], row["component_id"]] = value
            elif kind == "episode":
                value["shots"] = []
                project["episodes"].append(value)
                episode_map[(row["project_id"], row["component_id"])] = value
            elif kind == "shot":
                shot = value["shot"]
                shot.update(request={}, remote={}, clip={}, voice={})
                shot_map[(row["project_id"], row["component_id"])] = (str(value["episode"]), shot)
        for (pid, _), (number, shot) in shot_map.items():
            episode_map[pid, number]["shots"].append(shot)
        operation_states = []
        for row in collected["operations"]:
            state = dict(row["state"])
            if "result_payload" in state:
                operation_states.append((row, state))
        loaded = self.contents.unpack_many([state["result_payload"] for _, state in operation_states])
        for (_, state), value in zip(operation_states, loaded, strict=True):
            state["result"] = value
            del state["result_payload"]
        states = {row["id"]: state for row, state in operation_states}
        for row in collected["operations"]:
            project, state = result[row["project_id"]], states.get(row["id"], row["state"])
            purpose = row["purpose"]
            if purpose.startswith("text:"):
                project["text_cache"][purpose[5:]] = state
            elif purpose.startswith("asset:"):
                _, aid, slot = purpose.split(":")
                asset = asset_map[row["project_id"], aid]
                if slot == "reference":
                    asset["reference"] = state
                else:
                    asset["variants"][int(slot)] = state
            elif purpose.startswith("shot:"):
                shot_map[row["project_id"], purpose[5:]][1].update(state)
        for entry in sorted(collected["ledger"], key=lambda r: r["entry_index"]):
            original = {key: entry[key] for key in ("model", "purpose", "units", "mock")}
            original.update(at=entry["created_at"], reserved_cny=entry["amount_micro_cny"] / 1_000_000)
            result[entry["project_id"]]["ledger"].append(original)
        for project in result.values():
            project["candidates"].sort(key=lambda x: x.pop("_position"))
            project["assets"].sort(key=lambda x: x.pop("_position"))
            project["episodes"].sort(key=lambda x: x["script"]["number"])
            for episode in project["episodes"]:
                episode["shots"].sort(key=lambda x: x["order"])
        return [result[id] for id in ids if id in result]

    def prepare(self, body, expected):
        pid = body["id"]
        try:
            old_root = self.metadata.get("projects", pid)
        except KeyError:
            old_root = None
        if old_root:
            previous = self.load_many([pid])[0]
        else:
            previous = None
        if (expected is None) != (old_root is None) or (old_root and old_root["revision"] != expected):
            raise Conflict("项目已被修改")
        records, component_rows, states = [], {}, {}
        brief = dict(body["brief"])
        source = brief.pop("source")
        if previous and source == previous["brief"]["source"]:
            envelope = source_envelope(old_root)
        else:
            envelope, blobs = self.contents.pack(source, force=len(canonical(source)) > 16 * 1024)
            records.extend(blobs)
        brief.pop("budget_cny")
        narration_voice = brief.pop("narration_voice", {})
        preserve_original_audio = brief.pop("preserve_original_audio", True)
        root = dict(id=pid, revision=body["revision"], mode=body["mode"],
                    # Keep legacy SQL's budget >= reserved constraint compatible.
                    # This column is no longer a spending limit.
                    budget_micro_cny=max(micro_cny(body["brief"]["budget_cny"]),
                                         micro_cny(body["reserved_cny"])),
                    reserved_micro_cny=micro_cny(body["reserved_cny"]),
                    selected_script=body["selected_script"], **brief,
                    source=envelope.get("inline"), source_blob_id=envelope.get("blob_id"),
                    source_content_id=envelope.get("content_id"), source_content_index=envelope.get("content_index"),
                    created_at=old_root["created_at"] if old_root else now(), updated_at=now())
        old_components = {row["id"]: row for row in self.metadata.query(
            "project_components", filters={"project_id": pid})} if old_root else {}
        old_values = self.contents.unpack_many([row["payload"] for row in old_components.values()])
        prior = dict(zip(old_components, old_values, strict=True))

        def component(kind, key, value):
            id = identity(pid, kind, key)
            old = old_components.get(id)
            if old and prior[id] == value:
                component_rows[id] = (old, False)
            else:
                payload, blobs = self.contents.pack(value)
                records.extend(blobs)
                component_rows[id] = (dict(id=id, revision=old["revision"] + 1 if old else 0,
                    project_id=pid, kind=kind, component_id=str(key), payload=payload), True)

        for index, candidate in enumerate(body["candidates"]):
            component("candidate", candidate["id"], {**candidate, "_position": index})
        if body.get("script_options"):
            component("script_selection", "current", {"options": body["script_options"],
                                                      "choice": body.get("script_choice")})
            for option_id, alternate in body.get("script_alternates", {}).items():
                component("script_alternate", option_id, alternate)
        if any(value is not None for value in narration_voice.values()):
            component("narration_voice", "current", narration_voice)
        if not preserve_original_audio:
            component("audio_mix", "current", {"preserve_original_audio": False})
        if body.get("script_draft"):
            component("script_draft", "current", body["script_draft"])
        if body.get("script_quality"):
            component("script_quality", "current", body["script_quality"])
        if body.get("script_revisions"):
            component("script_revisions", "history", body["script_revisions"])
        if body.get("video_remake"):
            component("video_remake", "current", body["video_remake"])
        if body.get("video_reference_rejections"):
            component("video_reference_rejections", "history", body["video_reference_rejections"])
        for index, asset in enumerate(body["assets"]):
            value = dict(asset)
            reference, variants = value.pop("reference"), value.pop("variants")
            component("asset", asset["id"], {**value, "_position": index, "_variant_count": len(variants)})
            if reference:
                states[f"asset:{asset['id']}:reference"] = reference
            for i, variant in enumerate(variants):
                if variant:
                    states[f"asset:{asset['id']}:{i}"] = variant
        for episode in body["episodes"]:
            value = dict(episode)
            shots = value.pop("shots")
            number = episode["script"]["number"]
            component("episode", number, value)
            for shot in shots:
                value = dict(shot)
                state = {key: value.pop(key) for key in ("request", "remote", "clip", "voice")}
                component("shot", shot["id"], {"episode": number, "shot": value})
                if any(state.values()):
                    states[f"shot:{shot['id']}"] = state
        states.update({"text:" + key: value for key, value in body["text_cache"].items()})
        old_operations = self.metadata.query("generation_operations", filters={"project_id": pid}) if old_root else []
        active = {row["purpose"]: row for row in old_operations if row["active"]}
        attempts = {}
        for row in old_operations:
            attempts[row["purpose"]] = max(attempts.get(row["purpose"], -1), row["attempt_no"])
        operation_writes = []
        for purpose, state in states.items():
            state = dict(state)
            if "result" in state:
                payload, blobs = self.contents.pack(state.pop("result"))
                state["result_payload"] = payload
                records.extend(blobs)
            if len(canonical(state)) > self.contents.threshold:
                raise ValueError("操作恢复状态过大，请拆分请求或结果")
            old = active.get(purpose)
            if old and old["state"] == state:
                continue
            if old and purpose.startswith("asset:") and state.get("replacement_job_id") and (
                    old["state"].get("replacement_job_id") != state["replacement_job_id"]):
                operation_writes.append(({**old, "active": False, "revision": old["revision"] + 1}, old["revision"]))
                old = None
            if old and purpose.startswith("shot:") and any(
                    old["state"].get(slot, {}).get("status") in {"submitting", "failed"} and not state.get(slot)
                    for slot in ("remote", "voice")):
                # 显式付费重试清除了待核实状态，归档原 attempt，不覆盖审计证据。
                # Explicit paid retries clear pending-verification state; archive the original attempt without
                # overwriting audit evidence.
                operation_writes.append(({**old, "active": False, "revision": old["revision"] + 1}, old["revision"]))
                old = None
            attempt = old["attempt_no"] if old else attempts.get(purpose, -1) + 1
            remote = state.get("remote", state)
            record = dict(id=identity(pid, purpose, attempt), revision=old["revision"] + 1 if old else 0,
                project_id=pid, purpose=purpose, attempt_no=attempt, active=True,
                status=remote.get("status", "ready"), model_id=remote.get("model_id", remote.get("model", "")),
                provider_task_id=remote.get("task_id"), state=state)
            operation_writes.append((record, old["revision"] if old else None))
        for purpose, old in active.items():
            if purpose not in states:
                operation_writes.append(({**old, "active": False, "revision": old["revision"] + 1}, old["revision"]))
        old_ledger = previous["ledger"] if previous else []
        if body["ledger"][:len(old_ledger)] != old_ledger or len(body["ledger"]) < len(old_ledger):
            raise Conflict("账本只允许追加")
        entries = [dict(id=identity(pid, "ledger", index), revision=0, project_id=pid, entry_index=index,
                        amount_micro_cny=micro_cny(entry["reserved_cny"]), created_at=entry["at"],
                        **{key: entry[key] for key in ("model", "purpose", "units", "mock")})
                   for index, entry in enumerate(body["ledger"]) if index >= len(old_ledger)]
        if sum(micro_cny(entry["reserved_cny"]) for entry in body["ledger"]) != root["reserved_micro_cny"]:
            raise ValueError("项目预留金额与账本不一致")
        return root, records, component_rows, old_components, operation_writes, entries

    def write(self, db, prepared, expected):
        root, records, rows, previous, operation_writes, entries = prepared
        self.contents.blobs.register(db, records)
        self.metadata.write(db, "projects", root, expected)
        for id, (row, changed) in rows.items():
            if changed:
                self.metadata.write(db, "project_components", row, previous[id]["revision"] if id in previous else None)
        for id, old in previous.items():
            if id not in rows:
                self.metadata.delete(db, "project_components", id, old["revision"])
        for row, revision in operation_writes:
            self.metadata.write(db, "generation_operations", row, revision)
        for row in entries:
            self.metadata.write(db, "project_ledger", row)
