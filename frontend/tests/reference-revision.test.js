/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */
import test from "node:test";
import assert from "node:assert/strict";
import { canRepairReference, imageProgress, referenceRevisionProgress } from "../src/imageProgress.js";
import { imageRecovery } from "../src/imageRecovery.js";
import { stageProgress } from "../src/productionProgress.js";
import { failureSummary } from "../src/productionJobs.js";

const job = { id: "revision", stage: "references", status: "running",
  payload: { asset_ids: ["a"] }, created_at: "2026-11-26T12:00:00Z" };
const asset = { id: "a", approved: false, reference: {}, variants: [] };

test("reference revisions show submission, queue, generation, saving and review", () => {
  const pending = { action: "asset", target: "a", approved: false };
  assert.equal(referenceRevisionProgress(asset, [], undefined, pending).state, "submitting");
  assert.equal(referenceRevisionProgress(asset, [{ ...job, status: "queued" }]).step, 0);
  for (const [status, step] of [["submitting", 1], ["generated", 2]]) {
    const updated = { ...asset, reference: { status } };
    assert.equal(referenceRevisionProgress(updated, [job]).step, step);
  }
  const ready = { ...asset, reference: { status: "ready" } };
  assert.equal(referenceRevisionProgress(ready, [job]).state, "checking");
  assert.equal(referenceRevisionProgress(ready, [{ ...job, status: "succeeded" }]).state, "ready");
  assert.equal(referenceRevisionProgress({ ...ready, approved: true },
    [{ ...job, status: "succeeded" }]), null);
});

test("a saved revision with a visual mismatch does not appear ready for approval", () => {
  const completed = { ...job, status: "succeeded" };
  const revised = { ...asset, reference: { status: "ready",
    reference_contract: { frame: { revision_focus: "类人面部" } } } };
  assert.equal(referenceRevisionProgress(revised, []).state, "unverified");
  for (const [status, state] of [["review", "needs_changes"], ["pending", "unverified"], ["sampled", "ready"]]) {
    const ref = { ...revised.reference, visual_review: { status } };
    const result = referenceRevisionProgress({ ...revised, reference: ref }, [completed]);
    assert.equal(result.state, state);
    if (status !== "sampled") assert.equal(result.step, undefined);
  }
});

test("scoped reference jobs neither spin other cards nor hide their uncertain requests", () => {
  const other = { id: "b", reference: { status: "submitting" } };
  assert.equal(referenceRevisionProgress(other, [job]), null);
  assert.equal(imageProgress(other.reference, [job], "references", undefined, "b"), null);
  assert.equal(imageRecovery(other, [job]).unknown, true);
  const progress = stageProgress({ assets: [asset,
    { id: "b", reference: { status: "ready" } }], brief: {}, episodes: [] }, job);
  assert.equal(progress.total, 1);
  assert.equal(progress.done, 0);
});

test("automatic repair can resume a saved request and shows a failed recheck without offering another repair", () => {
  const original = { status: "ready", file: "original.png", prompt: "全身站姿",
    visual_review: { status: "review", checks: [{ status: "issue", evidence: "位置不符", fix: "移到颌骨" }] } };
  assert.equal(canRepairReference({ ...asset, reference: original }), true);
  const running = { ...asset, reference: { ...original, visual_repair: { status: "running" } } };
  assert.equal(referenceRevisionProgress(running, [job]).state, "checking");
  assert.equal(canRepairReference(running), true);
  const unresolved = { ...asset, reference: { ...original, visual_repair: { status: "unresolved" } } };
  assert.equal(canRepairReference(unresolved), false);
  assert.match(referenceRevisionProgress(unresolved, []).message, /原图已保留/);
});

test("failed and cancelled revisions stop spinning and explain recovery", () => {
  const failed = { ...job, status: "failed", error: "账户余额不足" };
  const failure = referenceRevisionProgress(asset, [failed]);
  assert.equal(failure.state, "failed");
  assert.equal(failure.active, false);
  assert.ok(failure.message);
  assert.doesNotMatch(failureSummary(failed, { assets: [asset] }), /原视频任务/);
  const unknown = referenceRevisionProgress({ ...asset, reference: { status: "submitting" } }, [failed]);
  assert.match(unknown.message, /待核实/);
  const unsaved = referenceRevisionProgress({ ...asset, reference: { status: "generated" } }, [failed]);
  assert.match(unsaved.message, /恢复保存/);
  assert.equal(referenceRevisionProgress(asset, [{ ...job, status: "cancelled" }]).active, false);
});
