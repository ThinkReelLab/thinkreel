/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "./i18n.js";

export function videoPrerequisite(project, number, shot) {
  const episode = project?.episodes?.find(item => item.script.number === number);
  if (!project?.selected_script) return { reason: t("请先选择剧本方案。"), action: "production" };
  if (shot) {
    if (!episode?.storyboard_approved)
      return { reason: t("第 {0} 集分镜已生成，确认后才能制作视频。", [number]), action: "storyboard" };
    for (const id of shot.asset_ids || []) {
      const asset = (project.assets || []).find(item => item.id === id);
      const name = asset?.name || id;
      if (!asset?.approved || asset.reference?.status !== "ready")
        return { reason: t("此镜头的参考素材「{0}」尚未准备并确认。", [name]), action: "production" };
      const index = shot.asset_variants?.[id];
      if (index != null && asset.variants?.[index]?.status !== "ready")
        return { reason: t("此镜头的参考素材「{0}」所选变体尚未准备完成。", [name]), action: "production" };
    }
    return null;
  }
  const assets = project.assets || [];
  if (!assets.length || assets.some(asset => !asset.approved))
    return { reason: t("请先确认参考素材。"), action: "production" };
  if (assets.some(asset => asset.variants?.length !== project.brief.variants_per_asset
    || (asset.variants || []).some(variant => variant.status !== "ready")))
    return { reason: t("参考素材变体尚未准备完成，请继续制作。"), action: "production" };
  const planned = Math.floor(project.brief.episode_seconds / project.brief.shot_seconds);
  if (!episode?.shots?.length || episode.shots.length !== planned)
    return { reason: t("本集分镜尚未全部完成，请先查看分镜进度。"), action: "storyboard" };
  if (!episode.storyboard_approved)
    return { reason: t("第 {0} 集分镜已生成，确认后才能制作视频。", [number]), action: "storyboard" };
  if (episode.shots.some(shot => !shot.request || !Object.keys(shot.request).length))
    return { reason: t("分镜已确认，视频生成提示词尚未准备完成。请继续制作，系统会先准备提示词。"), action: "production" };
  return null;
}

export function productionShots(project, episodeNumbers = []) {
  return (project?.episodes || [])
    .filter(episode => !episodeNumbers.length || episodeNumbers.includes(episode.script.number))
    .flatMap(episode => {
      return (episode.shots || []).map(shot => {
        // 镜头只有存在已保存且可播放的产物时才能预览。
        // Only a saved, playable artifact makes a shot available for preview.
        const playable = !!(shot.clip?.file || shot.clip?.filename);
        const state = playable ? "ready" : ({
          submitted: "generating", succeeded: "downloading", submitting: "checking", failed: "failed",
        }[shot.remote?.status] || "pending");
        return { key: `${episode.script.number}:${shot.id}`, projectId: project.id, episode: episode.script.number, shot,
          storyboardLabel: episode.storyboard_approved ? t("分镜已确认") : t("分镜已生成 · 待确认"),
          generationBlock: videoPrerequisite(project, episode.script.number, shot),
          playable, state, label: ({ ready: t("视频可预览"), generating: t("视频生成中"), downloading: t("视频下载中"),
            checking: t("视频提交结果未确认"), failed: t("视频生成失败"), pending: t("视频未生成") })[state] };
      });
    });
}
