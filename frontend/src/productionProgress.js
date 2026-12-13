/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "./i18n.js";

export const stageLabels = { optimize: "质检优化", script: "剧本候选", discover: "角色与场景", references: "参考素材",
  variants: "素材变体", storyboard: "分镜", prompts: "视频提示词", video: "视频",
  voice: "配音", edit: "剪辑", auto: "自动制作", postprocess: "音视频处理" };

export const isActiveJob = job => ["queued", "running"].includes(job.status);
export function referenceOptimizationProgress(shot, job) {
  if (!job || !isActiveJob(job) || job.payload?.video_operation !== "optimize_reference") return "";
  const state = shot.reference_optimization || {};
  if (state.job_id !== job.id) return t("参考图优化已排队");
  if (shot.remote?.task_id && ["submitted", "submitting", "succeeded"].includes(shot.remote.status)
      && !shot.clip?.file) {
    return t(shot.remote.status === "succeeded"
      ? "参考图已保存，正在下载视频" : "参考图已保存，等待视频模型返回");
  }
  if (state.status === "ready") return t("参考图已保存，正在预检并继续制作");
  const references = job.payload.references || [];
  const done = references.filter(ref => state.slots?.[ref.key]?.status === "ready").length;
  return t("正在优化参考图，已保存 {0}/{1} 张", [done, references.length]);
}
const present = value => value && Object.keys(value).length > 0;
const count = (items, predicate) => items.filter(predicate).length;
const exportedForJob = (episode, job) => !!episode.output?.file && !episode.output.reexport_required
  && !episode.preflight?.export_issue && (!job.payload?.reexport || episode.output.export_job_id === job.id);

export function jobStage(job, next) {
  if (job.stage !== "auto") return job.stage;
  for (const event of [...(job.events || [])].reverse()) {
    // 兼容已在执行的旧任务，新的记录使用明确的 stage 字段。
    // Support already-running legacy tasks; new records use an explicit stage field.
    const stage = event.stage || event.message?.match(/^开始 (\w+)$/)?.[1];
    if (stage && stage !== "auto" && stageLabels[stage]) return stage;
  }
  return isActiveJob(job) ? next?.[0] || "auto" : "auto";
}

export function scriptWaitNotice(job, next) {
  return job?.status === "running" && jobStage(job, next) === "script"
    ? job.payload?.script_operation === "revise_options"
      ? t("正在修改方向初稿，完成后会自动更新。")
      : t("为保证剧本创作质量，分集剧本的创作与审阅需要一定时间，请耐心等待。完成后将自动更新进度。")
    : "";
}

export function stageProgress(project, job, next) {
  const stage = jobStage(job, next);
  const assets = project.assets || [];
  const numbers = job.episode_numbers || [];
  const episodes = (project.episodes || []).filter(e => !numbers.length || numbers.includes(e.script.number));
  const shots = episodes.flatMap(e => e.shots || []);
  const planned = episodes.length * (project.brief.episode_seconds / project.brief.shot_seconds);
  let done = 0, total = null, unit = "", detail = "";
  if (stage === "script") {
    if (job.payload?.script_operation === "revise_options") {
      total = job.payload.all_options ? project.script_options?.length || 3 : 1;
      done = (project.script_revisions || []).some(item => item.job_id === job.id) ? total : 0;
      unit = t("份方向初稿");
      detail = t("整份新版完成后更新候选，上一版保留供对照");
    } else if (job.payload?.script_operation === "revise") {
      total = numbers.length;
      done = (project.script_revisions || []).some(item => item.job_id === job.id) ? total
        : project.script_draft?.job_id === job.id ? Object.keys(project.script_draft.completed || {}).length : 0;
      unit = t("集剧本修改");
      detail = t("整份新版完成后更新候选，上一版保留供对照");
    } else if (job.payload?.script_choice || (job.events || []).some(e => /集已选剧本/.test(e.message))) {
      total = project.brief.episodes;
      done = (project.candidates || []).find(c => c.id === (job.payload?.script_choice || project.script_choice))
        ?.episodes?.length || 0;
      unit = t("集已验收剧本");
    } else if ((job.events || []).some(e => /三个剧本初稿/.test(e.message))) {
      total = 3;
      done = project.script_options?.length || 0;
      unit = t("份方向初稿");
    } else {
      total = project.brief.episodes * 3;
      done = (project.candidates || []).reduce((sum, c) => sum + (c.episodes || []).length, 0);
      unit = t("份分集剧本");
    }
  } else if (stage === "references") {
    const scopedAssets = job.payload?.asset_ids?.length
      ? assets.filter(a => job.payload.asset_ids.includes(a.id)) : assets;
    total = scopedAssets.length;
    done = count(scopedAssets, a => a.reference?.status === "ready");
    unit = t("张参考图");
  } else if (stage === "variants") {
    const target = variantJobTarget(project, job);
    if (target) {
      total = 1;
      done = target.candidate?.status === "ready" || job.status === "succeeded" ? 1 : 0;
    } else {
      total = assets.length * project.brief.variants_per_asset;
      done = assets.reduce((sum, a) => sum + count((a.variants || []).slice(0, project.brief.variants_per_asset),
        v => v.status === "ready"), 0);
    }
    unit = t("张变体图");
  } else if (["storyboard", "prompts", "video"].includes(stage)) {
    total = planned;
    done = stage === "storyboard" ? shots.length
      : count(shots, s => stage === "prompts" ? present(s.request) : present(s.clip));
    unit = stage === "prompts" ? t("条镜头提示词") : t("个镜头");
    if (stage === "video") {
      const waiting = count(shots, s => !present(s.clip) && s.remote?.status === "submitted");
      const downloading = count(shots, s => !present(s.clip) && s.remote?.status === "succeeded");
      const unconfirmed = count(shots, s => !present(s.clip) && s.remote?.status === "submitting");
      detail = [waiting && t("等待模型生成 {0} 个", [waiting]), downloading && t("等待下载完成 {0} 个", [downloading]),
        unconfirmed && t("提交结果待确认 {0} 个", [unconfirmed])].filter(Boolean).join(" · ");
    }
  } else if (stage === "voice") {
    const voiced = shots.filter(s => s.narration);
    total = voiced.length;
    done = count(voiced, s => s.voice?.status === "ready");
    unit = t("段配音");
  } else if (stage === "edit") {
    total = episodes.length;
    done = count(episodes, e => exportedForJob(e, job));
    unit = t("集成片");
  }
  if (stage === "references" || stage === "variants") {
    const target = variantJobTarget(project, job);
    const records = stage === "references" ? assets
      .filter(a => !job.payload?.asset_ids?.length || job.payload.asset_ids.includes(a.id))
      .map(a => a.reference || {})
      : target ? [target.candidate || {}] : assets.flatMap(a => a.variants || []);
    const generating = count(records, r => r.status === "submitting");
    const downloading = count(records, r => r.status === "generated");
    const adapting = count(records, r => r.status === "adapting");
    detail = [generating && (isActiveJob(job) ? t("等待模型返回 {0} 张", [generating]) : t("提交结果待确认 {0} 张", [generating])),
      adapting && isActiveJob(job) && t("自动调整图片表达 {0} 张", [adapting]),
      downloading && t("等待下载完成 {0} 张", [downloading])].filter(Boolean).join(" · ");
  }
  if (stage === "voice") {
    const waiting = count(shots, s => s.voice?.status === "submitting");
    const measuring = count(shots, s => s.voice?.status === "generated");
    const over = count(shots, s => s.voice?.duration_status === "over");
    detail = [waiting && t("等待配音返回 {0} 段", [waiting]), measuring && t("等待时长实测 {0} 段", [measuring]),
      over && t("实测超时 {0} 段，需缩短旁白或调整镜头安排", [over])].filter(Boolean).join(" · ");
  }
  if (stage === "discover") detail = t("正在梳理角色与场景，模型返回后显示素材清单");
  if (stage === "edit") {
    const review = count(episodes, e => e.output?.quality_status === "review");
    const pending = count(episodes, e => e.preflight?.export_issue);
    detail = [review && t("{0} 集预览待优化", [review]), pending && t("{0} 集合成待处理，其他集继续", [pending]),
      done < total && isActiveJob(job) && t("正在合成音视频")].filter(Boolean).join(" · ");
  }
  // 只报告当前阶段的完成项比例，不估算模型内部或整部视频的百分比。
  // Report only completed items in the current stage, not estimated model internals or whole-video
  // percentages.
  const percent = total > 0 ? Math.floor(Math.min(done, total) / total * 100) : null;
  return { stage, done, total, unit, detail, percent };
}

