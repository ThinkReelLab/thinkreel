/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "./i18n.js";

import { isActiveJob, jobStage, stageLabels, stageProgress } from "./productionProgress.js";
import { orderedJobs } from "./productionJobs.js";

const messages = {
  script: "剧本内容返回后会自动更新。",
  discover: "正在整理角色、场景与视觉参考，完成后自动显示素材清单。",
  references: "图片会逐张保存，完成后自动显示在素材卡片中。",
  variants: "正在准备不同角度的参考图片，已完成图片可先查看。",
  storyboard: "正在设计画面、运镜与对白，首稿返回后自动展示，审稿期间也可阅读。",
  prompts: "正在准备各镜头的视频生成提示词，完成后自动更新。",
  video: "正在检查制作条件和处理视频任务，已完成片段可先预览。",
  voice: "正在生成配音并核对时长，完成后自动更新。",
  edit: "正在合成音视频与字幕，完成后自动展示成片。",
  optimize: "正在优化声音、台词与字幕，完成后自动更新，已完成片段保留。",
  postprocess: "正在处理音视频，结果保存后自动显示。",
  auto: "正在准备下一步制作，进度会自动更新。",
};

export function stageActivity(project, jobs = [], next, { stages, episodeNumber } = {}) {
  const candidates = orderedJobs(jobs).filter(job => isActiveJob(job)
    && (!stages || stages.includes(jobStage(job, next)))
    && (episodeNumber === undefined || !job.episode_numbers?.length || job.episode_numbers.includes(episodeNumber)));
  const job = candidates.filter(value => value.status === "running").at(-1) || candidates.at(-1);
  if (!job) return null;
  const stage = jobStage(job, next);
  const revisingOptions = job.payload?.script_operation === "revise_options";
  const repairing = stage === "storyboard" && job.payload?.storyboard_operation === "repair";
  const autoConfirm = repairing && job.payload?.confirm_after_repair;
  const events = [];
  // 只解析当前阶段的记录，防止自动任务沿用上一阶段的集数。
  // Parse only current-stage records so automatic tasks do not reuse episode numbers from a previous
  // stage.
  for (const event of [...(job.events || [])].reverse()) {
    const eventStage = event.stage || event.message?.match(/^开始 (\w+)$/)?.[1];
    if (eventStage && eventStage !== stage) break;
    events.push(event);
    if (event.message === `开始 ${stage}`) break;
  }
  const scope = events.find(event => /第\s*\d+\s*集/.test(event.message || ""));
  const currentEpisode = scope ? Number(scope.message.match(/第\s*(\d+)\s*集/)[1]) : null;
  const waiting = job.status === "queued" || (episodeNumber !== undefined
    && currentEpisode !== null && currentEpisode !== episodeNumber);
  const draft = stage === "storyboard"
    ? project.episodes?.find(episode => episode.script.number === (episodeNumber ?? currentEpisode))?.storyboard_draft
    : stage === "script" ? project.script_draft : null;
  const reviewing = !waiting && draft?.job_id === job.id
    && (stage === "storyboard" ? draft.shots?.length : draft.candidates?.length);
  const label = job.cancel_requested ? t("正在停止制作")
    : revisingOptions ? t(waiting ? "等待修改方向初稿" : "正在修改方向初稿")
    : waiting ? t("等待{0}", [t(stageLabels[stage] || "制作")])
    : repairing ? autoConfirm ? t("正在自动修复并确认分镜") : t("正在调整分镜声音与画面")
    : reviewing ? t("正在{0}{1}", [t(draft.round ? "优化并复审" : "审阅"), t(stage === "script" ? "剧本" : "分镜")])
    : t("正在{0}", [t(({ script: "创作剧本", discover: "整理角色与场景", references: "生成参考素材",
      variants: "生成素材变体", storyboard: "生成分镜", prompts: "准备视频提示词", video: "制作视频",
      voice: "制作配音", edit: "合成成片", optimize: "质检优化", postprocess: "处理音视频",
      auto: "准备制作" })[stage] || "制作")]);
  const progress = stageProgress(project, episodeNumber === undefined ? job
    : { ...job, episode_numbers: [episodeNumber] }, next);
  if (episodeNumber !== undefined && waiting && currentEpisode !== null && currentEpisode !== episodeNumber
    && progress.total > 0 && progress.done >= progress.total && stage !== "edit") return null;
  const start = events.find(event => event.message === `开始 ${stage}`);
  return { job, stage, waiting, currentEpisode, reviewing: !!reviewing, label,
    message: job.cancel_requested ? t("正在收尾，已完成的内容会保留。")
      : waiting ? currentEpisode !== null && episodeNumber !== undefined && currentEpisode !== episodeNumber
        ? t("正在处理第 {0} 集，本集排队等待，完成后自动更新。", [currentEpisode])
        : t("任务已排队，开始处理后进度会自动更新。")
      : repairing ? autoConfirm
        ? t("正在按模型能力调整分镜并检查对白、画面与时间窗，通过后自动完成确认。处理进度会持续更新。")
        : t("正在按当前声音方案调整对白、画面与时间窗。原分镜和参考素材会保留，通过检查后自动更新，请重新审阅。")
      : revisingOptions ? t("正在修改方向初稿，完成后会自动更新。")
      : stage === "script" && project.script_choice && !project.selected_script
        ? t("只精修已选的一稿，通过验收后才能继续制作。")
      : reviewing ? t("首稿已返回，可先查看。内容仍可能调整，审阅完成后再确认。")
        : messages[stage] || messages.auto,
    count: !repairing && progress.total > 0 ? t("已完成 {0} / {1} {2}", [progress.done, progress.total, progress.unit]) : "",
    startedAt: start?.at || job.created_at,
    clockLabel: start ? t("本阶段已等待") : t("任务已等待"),
  };
}
