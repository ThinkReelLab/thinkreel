/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import React from "react";
import { completedJobResult, isActiveJob, latestStep, stageLabels, jobStage } from "../productionProgress";
import { blockedReferenceShots, orderedJobs, failureSummary, historicalShots, openHistoricalShots, referencePlanProblems, storyboardQualityWait, historicalReferenceRepairs } from "../productionJobs";
import { MediaPreview } from "./MediaPreview";
import { referenceRepairReason } from "./QualityRecovery";

const statuses = { succeeded: "本轮已完成", failed: "制作失败", cancelled: "已取消" };

function JobResult({ job, project, api, onError, onRecover, onEditReference, textRecoveries, referenceRepairs, latest = false }) {
  const at = job.updated_at || job.created_at;
  const scoped = historicalShots(project, job);
  const referenceFailures = job.status === "failed" && ["auto", "optimize", "video"].includes(job.stage)
    ? blockedReferenceShots(scoped) : [];
  const shots = jobStage(job) === "video" ? scoped : [];
  const planProblems = referencePlanProblems(project, job);
  const completed = latest && job.status === "succeeded" ? completedJobResult(job, project) : null;
  const recovery = textRecoveries.find(item => item.operation === "storyboard" && item.job_id === job.id);
  const waiting = !recovery ? storyboardQualityWait(project, job, referenceRepairs, latest) : [];
  const previousReferenceRepairs = historicalReferenceRepairs(job, waiting);
  const waitingLabel = waiting.length ? t("部分镜头待处理") : "";
  return <article id={`production-job-${job.id}`} tabIndex={-1}
    className={`job${latest ? " latest-job" : ""} ${job.status}`} aria-label={latest ? t("最新任务结果") : t("历史任务结果")}>
    <div className="job-result-head">
      <span>{t(stageLabels[job.stage] || "制作任务")}<span className={`job-status ${job.status}`}>{waitingLabel || completed?.label || t(statuses[job.status])}</span>
        {!!job.episode_numbers?.length && t(" · 第 {0} 集", [job.episode_numbers.join("、")])}</span>
      {at && <time dateTime={at}>{new Date(at).toLocaleString("zh-CN", { hour12: false })}</time>}
    </div>
    {latest && <span className="job-current-label">{t("最新结果")}</span>}
    {job.status === "succeeded" && <p className="job-step">{latestStep(job, latest ? project : undefined)}</p>}
    {job.status === "failed" && <p className="error">{job.storyboard_incident
      ? t(job.storyboard_incident.gateway_error
        ? "模型服务返回 HTTP {0}，后续任务已恢复分镜。"
        : "分镜文本请求中断，后续任务已恢复分镜。", [job.storyboard_incident.gateway_error])
      : recovery
      ? t([502, 503, 504, 522, 523, 524].includes(recovery.http_status)
        ? "模型服务异常（HTTP {0}），分镜草稿已保存。" : "分镜文本请求未返回可确认结果，草稿已保存。",
      [recovery.http_status]) : failureSummary(job, project)}</p>}
    {recovery && <a href={`#text-recovery-${recovery.input_key}`}>{t("查看分镜恢复选项")}</a>}
    {waiting.map(({ episode, shot, references }) => <div key={shot.id}>
      <b>{t("第 {0} 集 · 镜头 {1}", [episode, shot.order])}</b>
      {references.length ? references.map(ref => <p key={ref.slot}>{ref.name}：{referenceRepairReason(ref)}</p>)
        : <p>{shot.preflight?.technical_issues?.[0]?.evidence || shot.preflight?.issues?.[0]}</p>}
      <a href={`#quality-shot-${shot.id}`}>{t("查看原因和处理方式")}</a>
    </div>)}
    {!!previousReferenceRepairs.length && <details>
      <summary>{t("查看当时的参考图复核记录")}</summary>
      {previousReferenceRepairs.map(({ episode, shot_id, order, references }) => <div key={`${episode}:${shot_id}`}>
        <b>{t("第 {0} 集 · 镜头 {1}", [episode, order])}</b>
        {references.map(ref => <p key={ref.slot}>{ref.name}：{referenceRepairReason(ref)}
          {ref.findings?.length ? ` ${ref.findings.join("；")}` : ""}</p>)}
      </div>)}
    </details>}
    {planProblems.map(({ asset, reasons }) => <div key={asset.id}>
      <b>{asset.name}</b>
      {reasons.map(reason => <p key={reason}>{reason}</p>)}
      {onEditReference && <button onClick={() => onEditReference(asset.id)}>{t("修改或导入参考素材")}</button>}
    </div>)}
    {job.error_id && <p className="muted">{t("问题编号：")}{job.error_id}</p>}
    {onRecover && (referenceFailures.length > 0 || shots.length > 0) && <div className="actions">
      {referenceFailures.length > 0
        ? <button onClick={() => openHistoricalShots(referenceFailures, onRecover)}>{t("处理被拒参考图")}</button>
        : <button onClick={() => openHistoricalShots(shots, onRecover)}>{t("处理这次任务的镜头")}</button>}
    </div>}
    <MediaPreview artifact={job.output} api={api} onError={onError} />
  </article>;
}

export default function ProductionJobHistory({ jobs, project, api, onError, onRecover, onEditReference, textRecoveries = [], referenceRepairs = {} }) {
  const terminal = orderedJobs(jobs).filter(job => !isActiveJob(job));
  const latest = jobs.some(isActiveJob) ? null : terminal.at(-1);
  const previous = latest ? terminal.slice(0, -1) : terminal;
  if (!terminal.length) return null;
  const shots = historicalShots(project);
  return <section className="jobs" aria-label={t("制作任务记录")}>
    {onRecover && shots.length > 0 && <div className="history-shot-actions">
      <span>{t("已提交的视频任务可查看进度、预览或恢复")}</span>
      <button onClick={() => openHistoricalShots(shots, onRecover)}>{t("查看视频任务")}</button>
    </div>}
    {!!previous.length && <details className="job-history">
      <summary>{t("历史任务记录 ·")}{previous.length}{t("次")}<span>{t("按结束时间从早到晚")}</span></summary>
      {previous.slice(-8).map(job => <JobResult key={job.id} job={job} project={project} api={api} onError={onError}
        onRecover={onRecover} onEditReference={onEditReference} textRecoveries={textRecoveries} referenceRepairs={referenceRepairs} />)}
      {previous.length > 8 && <p className="muted">{t("显示最近 8 次历史任务")}</p>}
    </details>}
    {latest && <JobResult job={latest} project={project} api={api} onError={onError}
      onRecover={onRecover} onEditReference={onEditReference} textRecoveries={textRecoveries} referenceRepairs={referenceRepairs} latest />}
  </section>;
}
