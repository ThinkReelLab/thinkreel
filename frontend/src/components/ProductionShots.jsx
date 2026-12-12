/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import React, { useEffect, useRef, useState } from "react";
import { MediaPreview } from "./MediaPreview";
import { productionShots } from "../productionShots";

export default function ProductionShots({ project, episodeNumbers, api, onError, onRecover,
  onRemake, onDirection, busy = false, compact = false }) {
  const [selected, setSelected] = useState(null);
  const container = useRef(null);
  useEffect(() => {
    if (compact && selected) container.current?.parentElement?.scrollTo({ top: 0 });
  }, [compact, selected]);
  const items = productionShots(project, episodeNumbers);
  if (!items.length) return null;
  const ready = items.filter(item => item.playable);
  const current = items.find(item => item.key === selected && item.playable);
  return <section ref={container} className={`production-shots${compact ? " compact" : ""}`} aria-label={t("视频片段制作清单")}>
    <div className="shot-list-head">
      <b>{t("视频片段")}<span>{ready.length} / {items.length}{t("可预览")}</span></b>
      {ready.length > 0 && !current && <button onClick={() => setSelected(ready.at(-1).key)}>{t("查看已完成镜头")}</button>}
    </div>
    <p className="shot-list-note">{t("分镜内容见上方工作台。这里展示各镜头的视频制作状态，分镜确认后才能生成视频。")}</p>
    <div className="shot-list" role="group" aria-label={t("选择视频镜头")}>
      {items.map(item => <button key={item.key} className={`shot-tile ${item.state}${onRecover && !item.playable ? " actionable" : ""}`}
        disabled={!item.playable && !onRecover} aria-pressed={current?.key === item.key}
        aria-label={t("第 {0} 集 · 镜头 {1} · {2}", [item.episode, item.shot.order, item.label])}
        title={item.shot.beat} onClick={() => item.playable ? setSelected(item.key) : onRecover(item)}>
        <span className="shot-tile-number">E{item.episode} <b>{String(item.shot.order).padStart(2, "0")}</b></span>
        <span className="shot-tile-beat">{item.shot.beat || t("镜头 {0}", [item.shot.order])}</span>
        <span className="shot-storyboard-state">{t(item.storyboardLabel)}</span>
        <span className="shot-tile-status">{item.playable ? "▷ " : item.state === "failed" ? "! " : "· "}
          {t(item.label)}{onRecover && ["failed", "checking"].includes(item.state) ? t(" · 处理 ›")
            : onRecover && ["generating", "downloading"].includes(item.state) ? t(" · 查看进度 ›")
            : onRecover && item.state === "pending" ? t(" · 查看 ›") : ""}</span>
      </button>)}
    </div>
    {current && <div className="shot-player">
      <div className="shot-list-head">
        <b>{t("第")}{current.episode}{t("集 · 镜头")}{current.shot.order}
          <span>{t("单镜头原片 ·")}{current.shot.duration}{t("秒")}{current.shot.clip.mock ? t(" · 离线预演片段") : ""}</span></b>
        <button onClick={() => setSelected(null)} aria-label={t("关闭镜头预览")}>{t("收起预览 ×")}</button>
      </div>
      <MediaPreview key={`${current.key}:${current.shot.clip.file || current.shot.clip.filename}`}
        artifact={current.shot.clip} kind="video" api={api} onError={onError} />
      {(current.shot.clip.has_audio === false || (current.shot.clip.has_audio !== true
        && current.shot.request?.generate_audio === false))
        && <p className="shot-list-note">{t("此原片没有生成声音。可添加后期音轨，或开启环境声后确认费用并重做片段；原片保留。")}</p>}
      {current.shot.clip.audio_warning && <p className="shot-list-note">{t(current.shot.clip.audio_warning)}</p>}
      <p>{current.shot.beat}</p>
      {(onRemake || onDirection) && <div className="actions">
        {onDirection && <button onClick={() => onDirection(current)}>{t("按新方向调整")}</button>}
        {onRemake && <button disabled={busy} onClick={() => onRemake(current)}>
          {t("按当前模型重做片段")}</button>}
      </div>}
    </div>}
  </section>;
}
