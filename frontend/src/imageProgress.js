/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "./i18n.js";

import { isActiveJob, jobStage } from "./productionProgress.js";
import { userError } from "./publicErrors.js";

export function imageProgress(record = {}, jobs = [], stage = "references", next, assetId) {
  if (record.status === "ready") return null;
  const job = jobs.filter(value => isActiveJob(value) && jobStage(value, next) === stage
    && value.payload?.variant_index == null
    && (!assetId || !value.payload?.asset_ids?.length || value.payload.asset_ids.includes(assetId))).at(-1);
  const running = job?.status === "running";
  // 一张图片失败后，其余并发请求仍可能在收尾；不能把已失败的原请求显示成生成中。
  // Other concurrent requests may still finish after one image fails; never show the failed original
  // request as generating.
  if (record.status === "adapting" && job) {
    return {
      state: "adapting", active: true, label: t("正在自动调整图片表达"),
      message: t("系统会保留剧情用途和已完成素材，调整后自动继续生成。"),
      startedAt: job.created_at,
    };
  }
  if (record.status === "failed" || record.error) return null;
  let state;
  if (record.status === "submitting") {
    if (!running) return null;
    state = "generating";
  } else if (record.status === "generated") {
    state = running ? "saving" : "save_pending";
  } else if (job) state = "waiting";
  else return null;
  const start = [...(job?.events || [])].reverse().find(event => event.message === `开始 ${stage}`);
  return {
    state, active: !!job,
    label: ({ waiting: t("等待生成"), generating: t("正在生成"), saving: t("正在保存图片"),
      save_pending: t("图片已生成，等待保存") })[state],
    message: state === "generating" ? t("图片生成需要一些时间，完成后自动显示。")
      : state === "saving" ? t("正在准备预览，保存完成后自动显示。")
      : state === "save_pending" ? t("继续制作可完成保存。")
      : t("等待轮到这张图片，进度会自动更新。"),
    startedAt: job ? start?.at || job.created_at : null,
  };
}

export function referenceImageResult(record = {}, job, canRepair = false) {
  if (record.status !== "ready") return null;
  const review = record.visual_review?.status;
  const repair = record.visual_repair?.status;
  if (repair === "fixed") return {
    state: "ready", active: false, step: 3, label: t("参考图已自动修复并通过复检"),
    message: t("上方已显示通过复检的图片，可以确认使用；原图可在上一版中查看。"),
  };
  if (repair === "running" && job && isActiveJob(job)) return {
    state: "checking", active: true, label: t("正在自动修复并复检参考图"),
    message: t("系统正在修正已发现的差异，复检通过后才会替换原图。"), startedAt: job.created_at,
  };
  if (review === "review") return {
    state: "needs_changes", active: false, label: t("自动检查发现画面差异"),
    message: ({
      running: t("修复尚未完成，原图已保留。可以继续上次的自动修复。"),
      request_unknown: t("修图请求结果待核实，系统没有重复提交。可以导入替换图或保留原图。"),
      unavailable: t("这次未能完成自动修复，原图已保留。可以使用下方修改建议或导入替换图。"),
      unverified: t("新版未能通过复检，原图已保留。可以使用下方修改建议或导入替换图。"),
      unresolved: t("自动修复后仍有画面差异，原图已保留。可以使用下方修改建议或导入替换图。"),
    })[repair] || (canRepair ? t("原图已保留。可让系统按检查结果自动修复，也可手动修改。")
      : t("图片已保存。请查看具体差异，再决定是否采用当前图片或继续修改。")),
  };
  if (!review && job && isActiveJob(job)) return {
    state: "checking", active: true, label: t("正在检查新版参考图"),
    message: t("图片已保存，正在核对实际画面是否满足修改要求。"), startedAt: job.created_at,
  };
  if (review === "pending" || (!review && record.reference_contract?.frame?.revision_focus)) return {
    state: "unverified", active: false, label: t("新版参考图已保存，效果待核对"),
    message: t("系统尚未验证修改效果。请对照实际画面后再确认。"),
  };
  return { state: "ready", active: false, step: 3,
    label: t("新版参考图片已生成"), message: t("请预览新版图片，满意后确认参考素材。") };
}

export function referenceRevisionProgress(asset, jobs = [], next, pendingAction, castConfirmationKey) {
  if (pendingAction?.target === asset.id
    && ((pendingAction.action === "asset" && !pendingAction.approved) || pendingAction.action === "asset_import")) {
    return { state: "submitting", active: true, label: t("正在提交修改"),
      message: pendingAction.action === "asset_import" ? t("正在导入参考图片…")
        : t("正在保存修改并提交生成任务，请稍候。"), step: 0 };
  }
  const record = asset.reference || {};
  const targeted = jobs.filter(value => value.stage === "references"
    && value.payload?.asset_ids?.includes(asset.id)).at(-1);
  const batch = (record.visual_repair || record.visual_review_required) && jobs.findLast(value =>
    isActiveJob(value) && jobStage(value, next) === "references" && !value.payload?.asset_ids?.length);
  const job = batch || targeted;
  if (record.status === "ready") {
    if (asset.approved) return null;
    if (asset.cast?.length && !record.mock) {
      if (record.visual_review?.status === "review") return {
        state: "unverified", active: false, label: t("群像自动审阅有意见"),
        message: castConfirmationKey
          ? t("请查看审阅意见。若已对照并认可这张图，可以人工确认后继续制作。")
          : t("请查看参考素材区的处理方式和审阅意见。"),
      };
      if (record.visual_review?.status === "pending") return {
        state: "unverified", active: false, label: t("群像效果待复核"),
        message: castConfirmationKey
          ? t("系统未能确认所有细节。若已对照并认可这张图，可以人工确认后继续制作。")
          : t("请查看参考素材区的处理方式和审阅意见。"),
      };
    }
    const canRepair = canRepairReference(asset);
    if (job || record.visual_repair || (!asset.cast?.length && record.visual_review?.status === "review")
      || record.reference_contract?.frame?.revision_focus) return referenceImageResult(record, job, canRepair);
  }
  if (!job) return null;
  if (isActiveJob(job)) {
    const progress = imageProgress(record, [job], "references", next, asset.id);
    if (!progress) return null;
    return { ...progress, label: progress.state === "waiting" ? t("修改已提交，等待生成") : progress.label,
      step: ({ waiting: 0, generating: 1, adapting: 1, saving: 2, save_pending: 2 })[progress.state] ?? 0 };
  }
  if (job.status === "failed" || job.status === "cancelled") return {
    state: job.status, active: false, startedAt: null,
    label: job.status === "cancelled" ? t("参考图片生成已取消") : t("新版参考图片生成失败"),
    message: record.status === "submitting"
      ? t("图片原请求结果待核实。核实后可修改重试，或导入已有参考图片。")
      : record.status === "generated" ? t("图片已生成但保存未完成，请点击「继续制作」恢复保存。")
        : job.status === "failed" ? userError(job.error)
          : t("可修改描述重新生成，或导入参考图片。"),
  };
  return null;
}

export function canRepairReference(asset) {
  const record = asset.reference || {};
  const status = record.visual_repair?.status;
  return !asset.approved && !asset.cast?.length && !record.imported && record.status === "ready"
    && !!record.file && !!record.prompt && (!status || status === "running")
    && record.visual_review?.status === "review" && (record.visual_review.checks || []).some(check =>
      check.status === "issue" && check.evidence?.trim() && check.fix?.trim());
}
