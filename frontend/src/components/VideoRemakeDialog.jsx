/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */
import React, { useEffect, useRef, useState } from "react";
import { t } from "../i18n.js";
import { modelLabel } from "../api/modelSelection.js";

export default function VideoRemakeDialog({ item, project, models, session, action, close, onSubmitted = close, busy, active = false }) {
  const dialog = useRef(null);
  const submitting = useRef(false);
  const [confirmed, setConfirmed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const revising = !!item.direction && !!item.shot;
  const batch = !!item.batch;
  const autoDirection = revising && !batch;
  const [feedback, setFeedback] = useState("");
  const [selectedIds, setSelectedIds] = useState(() => batch && item.shot.clip?.file ? [item.shot.id] : []);
  const [shotNotes, setShotNotes] = useState({});
  const previous = project.video_remake;
  const refining = revising && !batch && previous?.comparison_clip && !previous.adopted_at
    && previous.shot_ids?.includes(item.shot.id);
  const [review, setReview] = useState(false);
  const [ambientAudio, setAmbientAudio] = useState(() =>
    session?.delivery?.ambient_audio ?? project.brief.delivery?.ambient_audio ?? true);
  const modelId = session?.model_overrides?.video || project.brief.model_overrides.video;
  const model = models.find(value => value.id === modelId);
  const resolution = session?.resolution || project.brief.resolution;
  const episode = project.episodes.find(value => value.script.number === item.episode.script.number);
  const savedShots = batch ? (episode?.shots || []).filter(shot => shot.clip?.file) : [];
  const targets = batch ? savedShots.filter(shot => selectedIds.includes(shot.id))
    : item.shot ? [item.shot] : item.episode.shots;
  const count = targets.length;
  const seconds = targets.reduce((sum, shot) => sum + shot.duration, 0);
  const locked = saving || busy;
  const direction = feedback.trim();
  const previewing = batch && !review;
  const issue = locked ? saving ? "" : "请等待当前操作完成"
    : batch && review && count !== selectedIds.length ? "部分所选原片已不可用，请返回修改并重新选择镜头。"
    : batch && count < 2 ? "请选择至少两个已保存的镜头。"
    : batch && !direction ? "请填写这些镜头的共用拍法。"
    : previewing ? ""
    : !model ? "请先在制作设置选择可用的视频模型。"
    : autoDirection && !active && !item.shot.clip?.file ? "本镜还没有保存的视频片段。请先生成或恢复原片。"
    : !batch && !autoDirection && active ? "当前制作任务结束后，可以提交重做。"
    : !autoDirection && !confirmed ? "请先确认可能产生的制作费用。"
    : "";
  const canSubmit = !locked && !issue;
  const status = issue || (!locked && active && (autoDirection || batch && review)
    ? batch ? "可以现在提交。当前制作任务结束后，系统会自动生成这批镜头的候选。"
      : "可以现在提交。系统会等当前制作任务结束后自动重做本镜。"
    : "");
  const following = item.shot && item.episode.shots.find(shot => shot.order === item.shot.order + 1);
  const names = (item.shot?.asset_ids || []).map(id => project.assets.find(asset => asset.id === id)?.name).filter(Boolean);
  useEffect(() => {
    const element = dialog.current;
    element.showModal();
    return () => element.close();
  }, []);
  async function submit(event) {
    event.preventDefault();
    if (submitting.current || !canSubmit) return;
    if (previewing) {
      setSelectedIds(targets.map(shot => shot.id));
      setReview(true);
      return;
    }
    submitting.current = true;
    setSaving(true);
    setError("");
    try {
      const result = await action("video_remake", batch ? "" : item.shot?.id || "", true, revising ? direction : "",
        [item.episode.script.number], { AllowPaidRetry: true,
          VideoModelId: modelId, VideoResolution: resolution,
          ...(autoDirection ? { VideoAutoDirection: true } : { VideoAmbientAudio: !!model.native_audio && ambientAudio }),
          ...(batch ? { VideoShotIds: targets.map(shot => shot.id),
            VideoShotNotes: Object.fromEntries(targets.filter(shot => shotNotes[shot.id]?.trim())
              .map(shot => [shot.id, shotNotes[shot.id].trim()])) } : {}) });
      if (result?.ok) onSubmitted();
      else setError(result?.error || t("重做任务未提交，请稍后重试。"));
    } catch (failure) { setError(failure.message); }
    finally { submitting.current = false; setSaving(false); }
  }
  return <dialog className={`revision-dialog${revising ? " shot-direction-dialog" : ""}${autoDirection ? " auto-direction-dialog" : ""}`}
    ref={dialog} aria-labelledby="remake-title"
    onCancel={event => { if (saving) event.preventDefault(); else close(); }}>
    <form onSubmit={submit}>
      <div className="revision-header">
        <div><span className="revision-eyebrow">{t(revising ? "镜头候选" : "视频新版本")}</span>
          <h2 id="remake-title">{t(batch ? "批量修改拍法" : refining ? "按新要求重做" : autoDirection ? "自动重做这一镜" : item.shot ? "按当前模型重做片段" : "按当前模型重做本集")}</h2>
          <p>{t("第 {0} 集", [item.episode.script.number])}
            {item.shot && !batch && ` · ${t("镜头")} ${item.shot.order}`}</p></div>
        <button type="button" className="revision-close" aria-label={t("关闭")} disabled={saving} onClick={close}>×</button>
      </div>
      <div className="revision-body">
        <aside className="revision-context">
          <span className="revision-section-label">{t("本次制作")}</span>
          <h3>{autoDirection ? t("系统设计拍摄方案") : model ? modelLabel(model) : modelId || t("请先选择视频模型")}</h3>
          <p>{!autoDirection && <>{modelId} · </>}{resolution} · {project.brief.ratio}</p>
          <p>{t("{0} 个片段 · {1} 秒", [count, seconds])}</p>
          {batch && <p>{t("只重做勾选的片段。保留各镜头的时长、配音和原片，未选中的片段保持原样。")}</p>}
          {revising && !batch && <>
            <p>{t("只生成本镜的新候选。原片、镜头时长和其他镜头保留，采用后才更新作品。")}</p>
            {!!names.length && <p>{t("沿用当前参考素材：{0}", [names.join(t("、"))])}</p>}
            {following?.continuity === "continue" &&
              <p className="shot-direction-boundary">{t("系统会保留与镜头 {0} 的交接动作。", [following.order])}</p>}
          </>}
        </aside>
        <div className="revision-editor">
          {revising && !review ? <>
            {batch && <fieldset className="batch-shot-picker" disabled={locked}>
              <legend className="revision-section-label">{t("选择本集至少两个已保存的片段")}</legend>
              {savedShots.map(shot => <div className="batch-shot-row" key={shot.id}>
                <label className="batch-shot-choice">
                  <input type="checkbox" checked={selectedIds.includes(shot.id)}
                    disabled={count >= 100 && !selectedIds.includes(shot.id)}
                    onChange={event => setSelectedIds(event.target.checked
                      ? [...selectedIds, shot.id] : selectedIds.filter(id => id !== shot.id))} />
                  <span><b>{t("镜头 {0}", [shot.order])}</b>{shot.beat && ` · ${shot.beat}`}</span>
                  <small>{t("{0} 秒", [shot.duration])}</small>
                </label>
                {selectedIds.includes(shot.id) && <input className="batch-shot-note" value={shotNotes[shot.id] || ""}
                  aria-label={`${t("镜头 {0}", [shot.order])} · ${t("单镜补充（可选）")}`}
                  placeholder={t("单镜补充（可选）")} maxLength={1000}
                  onChange={event => setShotNotes({ ...shotNotes, [shot.id]: event.target.value })} />}
              </div>)}
            </fieldset>}
            {autoDirection && <p className="auto-direction-intro">{t("系统会根据分镜、参考素材和你的要求选择怎么拍、怎么运镜，并直接生成候选。留空也能开始，系统会按当前分镜改善画面。")}</p>}
            <label className="revision-section-label" htmlFor="shot-direction">{t(batch ? "这些镜头的共用拍法" : "你想让观众看到什么？（可选）")}</label>
            <textarea id="shot-direction" value={feedback} maxLength={2100} disabled={locked}
              onChange={event => setFeedback(event.target.value)}
              placeholder={t(batch ? "例如：让中段看得见连续演变，结尾留时间看清终态，再用一个动作表现智慧。"
                : "例如：开头让人看清角色在做什么，结尾多留一点时间看清变化。")} />
            {autoDirection && <p className="revision-next" id="auto-remake-cost">
              {t("点击后开始制作，可能产生文本及视频或图片模型费用。")}
            </p>}
          </> : revising ? <div className="shot-direction-review">
            <b>{t("核对画面修改要求")}</b>
            <p>{direction}</p>
            {batch && <ul>{targets.map(shot => <li key={shot.id}>
              {t("镜头 {0}", [shot.order])}{shotNotes[shot.id]?.trim() && ` · ${shotNotes[shot.id].trim()}`}
            </li>)}</ul>}
            <button type="button" disabled={locked} onClick={() => {
              setSelectedIds(targets.map(shot => shot.id));
              setReview(false);
              setConfirmed(false);
            }}>
              {t("返回修改")}
            </button>
          </div> : <p>{t("复用已确认的剧本、分镜、参考素材和有效配音，按当前选择重新生成视频，完成后自动合成声音与字幕。")}</p>}
          {(!revising || review) && <>
          <label className="revision-section-label" htmlFor="remake-ambient-audio">{t("环境声音")}</label>
          <select id="remake-ambient-audio" className="remake-audio" disabled={locked || !model?.native_audio}
            value={model?.native_audio ? (ambientAudio ? "generate" : "none") : "unavailable"}
            onChange={event => { setAmbientAudio(event.target.value === "generate"); setConfirmed(false); }}>
            {model?.native_audio ? <>
              <option value="generate">{t("环境声 · 自动生成")}</option>
              <option value="none">{t("环境声 · 不生成")}</option>
            </> : <option value="unavailable">{t("环境声 · 需后期添加")}</option>}
          </select>
          <p>{t(model?.native_audio
            ? "开启后按分镜生成环境声与动作音效，保留原有配音方案；背景音乐仍需添加后期音轨。"
            : "所选模型不能生成环境声音，可更换视频模型或添加后期音轨。")}</p>
          <p className="revision-next">{t(batch ? "候选生成后可逐镜对比，全部满意后一起采用并更新新版本的成片。"
            : revising ? "先生成候选，可对照原片；采用后才更新新版本的成片。"
            : "原作品和费用记录保留在原项目。新版本只记录本次新增费用，可从「会话项目」切回原作品。")}</p>
          <label className="recovery-confirm"><input type="checkbox" checked={confirmed} disabled={locked}
            onChange={event => setConfirmed(event.target.checked)} />
            {t("同意重新制作所选视频，视频生成及必要的文本检查、配音或字幕处理可能产生费用")}</label>
          </>}
          {status && <p role="status" id="remake-status">{t(status)}</p>}
          {error && <p className="revision-error" role="alert">{t(error)}</p>}
        </div>
      </div>
      <div className="revision-footer"><span>{t(batch ? "已选择 {0} 个镜头" : revising ? "仅处理当前镜头" : "完成后更新新版本，原作品保留", [count])}</span><div>
        <button type="button" disabled={saving} onClick={close}>{t("取消")}</button>
        <button className="revision-save" type="submit"
          aria-describedby={[autoDirection && "auto-remake-cost",
            status && "remake-status"].filter(Boolean).join(" ") || undefined}
          disabled={!canSubmit}>
          {saving ? t("正在提交…") : t(autoDirection ? active ? "排队自动重做" : "自动重做并生成候选" : revising
            ? review ? active ? "排队生成镜头候选" : "生成镜头候选" : "预览修改方案" : "创建新版本并重做")}</button>
      </div></div>
    </form>
  </dialog>;
}
