/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import test from "node:test";
import assert from "node:assert/strict";
import { productionShots, videoPrerequisite } from "../src/productionShots.js";
import { historicalShots } from "../src/productionJobs.js";

function project() {
  return { id: "p1", selected_script: "script1",
    brief: { episode_seconds: 10, shot_seconds: 5, variants_per_asset: 1 },
    assets: [{ approved: true, variants: [{ status: "ready" }] }],
    episodes: [{ script: { number: 1 }, storyboard_approved: false, shots: [
      { id: "s1", order: 1, beat: "开门", request: {}, remote: {}, clip: {} },
      { id: "s2", order: 2, beat: "看到来客", request: {}, remote: {}, clip: {} },
    ] }] };
}

test("saved storyboard does not mean video exists, and confirmation is required", () => {
  const value = project();
  const item = productionShots(value)[0];
  assert.match(item.storyboardLabel, /分镜已生成/);
  assert.equal(item.label, "视频未生成");
  assert.equal(item.playable, false);
  assert.equal(item.generationBlock.action, "storyboard");
  assert.match(item.generationBlock.reason, /确认/);
  value.episodes[0].storyboard_approved = true;
  assert.match(videoPrerequisite(value, 1).reason, /提示词/);
  value.episodes[0].shots.forEach(shot => { shot.request = { prompt: shot.beat }; });
  assert.equal(videoPrerequisite(value, 1), null);
});

test("drafts and incomplete batches cannot enable video generation", () => {
  const value = project();
  value.episodes[0].shots = [];
  value.episodes[0].storyboard_draft = { shots: [{ id: "draft1", order: 1 }] };
  assert.deepEqual(productionShots(value), []);
  assert.match(videoPrerequisite(value, 1).reason, /尚未全部完成/);
});

test("an approved pilot only needs its own confirmed references and bound variants", () => {
  const value = project();
  const episode = value.episodes[0];
  episode.storyboard_approved = true;
  value.assets = [
    { id: "bear", name: "熊", approved: true, reference: { status: "ready" }, variants: [] },
    { id: "eagle", name: "鹰", approved: false, variants: [] },
  ];
  episode.shots[0].asset_ids = ["bear"];
  episode.shots[1].asset_ids = ["eagle"];
  assert.equal(productionShots(value)[0].generationBlock, null);
  assert.match(productionShots(value)[1].generationBlock.reason, /鹰/);
  episode.shots[0].asset_variants = { bear: 0 };
  assert.match(productionShots(value)[0].generationBlock.reason, /熊.*变体/);
});

test("only submitted or saved videos appear in historical video actions", () => {
  const value = project();
  assert.deepEqual(historicalShots(value), []);
  value.episodes[0].shots[0].remote = { status: "submitted", task_id: "task1" };
  assert.deepEqual(historicalShots(value).map(item => item.shot.id), ["s1"]);
  value.episodes[0].shots[0].remote.status = "succeeded";
  assert.equal(productionShots(value)[0].playable, false);
  assert.equal(productionShots(value)[0].label, "视频下载中");
  value.episodes[0].shots[0].clip = { file: "saved.mp4" };
  assert.equal(productionShots(value)[0].playable, true);
});