export function variantJobTarget(project, job) {
  const index = job?.payload?.variant_index;
  if (index == null) return null;
  const asset = project?.assets?.find(item => item.id === job.payload.asset_ids?.[0]);
  const draft = asset?.preparation?.variant_candidates?.[index];
  return { asset, index, candidate: draft?.job_id === job.id ? draft.image : null };
}

export function completedJobResult(job, project) {
  const stage = jobStage(job);
  if (job.payload?.script_operation === "revise_options") return { label: t("方向初稿已更新"),
    detail: t("方向初稿修改完成，上一版已保留，可继续比较和选择") };
  if (job.payload?.variant_index != null) return { label: t("候选变体已生成"),
    detail: t("在对应素材下对照确认，采用后才会更换当前变体。") };
  const fallback = { label: t(stage === "storyboard" ? "分镜已生成" : "本轮已完成"),
    detail: t("本轮任务已结束，请查看制作结果") };
  if (stage !== "edit" || !project) return fallback;
  const numbers = job.episode_numbers || [];
  const episodes = (project.episodes || []).filter(e => !numbers.length || numbers.includes(e.script.number));
  if (!episodes.length) return fallback;
  const exported = episodes.filter(e => exportedForJob(e, job));
  if (exported.length < episodes.length) return { label: t("合成待处理"),
    detail: t("已导出 {0} / {1} 集，未完成的分集请查看处理提示", [exported.length, episodes.length]) };
  if (exported.some(e => e.output.quality_status === "review")) return { label: t("预览已生成 · 待优化"),
    detail: t("成片预览已导出，请检查画面、声音与字幕的优化提示") };
  return { label: t("合成已完成"),
    detail: t("第 {0} 集成片已导出，可播放或下载", [exported.map(e => e.script.number).join("、")]) };
}

export function latestStep(job, project) {
  // Terminal tasks must not present an old in-progress checkpoint as current activity.
  if (job.status === "succeeded") return completedJobResult(job, project).detail;
  if (job.status === "cancelled") return t("任务已取消，已完成内容保留");
  if (job.status === "failed") return t("任务已停止，请查看错误详情");
  const event = job.events?.at(-1);
  const message = event?.message || (job.status === "queued" ? t("等待后台开始制作") : t("正在准备制作"));
  const start = message.match(/^开始 (\w+)$/);
  return start ? t("正在制作{0}", [t(stageLabels[start[1]] || "当前阶段")]) : t(message);
}

export function formatDuration(ms) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) return t("{0} 秒", [seconds]);
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? t("{0} 分 {1} 秒", [minutes, seconds % 60]) : t("{0} 时 {1} 分", [Math.floor(minutes / 60), minutes % 60]);
}
