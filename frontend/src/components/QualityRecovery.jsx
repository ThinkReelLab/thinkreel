/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";
import { productionShots } from "../productionShots.js";
import { referenceOptimizationProgress } from "../productionProgress.js";
import React from "react";

const referenceReasons = {
  source_unavailable: "系统无法读取当前参考图。请重新导入原图，或导入符合要求的替代图。",
  source_unverified: "系统还无法核实原图是否有这个问题，尚未生成替代图。请重新复查，或导入可核对的清晰图片。",
  source_conflict: "分镜审稿与原图复查结论不同。请对照画面与下方要求：原图若符合要求，修改镜头描述；原图若有偏差，修正参考图。",
  prompt_capacity: "修复要求和固定特征超出图片模型可用长度。请精简修改要求，保留关键外形，或导入符合要求的图片。",
  unchanged: "候选图与原图相同，没有替换。请明确需要改动的部位，或导入符合要求的图片。",
  generation_failed: "图片服务未能生成替代图。请参考下方要求修改素材，或导入符合要求的图片。",
  candidate_mismatch: "替代图仍未满足画面要求。请按下方复核意见修改素材，或导入符合要求的图片。",
  candidate_download: "替代图已返回，但暂未保存。请继续复查以重试保存，系统不会重新生成。",
  candidate_unverified: "替代图已生成，但尚未通过画面复查。可以继续复查已有候选，不会重新生成同一请求。",
  source_uncertain: "复核无法确认原图是否缺少要求的细节。本次未重做此图。请对照证据：原图已符合时改镜头描述，否则修改或换图。",
  candidate_uncertain: "替代图未能证实已满足画面要求，原图仍在使用。请根据复核证据修改或换图。",
  review_format: "视觉复核返回了无法读取的结果，系统已尝试自动纠正。请切换到其他支持图片输入的文本模型后重新确认，原图仍在使用。",
  review_request_unknown: "视觉复核请求结果未确认，系统已保留原请求，避免重复计费。请先核实原请求结果；也可查看下方要求，按需修改或替换图片。",
  review_unavailable: "视觉复核服务暂不可用。请检查支持图片输入的文本模型配置，或稍后复查当前图片。",
  video_reference_rejected: "当前视频模型已拒绝这张候选图。请更换参考图，原图和已完成内容保留。",
  image_model_changed: "图片模型已切换，本次保留原请求。请恢复原图片模型后复查，或手动导入符合要求的图片。",
};

export function referenceRepairReason(ref) {
  return t(ref.status === "submission_unknown"
    ? "图片请求结果尚未确认，系统已保留原请求，不会重复提交。"
    : referenceReasons[ref.repair_issue] || "分镜审稿发现参考图可能与镜头要求不一致，系统会先核查画面。");
}

function canRetryReference(ref) {
  return ref.retryable !== false && !["rejected", "submission_unknown"].includes(ref.status);
}

export function qualityMessage(episode, shot) {
  return shot.remote?.error?.message || shot.dialogue_check?.issues?.join("；") || shot.narration_timing?.audio_issue?.message ||
    shot.preflight?.issues?.join("；") ||
    [...(episode.output?.quality_issues || []), ...(episode.preflight?.export_issue?.issues || [])]
      .filter(issue => issue.shot_id === shot.id).map(issue => issue.message).join("；") ||
    (shot.voice?.duration_status === "over"
      ? t("配音 {0} 秒，超过可用时间", [Number(shot.voice.seconds).toFixed(2)]) : t("本镜声音或字幕待优化"));
}

