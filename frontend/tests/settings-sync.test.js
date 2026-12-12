/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */
import test from "node:test";
import assert from "node:assert/strict";
import { restoreSettings, settingsKey, sessionSettingsKey } from "../src/api/composerSettings.js";
import { modelSupportsProject } from "../src/api/modelSelection.js";

const models = [
  { id: "current-text", kind: "text", default: true },
  { id: "old-text", kind: "text" },
  { id: "current-video", kind: "video", resolutions: ["720p", "1080p"],
    durations: [8, 15], aspect_ratios: ["9:16"], native_audio: true },
  { id: "old-video", kind: "video", resolutions: ["720p"],
    durations: [8, 15], aspect_ratios: ["9:16"], native_audio: true },
  { id: "current-speech", kind: "speech", voice_ids: ["current-voice", "old-voice"] },
  { id: "image", kind: "image", aspect_ratios: ["9:16"] },
];
const session = {
  id: "chat", project_id: "project", model_code: "current-text",
  model_overrides: { video: "current-video", speech: "current-speech", image: "image" },
  resolution: "1080p", voice_id: "current-voice", shot_seconds: 8, ratio: "9:16",
  native_audio: false, voiceover: true, content_language: "zh",
  delivery: { subtitles: "none", ambient_audio: false },
};
const stale = {
  choices: { text: "old-text", video: "old-video" }, resolution: "720p", voice: "old-voice",
  seconds: 15, audio: "native", subtitles: "bilingual", ambientAudio: true,
};
const storage = { getItem: () => JSON.stringify(stale) };

test("accepted models, voice, resolution and delivery replace stale browser preferences", () => {
  const restored = restoreSettings(models, "mock", session, storage);
  assert.equal(restored.choices.text, "current-text");
  assert.equal(restored.choices.video, "current-video");
  assert.equal(restored.voice, "current-voice");
  assert.equal(restored.resolution, "1080p");
  assert.equal(restored.subtitles, "none");
  assert.equal(restored.ambientAudio, false);
  assert.equal(restored.seconds, 8);
  assert.equal(restored.audio, "voiceover");
});

test("switching projects restores the destination's settings despite its older browser cache", () => {
  const destination = { ...session, project_id: "previous-project", resolution: "720p",
    voice_id: "old-voice", delivery: { subtitles: "en", ambient_audio: true } };
  const persisted = new Map([[settingsKey("mock", destination), JSON.stringify({
    ...stale, resolution: "1080p", voice: "current-voice", subtitles: "zh",
  })]]);
  const restored = restoreSettings(models, "mock", destination,
    { getItem: key => persisted.get(key) });
  assert.equal(restored.resolution, "720p");
  assert.equal(restored.voice, "old-voice");
  assert.equal(restored.subtitles, "en");
});

test("new chats still remember the last local choices and production settings", () => {
  const restored = restoreSettings(models, "mock", null, storage);
  assert.equal(restored.choices.text, "old-text");
  assert.equal(restored.choices.video, "old-video");
  assert.equal(restored.voice, "old-voice");
  assert.equal(restored.seconds, 15);
  assert.equal(restored.subtitles, "bilingual");
});

test("restoring an automatic text selection does not resurrect a cached explicit model", () => {
  const restored = restoreSettings(models, "mock", { ...session, model_code: "auto" }, storage);
  assert.equal(restored.choices.text, "current-text");
});

test("settings changed within a project refresh the editor without resetting it on name or pin changes", () => {
  const key = sessionSettingsKey(session);
  assert.equal(sessionSettingsKey({ ...session, name: "renamed", pinned: true, revision: 42 }), key);
  for (const changes of [
    { voice_id: "old-voice" }, { resolution: "720p" }, { voiceover: false },
    { model_overrides: { ...session.model_overrides, video: "old-video" } },
    { delivery: { ...session.delivery, subtitles: "en" } },
    { delivery: { ...session.delivery, ambient_audio: true } },
  ]) assert.notEqual(sessionSettingsKey({ ...session, ...changes }), key);
});

test("project model choices preserve fixed duration, aspect ratio, image size and audio mode", () => {
  const video = models.find(model => model.id === "current-video");
  assert.equal(modelSupportsProject(video, "mock", session), true);
  assert.equal(modelSupportsProject({ ...video, resolutions: ["768P"] }, "mock", session), true);
  assert.equal(modelSupportsProject({ ...video, durations: [5, 10] }, "mock", session), false);
  assert.equal(modelSupportsProject({ ...video, aspect_ratios: ["16:9"] }, "mock", session), false);
  assert.equal(modelSupportsProject({ ...video, native_audio: false }, "mock",
    { ...session, native_audio: true }), false);
  const image = models.find(model => model.id === "image");
  assert.equal(modelSupportsProject(image, "mock", { ...session, image_size: "2K" }), false);
  assert.equal(modelSupportsProject({ ...video, durations: [5, 10] }, "mock", null), true);
});
