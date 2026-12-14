/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import React, { useEffect, useRef, useState } from "react";
import { isActiveJob } from "../productionProgress";
import { stageActivity } from "../stageActivity";
import StageNotice from "./StageNotice";
import StoryboardPreview from "./StoryboardPreview";

export default function StoryboardBoard({ api, snapshot, boardRef, target, confirm, busy, onVoice, onTryShot,
  onRemake, pendingRemake, onOriginal }) {
  const { project, jobs = [], next } = snapshot;
  const [episodeNumber, setEpisodeNumber] = useState(null);
  const [selection, setSelection] = useState({});
  const detail = useRef();
  useEffect(() => {
    if (!target || target.projectId !== project.id) return;
    setEpisodeNumber(target.episode);
    setSelection(values => ({ ...values, [target.episode]: target.order }));
    const frame = requestAnimationFrame(() => detail.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
    return () => cancelAnimationFrame(frame);
  }, [target, project.id]);
  const episodes = project.episodes || [];
  if (!episodes.length) return null;
  const episode = episodes.find(item => item.script.number === episodeNumber) || episodes[0];
  const number = episode.script.number;
  const speechCheck = snapshot.storyboard_checks?.[String(number)];
  const blocked = speechCheck?.status === "blocked";
  const waitingReferences = speechCheck?.status === "references_pending";
  // #region debug-point B:storyboard-render
  if (typeof window !== "undefined" && new URLSearchParams(window.location.search).has("debugStoryboard")) fetch("http://127.0.0.1:7777/event", { method: "POST", body: JSON.stringify({ sessionId: "storyboard-confirmation-block", runId: new URLSearchParams(window.location.search).get("debugRun") || "pre-fix", hypothesisId: "B", location: "StoryboardBoard:render", msg: "[DEBUG] storyboard state", data: { status: speechCheck?.status || "missing", blocked } }) }).catch(() => {});
  // #endregion
  const shots = episode.shots || [];
  const draft = episode.storyboard_draft || {};
  const drafts = (draft.shots || []).filter(shot => !shots.some(saved => saved.order === shot.order));
  const items = [...shots.map(shot => ({ shot, draft: false })), ...drafts.map(shot => ({ shot, draft: true }))]
    .sort((a, b) => a.shot.order - b.shot.order);
  const planned = Math.floor(project.brief.episode_seconds / project.brief.shot_seconds);
  const activity = stageActivity(project, jobs, next, { stages: ["storyboard"], episodeNumber: number });
  const checking = stageActivity(project, jobs, next,
    { stages: ["video", "edit", "optimize"], episodeNumber: number })?.waiting === false;
  const reviewing = activity?.reviewing;
  const selectedOrder = selection[number] || items[0]?.shot.order || 1;
  const selected = items.find(item => item.shot.order === selectedOrder);
  const shot = selected?.shot;
  const revisions = shot ? (episode.storyboard_revisions || []).flatMap(revision =>
    (revision.previous || []).filter(previous => previous.id === shot.id)
      .map(previous => ({ ...revision, previous }))).slice(-5).reverse() : [];
  // #region debug-point C:sound-editor
  if (typeof window !== "undefined" && new URLSearchParams(window.location.search).has("debugSpeech")) fetch("http://127.0.0.1:7778/event", { method: "POST", body: JSON.stringify({ sessionId: "speech-identity", runId: "post-fix", hypothesisId: "C", msg: "[DEBUG] storyboard sound editor", data: { shot: shot?.id, soundEditor: !!onVoice } }) }).catch(() => {});
  // #endregion
  const label = selected?.draft ? reviewing ? t("审稿中草稿") : t("待复核草稿")
    : shot ? episode.storyboard_approved ? t("已确认") : t("待确认")
      : activity ? activity.waiting ? t("等待生成") : t("生成中") : t("待生成");
  const choose = order => {
    setSelection(values => ({ ...values, [number]: order }));
    requestAnimationFrame(() => detail.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };
  return <section className="storyboard-board" ref={boardRef} aria-label={t("分镜详情")}>
    <div className="storyboard-heading"><div><span className="storyboard-eyebrow">STORYBOARD</span>
      <h3>{t("分镜工作台")}</h3></div><span className="storyboard-count">
        {shots.length} / {t(planned)}{t("个已保存")}{drafts.length > 0 && t(" · {0} 个草稿", [drafts.length])}
      </span></div>
    <div className="storyboard-episodes" role="group" aria-label={t("选择分镜集数")}>
      {episodes.map(item => {
        const state = stageActivity(project, jobs, next, { stages: ["storyboard"], episodeNumber: item.script.number });
        return <button key={item.script.number} aria-pressed={number === item.script.number}
          onClick={() => setEpisodeNumber(item.script.number)}>{t("第")}{item.script.number}{t("集 ·")}{item.script.title}
          {state && <small> · {state.waiting ? t("排队中") : state.reviewing ? t("审稿中") : t("生成中")}</small>}
        </button>;
      })}
    </div>
    <StageNotice activity={activity} />
    {api && shots.length > 0 && <StoryboardPreview key={`${project.id}:${number}:${shots.length}`} api={api}
      project={project} episode={episode} />}
    {!activity && <p className="storyboard-description">{drafts.length
      ? t("首稿已返回，{0}。内容可能调整，完成后再确认。", [reviewing ? `正在审稿${draft.round ? ` · 第 ${draft.round} 轮优化` : ""}` : "草稿尚未完成复核"])
      : shots.length ? t("选择镜头查看画面、运镜、对白和声音设计。") : t("参考素材确认后开始生成分镜，生成内容会展示在这里。")}</p>}
    <div className="storyboard-strip" role="group" aria-label={t("选择分镜镜头")}>
      {Array.from({ length: Math.max(planned, selectedOrder) }, (_, index) => {
        const order = index + 1, item = items.find(value => value.shot.order === order);
        return <button key={order} className={`storyboard-tile ${item?.draft ? "draft" : item ? "saved" : "waiting"}`}
          aria-pressed={selectedOrder === order} onClick={() => choose(order)}>
          <span>{t("镜头")}<b>{String(order).padStart(2, "0")}</b></span>
          <strong>{item?.shot.beat || (activity ? activity.waiting ? t("等待本集开始") : t("正在设计分镜") : t("等待分镜内容"))}</strong>
          <small>{item?.draft ? reviewing ? t("草稿 · 审阅中") : t("草稿 · 待复核")
            : item ? t("已保存") : activity ? activity.waiting ? t("排队中") : t("本集生成中") : t("待生成")}</small>
        </button>;
      })}
    </div>
    <div className="storyboard-detail" ref={detail}>
      <div className="storyboard-detail-heading"><b>{t("镜头")}{String(selectedOrder).padStart(2, "0")}{shot && t(" · {0} 秒", [shot.duration])}</b>
        <div className="storyboard-navigation"><span className={`badge ${selected?.draft ? "draft" : ""}`}>{label}</span>
          <button aria-label={t("上一个分镜")} disabled={selectedOrder <= 1} onClick={() => choose(selectedOrder - 1)}>‹</button>
          <button aria-label={t("下一个分镜")} disabled={selectedOrder >= planned} onClick={() => choose(selectedOrder + 1)}>›</button>
        </div></div>
      {shot ? <>
        {!selected.draft && !episode.storyboard_approved && <div className="storyboard-confirmation">
          <p>{waitingReferences ? t("已有分镜和配音已保留。请先处理并确认参考素材：{0}。", [speechCheck.references.join("、")])
            : blocked ? t("镜头 {0} 的参考覆盖、对白或画面需要调整。", [[...new Set(speechCheck.issues.map(issue => issue.order))].join("、")])
            : t("分镜内容已生成。请审阅本集全部镜头，确认后进入视频制作。")}</p>
          {!!speechCheck?.adaptations?.length && <p>{t("本集多人镜头将自动使用同供应商的兼容模型，单价不增加，保留全部人物参考。")}</p>}
          {blocked && <p>{t("确认后将先按模型能力调整拍法，并检查对白、画面与时间窗，通过后自动完成确认。参考素材会保留。")}</p>}
          {!waitingReferences && <p className="muted">{t("确认时会自动复查分镜。若参考图有明确问题，系统会生成并复查替代图，可能产生模型费用；原图保留。")}</p>}
          {shots.length === planned && confirm && !waitingReferences && <button className="continue" disabled={busy || jobs.some(isActiveJob)}
            onClick={() => confirm(number)}>{blocked ? t("确认并自动修复第 {0} 集分镜", [number]) : t("确认第 {0} 集分镜", [number])}</button>}
        </div>}
        <h4>{shot.beat}</h4>
        {!selected.draft && <div className="storyboard-shot-actions">
          {episode.storyboard_approved && !shot.clip?.file && !shot.remote?.status && onTryShot &&
            <button disabled={busy} onClick={() => onTryShot(number, shot.id)}>{t("试做此镜头")}</button>}
          {shot.clip?.file && onRemake && (!pendingRemake || (project.video_remake?.comparison_clip
            && project.video_remake.shot_ids?.includes(shot.id) && project.video_remake.episode_numbers?.includes(number))) &&
            <button className={pendingRemake ? "primary" : undefined} disabled={busy}
              onClick={() => onRemake(episode, shot)}>{t(pendingRemake ? "按新要求重做" : "修改这一镜")}</button>}
          {project.brief.voiceover && shot.narration?.trim() && onVoice &&
            <button disabled={busy || jobs.some(isActiveJob)} onClick={() => onVoice(episode, shot)}>{t("调整本镜声音")}</button>}
        </div>}
        {!selected.draft && pendingRemake && (shot.clip?.file || project.video_remake?.shot_ids?.includes(shot.id)) &&
          <div className="storyboard-remake-note">
            <p className="muted">{t(project.video_remake?.comparison_clip && project.video_remake.shot_ids?.includes(shot.id)
              && shot.clip?.file ? "重做会生成新的候选，保留当前候选和原作品。"
              : "当前版本有待采用的候选。可以先采用候选，或回原作品重新修改拍法。")}</p>
            {onOriginal && <button disabled={busy || jobs.some(isActiveJob)}
              onClick={onOriginal}>{t("查看重做前的作品")}</button>}
          </div>}
        <dl className="storyboard-fields">
          {[[t("画面与动作"), shot.visual], [t("景别与运镜"), shot.camera], [t("对白 / 旁白"), shot.narration || t("无对白 / 旁白")],
            ...(shot.subtitle_cues?.length ? [[t("画面字幕（不发声）"),
              shot.subtitle_cues.map(cue => `${cue.start}–${cue.end}${t("秒")}：${cue.text}`).join("\n")]] : []),
            [t("声音设计"), shot.sound || t("未指定")],
            [t("参考素材"), (shot.asset_ids || []).map(id => project.assets.find(asset => asset.id === id)?.name || id).join(" · ") || t("未指定")]]
            .map(([name, value]) => <div key={name}><dt>{t(name)}</dt><dd>{value}</dd></div>)}
        </dl>
        {shot.preflight?.status && <div className={`preflight-report ${shot.preflight.status}`} role="status">
          <b>{t("生成前检查 ·")}{shot.preflight.status === "checking" && !checking ? t("尚未完成")
            : ({ passed: t("通过"), blocked: t("需调整"), checking: t("检查中") })[shot.preflight.status]}</b>
          {shot.preflight.audio_seconds !== undefined && <p>{t("配音实测")}{shot.preflight.audio_seconds.toFixed(2)} / {shot.duration}{t("秒")}{shot.voice?.speed_adjustment && t(" · 已本地调速 {0}%", [((shot.voice.speed_adjustment - 1) * 100).toFixed(1)])}
          </p>}
          {shot.preflight.cue && <p>{t("字幕与配音同源 ·")}{shot.preflight.cue.start.toFixed(2)}–{shot.preflight.cue.end.toFixed(2)}{t("秒")}</p>}
          {shot.preflight.reference_asset_ids?.length > 0 && <p>{t("实际视频参考：")}{[...new Set(shot.preflight.reference_asset_ids)].map(id =>
              project.assets.find(asset => asset.id === id)?.name || id).join(" · ")}</p>}
          {(shot.preflight.issues || []).map((issue, i) => <p className="error" key={i}>{t(issue)}</p>)}
          {(shot.preflight.warnings || []).map((warning, i) => <p className="muted" key={i}>{t(warning)}</p>)}
        </div>}
        {shot.video_prompt && <details className="storyboard-prompt"><summary>{t("查看视频生成提示词")}</summary><p>{shot.video_prompt}</p></details>}
        {revisions.length > 0 && <details className="storyboard-prompt">
          <summary>{t("本镜修改记录")}</summary>
          {revisions.map(({ job_id, kind, feedback, previous }) => <details key={job_id}>
            <summary>{feedback}</summary>
            {kind === "prompt" ? <p>{previous.video_prompt || t("修改前尚未生成提示词")}</p>
              : <dl className="storyboard-fields">
                {[[t("画面与动作"), previous.visual], [t("景别与运镜"), previous.camera],
                  [t("对白 / 旁白"), previous.narration], [t("声音设计"), previous.sound]]
                  .filter(([, value]) => value).map(([label, value]) =>
                    <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
              </dl>}
          </details>)}
        </details>}
      </> : <div className="storyboard-empty">
        {activity ? <i className="reference-spinner" aria-hidden="true" /> : <span aria-hidden="true">▤</span>}
        <p>{activity ? activity.waiting ? t("本集分镜正在排队") : t("正在生成本集分镜") : t("这个镜头的内容尚未返回")}</p>
        <small>{activity ? activity.message : t("制作开始后，分镜内容会随进度更新。")}</small></div>}
    </div>
  </section>;
}
