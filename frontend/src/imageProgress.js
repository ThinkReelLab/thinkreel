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

export function referenceRevisionProgress(asset, jobs = [], next, pendingAction) {
  if (pendingAction?.target === asset.id
    && ((pendingAction.action === "asset" && !pendingAction.approved) || pendingAction.action === "asset_import")) {
    return { state: "submitting", active: true, label: t("正在提交修改"),
      message: pendingAction.action === "asset_import" ? t("正在导入参考图片…")
        : t("正在保存修改并提交生成任务，请稍候。"), step: 0 };
  }
  const job = jobs.filter(value => value.stage === "references"
    && value.payload?.asset_ids?.includes(asset.id)).at(-1);
  if (!job) return null;
  const record = asset.reference || {};
  if (isActiveJob(job)) {
    if (record.status === "ready") return { state: "ready", active: false, step: 3,
      label: t("新版参考图片已生成"), message: t("请预览新版图片，满意后确认参考素材。") };
    const progress = imageProgress(record, [job], "references", next, asset.id);
    if (!progress) return null;
    return { ...progress, label: progress.state === "waiting" ? t("修改已提交，等待生成") : progress.label,
      step: ({ waiting: 0, generating: 1, adapting: 1, saving: 2, save_pending: 2 })[progress.state] ?? 0 };
  }
  if (record.status === "ready") return asset.approved ? null : {
    state: "ready", active: false, step: 3, label: t("新版参考图片已生成"),
    message: t("请预览新版图片，满意后确认参考素材。"),
  };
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
