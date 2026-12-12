/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import React, { useRef, useState } from "react";
import { t } from "../i18n.js";
import { isActiveJob } from "../productionProgress";

export default function ProductionStop({ job, projectId, jobs = [], onCancel, onError }) {
  const [pending, setPending] = useState(false);
  const submitting = useRef(false);
  const active = (projectId ? jobs : [job]).filter(isActiveJob);
  if (!onCancel || !active.length) return null;
  const stopping = pending || active.every(item => item.cancel_requested);
  return <button className="danger production-stop" disabled={stopping}
    title={t(projectId ? "停止当前项目的排队和运行任务，保留已生成内容；已提交的供应商请求可能仍计费"
      : "停止当前任务，保留已生成内容；已提交的供应商请求可能仍计费")}
    onClick={async () => {
      if (submitting.current) return;
      submitting.current = true;
      setPending(true);
      try { await onCancel(projectId || job.id); }
      catch (error) { onError?.(error.message); }
      finally { submitting.current = false; setPending(false); }
    }}>{stopping ? t("正在停止制作") : t(projectId ? "停止项目" : "停止制作")}</button>;
}
