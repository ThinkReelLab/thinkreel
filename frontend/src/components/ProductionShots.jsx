/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import React, { useEffect, useRef, useState } from "react";
import { MediaPreview } from "./MediaPreview";
import { productionShots } from "../productionShots";

export default function ProductionShots({ project, episodeNumbers, api, onError, onRecover,
  onRemake, onDirection, onAdopt, onOriginal, busy = false, directionBusy = busy, compact = false }) {
  const remake = project.video_remake;
  const revising = !!(remake?.comparison_clip || remake?.comparison_clips);
  const pending = revising && !remake.adopted_at;
  const batch = !!remake?.comparison_clips;
  const [selected, setSelected] = useState(() => !compact && revising
    ? productionShots(project, episodeNumbers).find(item => remake.shot_ids?.includes(item.shot.id))?.key || null : null);
  const container = useRef(null);
  useEffect(() => {
    if (compact && selected) container.current?.parentElement?.scrollTo({ top: 0 });
  }, [compact, selected]);
  const items = productionShots(project, episodeNumbers);
  if (!items.length) return null;
  const ready = items.filter(item => item.playable);
  const current = items.find(item => item.key === selected && item.playable);
  const comparison = current && remake?.shot_ids?.includes(current.shot.id) &&
    (batch ? remake.comparison_clips[current.shot.id] : remake.comparison_clip);
  const batchSaved = batch && remake.shot_ids.every(id => ready.some(item => item.shot.id === id &&
    item.episode === remake.episode_numbers[0] && item.shot.clip?.file));
  const motionReady = item => !remake?.continuous_shots?.includes(item.shot.id) ||
    ["sampled", "pending", "offline"].includes(item.shot.clip?.motion_review?.status);
  const batchReady = batchSaved && ready.every(item => item.episode !== remake.episode_numbers[0] || motionReady(item));
  const batchChoices = ready.filter(item => item.shot.clip?.file);
  const eligible = item => batchChoices.filter(value => value.episode === item.episode).length >= 2;
  const batchStart = current && eligible(current) ? current : batchChoices.find(eligible);
  return <section ref={container} className={`production-shots${compact ? " compact" : ""}`} aria-label={t("视频片段制作清单")}>
    <div className="shot-list-head">
      <b>{t("视频片段")}<span>{ready.length} / {items.length}{t("可预览")}</span></b>
      <div className="shot-list-actions">
        {!pending && onDirection && batchStart && <button
          onClick={() => onDirection({ ...batchStart, batchDraft: true })}>{t("批量修改拍法")}</button>}
        {ready.length > 0 && !current && <button onClick={() => setSelected(ready.at(-1).key)}>{t("查看已完成镜头")}</button>}
      </div>
    </div>
    <p className="shot-list-note">{t("分镜内容见上方工作台。这里展示各镜头的视频制作状态，分镜确认后才能生成视频。")}</p>
    {!compact && pending && batch && <div className="shot-batch-status">
      <span>{t("批量候选：{0} / {1} 个已保存。可逐镜对比，全部完成后一起采用。",
        [remake.shot_ids.filter(id => ready.some(item => item.episode === remake.episode_numbers[0]
          && item.shot.id === id && item.shot.clip?.file)).length, remake.shot_ids.length])}</span>
      {!comparison && onOriginal && <button disabled={busy} onClick={onOriginal}>{t("返回原作品")}</button>}
    </div>}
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
      {comparison ? <div className="shot-comparison">
        <div><b>{t(remake.compares_previous_candidate ? "上一版候选" : "修改前原片")}</b>
          <MediaPreview artifact={comparison} kind="video" api={api} onError={onError} /></div>
        <div><b>{t(remake.adopted_at ? "已采用版本" : "镜头候选")}</b>
          <MediaPreview artifact={current.shot.clip} kind="video" api={api} onError={onError} /></div>
      </div> : <MediaPreview key={`${current.key}:${current.shot.clip.file || current.shot.clip.filename}`}
        artifact={current.shot.clip} kind="video" api={api} onError={onError} />}
      {comparison && <>
        <details className="shot-comparison-direction"><summary>{t(remake.auto_plan ? "查看系统采用的拍法" : "查看本次画面修改要求")}</summary>
          {remake.auto_plan && <>
            {remake.auto_plan.reason && <p>{remake.auto_plan.reason}</p>}
            <p>{current.shot.camera}</p>
          </>}
          {remake.selection?.visual_direction && <p>{remake.selection.visual_direction}</p>}
          {remake.selection?.shot_notes?.[current.shot.id] && <p>
            <b>{t("本镜补充：")}</b>{remake.selection.shot_notes[current.shot.id]}
          </p>}
        </details>
        <div className="actions">
          {pending && onAdopt && <button className="primary" disabled={busy || (batch ? !batchReady : !motionReady(current))}
            onClick={() => onAdopt(batch ? remake.job_id : current.shot.id)}>{t(batch ? "采用这批候选" : "采用这一版")}</button>}
          {pending && !batch && current.shot.clip?.file && onDirection && <button disabled={directionBusy}
            onClick={() => onDirection(current)}>{t("按新要求重做")}</button>}
          {onOriginal && <button disabled={busy} onClick={onOriginal}>
            {t(remake.compares_previous_candidate ? "返回上一版候选" : "返回原作品")}</button>}
        </div>
        {pending && batch && !batchSaved && <p className="shot-list-note">{t("这批候选全部保存后才能一起采用。失败的片段可单独恢复。")}</p>}
        {pending && batchSaved && !batchReady && <p className="shot-list-note">{t("部分候选仍在复核或发现动作问题，请逐镜查看。")}</p>}
      </>}
      {current.shot.clip.motion_review?.reason && <div className="shot-list-note">
        <p>{t(current.shot.clip.motion_review.reason)}</p>
        {current.shot.clip.motion_review.checks?.filter(check => check.status === "issue").map(check =>
          <p key={check.sample_id}>{check.evidence}{check.fix && ` · ${check.fix}`}</p>)}
      </div>}
      {(current.shot.clip.has_audio === false || (current.shot.clip.has_audio !== true
        && current.shot.request?.generate_audio === false))
        && <p className="shot-list-note">{t("此原片没有生成声音。可添加后期音轨，或开启环境声后确认费用并重做片段；原片保留。")}</p>}
      {current.shot.clip.audio_warning && <p className="shot-list-note">{t(current.shot.clip.audio_warning)}</p>}
      <p>{current.shot.beat}</p>
      {!pending && (onRemake || onDirection) && <div className="actions">
        {onDirection && <button className="primary"
          onClick={() => onDirection(current)}>{t("修改这一镜")}</button>}
        {compact && onDirection && eligible(current) && <button
          onClick={() => onDirection({ ...current, batchDraft: true })}>{t("批量修改拍法")}</button>}
        {onRemake && <button disabled={busy} onClick={() => onRemake(current)}>
          {t("按当前模型重做片段")}</button>}
      </div>}
    </div>}
  </section>;
}
