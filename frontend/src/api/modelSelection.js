/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

export const modelKinds = ["text", "image", "video", "speech"];
export const modelAvailable = (model, mode) => mode === "mock" || (model.configured && model.priced);
export const modelLabel = model => model.model?.startsWith("ep-")
  ? (model.version && !model.version.startsWith("ep-") ? model.version : model.id)
  : model.version || model.model || model.id;

export function selectModel(models, mode, kind, selection, options = {}) {
  let candidates = models.filter(model => model.kind === kind && modelAvailable(model, mode));
  if (selection && selection !== "auto") candidates = candidates.filter(model =>
    model.id === selection || model.aliases?.includes(selection));
  candidates = candidates.filter(model => {
    const { ratio, resolution, seconds, audio, imageSize, voice } = options;
    if (["image", "video"].includes(kind) && ratio && !model.aspect_ratios?.includes(ratio)) return false;
    if (kind === "video") return (!resolution || model.resolutions?.includes(resolution))
      && (!seconds || model.durations?.includes(Number(seconds))) && (audio !== "native" || model.native_audio);
    if (kind === "image" && imageSize) return !!model.size_profiles?.[imageSize]?.[ratio];
    if (kind === "speech" && voice) return model.voice_ids?.includes(voice);
    return true;
  });
  const price = model => kind === "video" ? (
    (!(model.native_audio && (options.audio === "native" || options.ambientAudio !== false))
      ? model.silent_unit_prices_by_resolution?.[options.resolution] : undefined)
    ?? model.unit_prices_by_resolution?.[options.resolution] ?? model.unit_price) : model.unit_price;
  return candidates.sort((a, b) => Number(!!b.default) - Number(!!a.default)
    || price(a) - price(b) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))[0];
}

export function modelSupportsProject(model, mode, session) {
  if (!session?.project_id || !["image", "video"].includes(model.kind)) return true;
  return !!selectModel([model], mode, model.kind, model.id, {
    ratio: session.ratio, seconds: session.shot_seconds, imageSize: session.image_size,
    audio: session.native_audio ? "native" : session.voiceover === false ? "silent" : "voiceover",
  });
}

export function initialChoices(models, mode, session) {
  const options = session ? { ratio: session.ratio, resolution: session.resolution,
    seconds: session.shot_seconds, imageSize: session.image_size, voice: session.voice_id,
    ambientAudio: session.delivery?.ambient_audio ?? true,
    audio: session.native_audio ? "native" : session.voiceover === false ? "silent" : "voiceover" } : {};
  return Object.fromEntries(modelKinds.map(kind => {
    // 聊天选择由 model_code 决定，model_overrides.text 是服务端记录的实际执行模型。
    // model_code determines chat selection; model_overrides.text records the server's actual execution
    // model.
    const saved = kind === "text" ? session?.model_code : session?.model_overrides?.[kind];
    if (saved && saved !== "auto") {
      const model = models.find(model => model.kind === kind
        && (model.id === saved || model.aliases?.includes(saved)));
      return [kind, model?.id || saved];
    }
    const model = selectModel(models, mode, kind, "", options);
    return [kind, model?.id || ""];
  }));
}
