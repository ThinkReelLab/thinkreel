/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "./i18n.js";

import { isActiveJob, jobStage, variantJobTarget } from "./productionProgress.js";
import { productionShots } from "./productionShots.js";
import { userError } from "./publicErrors.js";

export function orderedJobs(jobs = []) {
  return [...jobs].sort((a, b) => (a.updated_at || a.created_at || "").localeCompare(b.updated_at || b.created_at || "")
    || (a.created_at || "").localeCompare(b.created_at || "") || (a.id || "").localeCompare(b.id || ""));
}

export function currentJob(jobs = []) {
  const ordered = orderedJobs(jobs);
  return ordered.filter(isActiveJob).at(-1) || ordered.at(-1);
}

export function recoveryMessage(text = "") {
  return text ? userError(text) : "";
}

const referencePlanReasons = {
  evidence: "画面引用的内容无法在原剧本或素材中核对。请补充对应的场景或细节，或导入已有参考图。",
  anchor: "画面的主体或地点无法与原文对应。请写明具体主体和地点，或导入已有参考图。",
  multiple_frames: "画面描述混入了多个时刻或拼贴。请改成一个地点、一个时刻，或导入已有参考图。",
  capacity: "必保留的画面信息超出当前图片模型的长度限制。请精简描述和固定特征，或导入已有参考图。",
  format: "系统未能整理出完整的单帧画面计划。请简化该素材的画面描述，或导入已有参考图。",
};

export function referencePlanProblems(project, job) {
  if (job?.status !== "failed" || !job.id) return [];
  return (project?.assets || []).flatMap(asset => {
    const issue = asset.preparation?.reference_plan_issue;
    if (issue?.job_id !== job.id || !Array.isArray(issue.reasons)) return [];
    const reasons = issue.reasons.flatMap(reason => Object.hasOwn(referencePlanReasons, reason)
      ? [t(referencePlanReasons[reason])] : []);
    return reasons.length ? [{ asset, reasons }] : [];
  });
}

export function storyboardQualityWait(project, job, referenceRepairs = {}, allowLegacy = false) {
  if (job?.status !== "failed" || !job.id || job.storyboard_incident) return [];
  return (project?.episodes || []).flatMap(episode => {
    if (episode.storyboard_approved && job.stage === "storyboard") return [];
    const draft = episode.storyboard_draft || {};
    const state = draft.quality_optimization || {};
    const referenceRecovery = draft.reference_recovery_job_id === job.id;
    const legacy = allowLegacy && !draft.reference_recovery_job_id
      && job.episode_numbers?.includes(episode.script.number)
      && ["storyboard", "optimize", "auto"].includes(job.stage)
      && /^(?:新参考图尚未通过画面复核。|分镜参考图与确认内容不一致。)/.test(job.error || "");
    if (!referenceRecovery && !legacy && (state.job_id !== job.id || !["needs_edit", "paused"].includes(state.status))) return [];
    return (episode.shots || []).filter(shot => !shot.clip?.file && !shot.remote?.task_id
      && (!job.payload?.shot_ids?.length || job.payload.shot_ids.includes(shot.id))
      && (referenceRepairs[shot.id]?.length || !legacy && shot.preflight?.status === "blocked"))
      .map(shot => ({ episode: episode.script.number, shot, references: referenceRepairs[shot.id] || [] }));
  });
}

export function historicalReferenceRepairs(job, waiting) {
  if (job?.status !== "failed") return [];
  const reports = new Map();
  for (const { reference_report: report } of job.events || []) {
    if (report?.shots) reports.set(report.episode, report.shots);
  }
  const currentIds = new Set(waiting.filter(item => item.references.length).map(item => item.shot.id));
  return [...reports].flatMap(([episode, shots]) =>
    shots.filter(row => !currentIds.has(row.shot_id)).map(row => ({ episode, ...row })));
}

export function historicalShots(project, job) {
  const shots = productionShots(project, job?.episode_numbers);
  if (!job) return shots.filter(item => item.playable || Object.keys(item.shot.remote || {}).length
    || item.shot.preflight?.reference_block);
  return job.payload?.shot_ids?.length ? shots.filter(item => job.payload.shot_ids.includes(item.shot.id)) : shots;
}

