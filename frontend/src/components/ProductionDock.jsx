/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import React, { useState } from "react";
import { completedJobResult, isActiveJob, latestStep, scriptWaitNotice, stageLabels, stageProgress } from "../productionProgress";
import { productionShots } from "../productionShots";
import ProductionShots from "./ProductionShots";
import { failureSummary, historicalShots, openHistoricalShots, referencePlanProblems, storyboardQualityWait } from "../productionJobs";
import ProductionStop from "./ProductionStop";

export default function ProductionDock({ snapshot, job, api, onError, onRecover, onShowStoryboard, onCancelJob, onDirection }) {
  const [expanded, setExpanded] = useState(false);
  const progress = stageProgress(snapshot.project, job, snapshot.next);
  const items = productionShots(snapshot.project, job.episode_numbers);
  const active = isActiveJob(job);
  const completed = job.status === "succeeded" ? completedJobResult(job, snapshot.project) : null;
  const notice = scriptWaitNotice(job, snapshot.next);
  const history = historicalShots(snapshot.project);
  const plans = referencePlanProblems(snapshot.project, job);
  const waiting = storyboardQualityWait(snapshot.project, job, snapshot.storyboard_reference_repairs, true);
  return <div className={`production-dock${job.status === "failed" ? " failed" : ""}`}>
    <div className="production-dock-line">
      <div>{active && <i className="progress-dot" />}<b>{active ? t(stageLabels[progress.stage])
        : waiting.length ? t("部分镜头待处理") : job.status === "failed" ? t("制作失败") : job.status === "cancelled" ? t("已取消")
          : completed?.label || t("本轮已完成")}</b>
        <span className="production-dock-step" title={job.status === "failed" ? failureSummary(job, snapshot.project) : ""}
          >{t(job.status === "failed" ? failureSummary(job, snapshot.project)
            : latestStep(job, snapshot.project))}</span></div>
      <div className="production-dock-actions">
        <ProductionStop job={job} onCancel={onCancelJob} onError={onError} />
        {plans.length > 0 || waiting.length > 0 ? <button onClick={() => {
          const card = document.getElementById(`production-job-${job.id}`);
          if (card) {
            card.scrollIntoView({ block: "nearest" });
            card.focus({ preventScroll: true });
          }
        }}>{t(waiting.length ? "查看原因和处理方式" : "查看待处理素材")}</button> : onShowStoryboard && snapshot.project.episodes?.length > 0
          && <button onClick={() => onShowStoryboard()}>{t("查看分镜 ↑")}</button>}
        {onRecover && history.length > 0 && <button onClick={() => openHistoricalShots(history, onRecover)}>{t("处理历史镜头")}</button>}
        <span className="production-dock-count" role="status">{!active
          ? items.length ? t("视频片段 {0} / {1} 可预览", [items.filter(item => item.playable).length, items.length]) : ""
          : progress.percent !== null
          ? t("已完成 {0} / {1} {2}", [progress.done, progress.total, progress.unit])
          : job.status === "queued" ? t("等待后台处理") : t("正在处理")}</span>
        {!!items.length && <button aria-expanded={expanded} aria-controls="dock-shot-list"
          onClick={() => setExpanded(value => !value)}>{expanded ? t("收起镜头") : t("查看镜头")} {expanded ? "⌄" : "⌃"}</button>}
      </div>
    </div>
    {notice && <p className="progress-wait-note" role="status">{t(notice)}</p>}
    {expanded && !!items.length && <div id="dock-shot-list" className="production-dock-panel">
      <ProductionShots project={snapshot.project} episodeNumbers={job.episode_numbers}
        api={api} onError={onError} onRecover={onRecover} onDirection={onDirection} compact />
    </div>}
  </div>;
}