export default function QualityRecovery({ project, action, busy, active, jobs = [], pendingAction, onEdit, onRecover,
  referenceRepairs = {}, onEditReference }) {
  if (!project) return null;
  const items = project.episodes.flatMap(episode => episode.shots.filter(shot =>
    referenceRepairs[shot.id]?.length || shot.preflight?.status === "blocked" || shot.voice?.duration_status === "over" ||
    (!shot.clip?.file && shot.remote?.status === "failed" && shot.remote?.error?.kind === "input_image_rejected") ||
    shot.narration_timing?.preparation_status === "review" ||
    shot.dialogue_check?.status === "review" || shot.narration_timing?.audio_issue ||
    [...(episode.output?.quality_issues || []), ...(episode.preflight?.export_issue?.issues || [])]
      .some(issue => issue.shot_id === shot.id))
    .map(shot => ({ episode, shot })));
  if (!items.length) return null;
  const designNumbers = [...new Set(items.filter(({ episode, shot }) => !episode.storyboard_approved
    && referenceRepairs[shot.id]?.length).map(({ episode }) => episode.script.number))];
  const continuationItems = items.filter(({ episode }) => !designNumbers.includes(episode.script.number));
  const numbers = [...new Set(continuationItems.map(item => item.episode.script.number))];
  const needsNarrationEdit = items.some(({ shot }) =>
    shot.voice?.duration_status === "over" &&
    shot.narration_timing?.automatic_repair?.status === "needs_edit");
  const resuming = items.some(({ shot }) => ["needs_edit", "paused"].includes(shot.preflight?.optimization?.status));
  const disputed = items.some(({ shot }) => shot.preflight?.optimization?.status === "needs_edit");
  const hasReferenceRepairs = items.some(({ shot }) => referenceRepairs[shot.id]?.length);
  const noAutomaticReferenceAction = hasReferenceRepairs && items.every(({ shot }) =>
    referenceRepairs[shot.id]?.length && !referenceRepairs[shot.id].some(canRetryReference));
  const optimizing = jobs.some(job => job.stage === "optimize" ||
    project.episodes.some(episode => episode.storyboard_draft?.quality_optimization?.job_id === job.id
      || episode.storyboard_draft?.reference_recovery_job_id === job.id));
  const preparing = active && items.some(({ shot }) => shot.narration_timing?.preparation_status === "preparing");
  return <section className={`quality-recovery quality-workspace${optimizing || preparing ? " processing" : ""}`} aria-label={t("质检优化")}>
    <div className="quality-recovery-heading">
      <div><span className="quality-eyebrow">{t("制作准备")}</span>
        <h3 aria-live="polite">{optimizing || preparing ? t("正在自动处理镜头") : t("有 {0} 个镜头需处理", [items.length])}</h3></div>
      <span className="quality-preserved">✓ {t("已完成素材保留")}</span>
    </div>
    <p className="muted">{optimizing || preparing
      ? t("系统正在修改并复查这些镜头，通过后会继续制作，无需重复点击。")
        : noAutomaticReferenceAction ? t("部分参考图问题需要处理。请按下方列出的原因和操作继续，原图仍然保留。")
      : hasReferenceRepairs ? t("系统会重做下列参考图，只在画面复核通过后替换；请按界面提示确认分镜。")
      : disputed ? t("系统会先核查未收敛问题的当前证据，剔除过期意见，再修复剩余冲突并继续制作。")
        : t("旁白会先检查时长并自动修订；这里保留尚未通过的镜头，便于继续处理。")}</p>
    <div className="quality-cards">{items.map(({ episode, shot }) => {
      const overflow = shot.voice?.duration_status === "over";
      const manual = shot.narration_timing?.automatic_repair?.status === "needs_edit";
      const reference = shot.preflight?.reference_block || shot.remote?.error?.kind === "input_image_rejected";
      const visualRepairs = referenceRepairs[shot.id] || [];
      const rejected = shot.preflight?.rejected_references || shot.remote?.error?.references || [];
      const referenceJob = jobs.find(job => job.payload?.video_operation === "optimize_reference"
        && job.episode_numbers?.includes(episode.script.number) && job.payload.shot_ids?.includes(shot.id));
      const referenceProgress = referenceOptimizationProgress(shot, referenceJob);
      return <article key={shot.id} id={`quality-shot-${shot.id}`} className="quality-recovery-item">
        <div className="quality-item-heading"><b>{t("第 {0} 集 · 镜头 {1}", [episode.script.number, shot.order])}</b>
          <span>{referenceProgress || optimizing || preparing ? t("自动处理中")
            : manual ? t("需要调整旁白")
              : visualRepairs.length && !visualRepairs.some(canRetryReference) ? t("需按说明处理") : t("待优化")}</span></div>
        {referenceProgress && <p role="status">{referenceProgress}</p>}
        {overflow ? <>
          <div className="quality-duration"><span>{t("当前配音")} <b>{Number(shot.voice.seconds).toFixed(2)}s</b></span>
            <span>{t("可用时间")} <b>{(shot.duration - (shot.narration_start || 0)).toFixed(2)}s</b></span></div>
          <p>{manual ? t("自动修订仍未通过时长验收，可在编辑器中调整关键句后继续。")
            : t("系统将缩短旁白并复测配音，通过后再生成视频。")}</p>
        </> : visualRepairs.length ? <p>{t("待修复参考图：{0}", [visualRepairs.map(ref => ref.name).join("、")])}</p>
          : reference ? <p>{t("待修复参考图：{0}", [rejected.map(ref => ref.name).filter(Boolean).join("、")
          || t("请查看检查依据")])}</p> : <p>{t("检查发现画面、声音或字幕需要调整。")}</p>}
        {visualRepairs.map(ref => <div key={ref.slot || ref.asset_id}>
          <p><b>{ref.name}</b>：{referenceRepairReason(ref)}</p>
          {!!ref.evidence?.length && <p>{t("分镜审稿发现：{0}", [ref.evidence.join("；")])}</p>}
          <p>{t("修改建议：")}{ref.fixes.join("；")}</p>
          {!!ref.findings?.length && <p>{t(ref.review_target === "source" ? "原图复核结果：{0}" : "替代图检查结果：{0}", [ref.findings.join("；")])}</p>}
          {onEditReference && ref.status !== "submission_unknown" &&
            <button disabled={busy || active} onClick={() => onEditReference(ref.asset_id, ref.fixes.join("；"), ref.slot)}>
              {t(ref.slot?.includes(":variant:") ? "调整对应变体：{0}" : "调整参考素材：{0}", [ref.name])} <span aria-hidden="true">↗</span>
            </button>}
        </div>)}
        {!visualRepairs.length && <div>
          <p>{qualityMessage(episode, shot)}</p>
          {!!shot.preflight?.technical_issues?.[0]?.fix && <p>{t("修改建议：")}{shot.preflight.technical_issues[0].fix}</p>}
          {shot.narration_timing?.revision_note && <p>{t(shot.narration_timing.revision_note)}</p>}
        </div>}
        {reference && onRecover && <button onClick={() => {
          const item = productionShots(project, [episode.script.number]).find(value => value.shot.id === shot.id);
          if (item) onRecover(item);
        }}>{t("处理被拒参考图")} <span aria-hidden="true">↗</span></button>}
        {(!reference && !visualRepairs.length || visualRepairs.some(ref => ["source_conflict", "source_uncertain"].includes(ref.repair_issue)))
          && onEdit && <button disabled={busy || active} onClick={() => onEdit(episode, shot, overflow ? "narration" : "shot")}>
          {overflow ? t("调整旁白") : t("修改这个镜头")} <span aria-hidden="true">↗</span></button>}
      </article>;
    })}</div>
    <div className="quality-workspace-footer"><p className="muted">
      {t(noAutomaticReferenceAction ? "原图和已完成片段保留。请按对应素材的说明处理后重新确认分镜。"
        : "先修复再制作。必要时会生成替代参考图，可能产生模型费用；原图和已完成片段保留。")}</p>
      {designNumbers.filter(number => items.some(({ episode, shot }) => episode.script.number === number
        && referenceRepairs[shot.id]?.some(canRetryReference)))
        .map(number => <button className="primary" key={number} disabled={busy || active}
          onClick={() => action("storyboard", String(number))}>{t("复查并确认第 {0} 集分镜", [number])}</button>)}
      {!!numbers.length && !noAutomaticReferenceAction && <button className="primary" disabled={busy || active || needsNarrationEdit}
      onClick={() => action("optimize", "", true, "", numbers, { AllowPaidRetry: true })}>
      {pendingAction?.action === "optimize" ? t("正在提交优化…") : optimizing ? t("正在自动优化并继续…")
        : active ? t("制作进行中…") : needsNarrationEdit ? t("请先修改超长旁白")
          : hasReferenceRepairs ? t("✦ 修复参考图并复查")
            : disputed ? t("✦ 核查并继续优化") : resuming ? t("✦ 继续自动优化") : t("✦ 优化并继续")}</button>}
    </div>
  </section>;
}
