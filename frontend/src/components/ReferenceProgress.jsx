/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import React, { useEffect, useState } from "react";
import { imageProgress } from "../imageProgress";
import { formatDuration } from "../productionProgress";

export default function ReferenceProgress({ record, jobs, stage = "references", next, compact = false, label,
  assetId, progress: suppliedProgress }) {
  const progress = suppliedProgress || imageProgress(record, jobs, stage, next, assetId);
  const [now, setNow] = useState(Date.now);
  const active = !!progress?.active;
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active, progress?.startedAt]);
  if (!progress) return null;
  const elapsed = now - Date.parse(progress.startedAt);
  const failed = ["failed", "cancelled", "needs_changes"].includes(progress.state);
  return <div className={`reference-progress${compact ? " compact" : ""} ${progress.state}`}
    role={failed ? "alert" : "status"} aria-live={failed ? "assertive" : "polite"}>
    <div className="reference-progress-heading">
      {active && <i className="reference-spinner" aria-hidden="true" />}
      {!active && <span aria-hidden="true">{failed || progress.state === "unverified" ? "!" : "✓"}</span>}
      <b>{label && `${label} · `}{t(progress.label)}</b>
    </div>
    <p>{t(progress.message)}</p>
    {progress.step !== undefined && <ol className="reference-progress-steps" aria-label={t("参考图片生成步骤")}>
      {["已提交", "生成中", "保存中", "待确认"].map((step, index) =>
        <li key={step} className={index < progress.step ? "done" : index === progress.step ? "current" : ""}
          aria-current={index === progress.step ? "step" : undefined}>
          <span aria-hidden="true">{index < progress.step ? "✓" : index + 1}</span>{t(step)}
        </li>)}
    </ol>}
    {active && Number.isFinite(elapsed) && <small aria-live="off">{t("本轮已等待")}{formatDuration(elapsed)}
    </small>}
    {active && elapsed >= 60000 && <p>{t("模型仍在处理，完成后会自动更新。你可以先查看其他素材。")}</p>}
  </div>;
}