export function blockedReferenceShots(items) {
  return items.filter(({ shot, playable }) => !playable &&
    (shot.preflight?.reference_block || shot.remote?.error?.kind === "input_image_rejected"));
}

export function openHistoricalShots(items, onRecover) {
  const target = items.find(item => !item.playable && (item.state === "failed" || item.shot.preflight?.reference_block))
    || items.find(item => !item.playable && item.shot.preflight?.status === "blocked")
    || items.find(item => !item.playable) || items[0];
  if (target) onRecover({ ...target, scopeKeys: items.map(item => item.key) });
}

export function failureSummary(job, project) {
  const text = job?.error || t("任务未完成，请查看错误详情");
  const target = variantJobTarget(project, job);
  if (target?.asset) {
    const status = target.candidate?.status;
    const reason = status === "generated" ? t("候选图已生成，保存未完成，请在素材卡片继续保存。")
      : status === "submitting" ? t("供应商未返回可确认的结果。系统不会自动再提交，原图仍可使用。")
      : `${userError(text)} ${t("原图仍可使用。")}`;
    return t("「{0}」变体 {1}：{2}", [target.asset.name, target.index + 1, reason]);
  }
  const plans = referencePlanProblems(project, job);
  if (plans.length && text.startsWith("参考素材画面计划需处理；"))
    return t("参考素材「{0}」的画面计划未通过检查。已通过的素材可继续生成。",
    [plans.map(({ asset }) => asset.name).join("、")]);
  if (project?.script_draft?.quality_status === "needs_repair"
      && project.script_draft.job_id === job?.id && job?.status === "failed"
      && userError(text) === userError("")) {
    return userError("草稿已保存，尚未通过验收");
  }
  // A saved provider rejection is historical context, not the cause of every later retry.
  const referenceFailure = /PrivacyInformation|真人信息检查|参考图仍是已拒绝/.test(text);
  const scopedFailures = referenceFailure ? blockedReferenceShots(historicalShots(project, job)) : [];
  if (scopedFailures.length) {
    const item = scopedFailures[0];
    const reference = item.shot.preflight?.rejected_references?.[0] || item.shot.remote?.error?.reference
      || item.shot.remote?.error?.references?.[0];
    const asset = project?.assets?.find(value => value.id === reference?.asset_id);
    if (item.shot.preflight?.reference_block && item.shot.remote?.error?.kind !== "input_image_rejected")
      return t("第 {0} 集镜头 {1} 的参考图{2}需要更换；此镜头尚未提交，其他已完成片段保留。",
        [item.episode, item.shot.order, asset ? `「${asset.name}」` : ""]);
    return t("第 {0} 集镜头 {1} 的参考图{2}未通过真人信息检查。请在镜头处理面板替换图片；其他镜头结果保留。",
      [item.episode, item.shot.order, asset ? `「${asset.name}」` : ""]);
  }
  if (/OutputImageSensitiveContentDetected|output image may contain sensitive|参考图片被供应商拒绝|参考图片未通过内容检查/i.test(text)) {
    const failed = (project?.assets || []).filter(asset =>
      [asset.reference, ...(asset.variants || [])].some(record => record?.error?.kind === "content_rejected"));
    return t("{0}参考图片未通过内容检查，请在素材卡片中修改描述或导入图片后继续。", [failed.length ? failed.map(asset => asset.name).join("、") + "：" : ""]);
  }
  if (/余额不足|insufficient[ _-]?(?:balance|credit|quota)|Arrearage/i.test(text))
    return userError(text);
  if (/validation errors?|extra_forbidden|Extra inputs are not permitted/i.test(text))
    return t("模型返回格式未通过校验，制作已停止；请查看错误详情");
  const failed = jobStage(job || {}) === "video"
    ? productionShots(project, job?.episode_numbers).filter(item => item.state === "failed") : [];
  if (failed.length && /供应商视频任务|视频生成失败/.test(text)) {
    const locations = failed.map(item => t("第 {0} 集镜头 {1}", [item.episode, item.shot.order])).join("、");
    return text.length < 180 && text.includes("镜头") ? recoveryMessage(text) : t("{0}视频生成失败，已完成片段仍可查看", [locations]);
  }
  return userError(text);
}
