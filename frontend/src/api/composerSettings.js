/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { initialChoices, modelKinds, selectModel } from "./modelSelection.js";

const prefix = "thinkreel-composer-v1";
export const settingsKey = (mode, session) =>
  `${prefix}:${mode}:${session?.id || "new"}:${session?.project_id || "draft"}`;
const latestKey = mode => `${prefix}:${mode}:latest`;
const choicesKey = (mode, session) => `thinkreel-models-v2:${mode}:${session?.id || "new"}`;

function read(storage, key) {
  try {
    const value = JSON.parse(storage?.getItem(key) || "null");
    if (!value || typeof value !== "object" || Array.isArray(value)) return null;
    const result = {};
    if (value.choices && typeof value.choices === "object") result.choices =
      Object.fromEntries(modelKinds.filter(kind => typeof value.choices[kind] === "string")
        .map(kind => [kind, value.choices[kind]]));
    for (const key of ["resolution", "ratio", "imageSize", "voice", "contentLanguageChoice"]) {
      if (typeof value[key] === "string") result[key] = value[key];
    }
    if (Number.isFinite(value.seconds) && value.seconds > 0) result.seconds = value.seconds;
    if (["native", "voiceover", "silent"].includes(value.audio)) result.audio = value.audio;
    if (typeof value.ambientAudio === "boolean") result.ambientAudio = value.ambientAudio;
    if (["zh", "en", "bilingual", "none"].includes(value.subtitles)) result.subtitles = value.subtitles;
    return result;
  } catch { return null; }
}

// Normalize in one pass so selects and the summary always describe the same request.
export function compatibleSettings(settings, models, mode, session) {
  const result = { ...settings };
  const video = selectModel(models, mode, "video", result.choices.video);
  const image = selectModel(models, mode, "image", result.choices.image);
  const speech = selectModel(models, mode, "speech", result.choices.speech);
  const ratios = (video?.aspect_ratios || []).filter(ratio => image?.aspect_ratios?.includes(ratio));
  if (!session?.project_id && ratios.length && !ratios.includes(result.ratio)) result.ratio = ratios[0];
  if (!session?.project_id && result.audio === "native" && video && !video.native_audio) result.audio = "voiceover";
  const resolutions = video?.resolutions || [];
  if (resolutions.length && !resolutions.includes(result.resolution))
    result.resolution = resolutions.includes("720p") ? "720p" : resolutions[0];
  const durations = video?.durations || [];
  if (!session?.project_id && durations.length && !durations.includes(Number(result.seconds))) {
    result.seconds = durations.includes(10) ? 10 : durations[0];
  }
  if (!session?.project_id && result.imageSize && !image?.size_profiles?.[result.imageSize]?.[result.ratio]) result.imageSize = "";
  if (result.voice && !speech?.voice_ids?.includes(result.voice)) result.voice = "";
  return result;
}

export function restoreSettings(models, mode, session, storage) {
  const saved = session?.id ? read(storage, settingsKey(mode, session)) : read(storage, latestKey(mode));
  // Model preferences belong to the conversation; production specifications belong to its project.
  const savedChoices = session?.id
    ? read(storage, choicesKey(mode, session))?.choices || saved?.choices
      || read(storage, settingsKey(mode, { id: session.id }))?.choices
    : saved?.choices;
  const initial = initialChoices(models, mode, session);
  const choices = { ...initial };
  for (const kind of modelKinds) {
    if (!choices[kind]) choices[kind] = selectModel(models, mode, kind, "")?.id || "";
    const serverSelection = kind === "text" ? session?.model_code : session?.model_overrides?.[kind];
    if (serverSelection) continue;
    const selection = savedChoices?.[kind];
    if (!selection) continue;
    // A removed/unconfigured preference must not replace a working catalog selection.
    const model = selectModel(models, mode, kind, selection);
    if (model) choices[kind] = model.id;
  }
  const video = selectModel(models, mode, "video", choices.video);
  return compatibleSettings({
    resolution: session?.resolution || video?.resolutions?.[0] || "768P",
    seconds: session?.shot_seconds || 10, ratio: session?.ratio || "9:16",
    imageSize: session?.image_size || "", voice: session?.voice_id || "",
    audio: session?.native_audio ? "native" : session?.voiceover === false ? "silent" : "voiceover",
    ambientAudio: session?.delivery?.ambient_audio ?? true,
    subtitles: session?.delivery?.subtitles || "bilingual",
    contentLanguageChoice: session?.content_language || "",
    ...saved, choices,
    ...(session?.project_id ? {
      resolution: session.resolution || video?.resolutions?.[0] || "768P",
      voice: session.voice_id || "",
      seconds: session.shot_seconds, ratio: session.ratio,
      imageSize: session.image_size || "",
      audio: session.native_audio ? "native" : session.voiceover === false ? "silent" : "voiceover",
      contentLanguageChoice: session.content_language || "",
      subtitles: session.delivery?.subtitles || "bilingual",
      ...(typeof session.delivery?.ambient_audio === "boolean"
        ? { ambientAudio: session.delivery.ambient_audio } : {}),
    } : {}),
  }, models, mode, session);
}

// Only accepted setting changes restore the editor; renaming or pinning a chat must not reset it.
export function sessionSettingsKey(session) {
  return JSON.stringify([session?.id, session?.project_id, session?.model_code,
    ...modelKinds.map(kind => session?.model_overrides?.[kind]),
    session?.resolution, session?.shot_seconds, session?.ratio, session?.image_size,
    session?.voice_id, session?.native_audio, session?.voiceover, session?.content_language,
    session?.delivery?.subtitles, session?.delivery?.ambient_audio]);
}

export function saveSettings(settings, mode, session, storage) {
  if (!storage) return false;
  try {
    const value = JSON.stringify(settings);
    storage?.setItem(settingsKey(mode, session), value);
    storage?.setItem(latestKey(mode), value);
    storage?.setItem(choicesKey(mode, session), JSON.stringify({ choices: settings.choices }));
    return true;
  } catch { return false; }
}

export function browserSettingsStorage() {
  try { return globalThis.localStorage; } catch { return undefined; }
}

export function modelPreferences(choices, settings) {
  return { Model: choices.text || "auto",
    ModelOverrides: Object.fromEntries(Object.entries(choices).filter(([kind, id]) => kind !== "text" && id)),
    ...(settings ? { Resolution: settings.resolution, VoiceId: settings.voice || "",
      ...(typeof settings.ambientAudio === "boolean" ? {
        Delivery: { subtitles: settings.subtitles, ambient_audio: settings.ambientAudio } } : {}) } : {}) };
}
