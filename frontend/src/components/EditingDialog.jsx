/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import React, { useEffect, useRef, useState } from "react";
import { t } from "../i18n";
import { MediaPreview } from "./MediaPreview";
import { parseSrt, validateEdit } from "../subtitleEditing";

export default function EditingDialog({ project, episode, models = [], jobs = [], api, onClose }) {
  const dialog = useRef(null);
  const retry = useRef(null);
  const saving = useRef(false);
  const generationRetry = useRef(null);
  const appliedGeneration = useRef(null);
  const seconds = episode.shots.reduce((sum, shot) => sum + shot.duration, 0);
  const initial = episode.postproduction;
  const [settings, setSettings] = useState(() => initial && Object.keys(initial).length ? initial : {
    source_audio: "existing", source_volume: 1, tracks: [], subtitles: "custom",
    bilingual: project.brief.delivery.subtitles === "bilingual", cues: episode.output?.subtitle_cues || [],
  });
  const [error, setError] = useState("");
  const [invalidCue, setInvalidCue] = useState(null);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [musicOnly, setMusicOnly] = useState(initial?.source_audio === "mute");
  const available = kind => models.filter(m => m.kind === kind &&
    (project.mode === "mock" || (m.configured && m.priced)));
  const initialModel = kind => available(kind).find(m => m.id === project.brief.model_overrides?.[kind] ||
    m.aliases?.includes(project.brief.model_overrides?.[kind])) || available(kind).find(m => m.default) || available(kind)[0];
  const [generation, setGeneration] = useState(() => ({
    requirements: "", target: "both", text_model: initialModel("text")?.id || "",
    speech_model: initialModel("speech")?.id || "", voice_id:
      initialModel("speech")?.voice_ids?.includes(project.brief.voice_id) ? project.brief.voice_id : initialModel("speech")?.voice_id || "",
  }));
  const [job, setJob] = useState(() => jobs.filter(j => j.payload?.operation === "edit_generation" &&
    j.payload.episode_number === episode.script.number && j.id !== initial?.generation_job_id &&
    (["queued", "running"].includes(j.status) || j.status === "succeeded" &&
      (!episode.output?.edited_at || j.created_at > episode.output.edited_at)))
    .sort((a, b) => b.created_at.localeCompare(a.created_at))[0] || null);
  const [preview, setPreview] = useState(episode.output);
  const [versions, setVersions] = useState([...(episode.output_history || []), episode.output].filter(v => v?.file));
  const running = job && ["queued", "running"].includes(job.status);
  const generating = job?.payload?.operation === "edit_generation";
  const speechModel = available("speech").find(m => m.id === generation.speech_model);
  const locked = loading || uploading || submitting || running;
  useEffect(() => {
    if (job && job.payload?.operation !== "edit_generation") return;
    const latest = jobs.filter(j => j.payload?.operation === "edit_generation" &&
      j.payload.episode_number === episode.script.number && j.id !== initial?.generation_job_id &&
      (["queued", "running"].includes(j.status) || j.status === "succeeded" &&
        (!episode.output?.edited_at || j.created_at > episode.output.edited_at)))
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
    if (latest && (!job || latest.created_at > job.created_at)) setJob(latest);
  }, [jobs, job?.id]);
  useEffect(() => {
    if (!models.length) return;
    setGeneration(value => {
      const text = available("text").find(m => m.id === value.text_model) || initialModel("text");
      const speech = available("speech").find(m => m.id === value.speech_model) || initialModel("speech");
      return { ...value, text_model: text?.id || "", speech_model: speech?.id || "",
        voice_id: speech?.voice_ids?.includes(value.voice_id) ? value.voice_id : speech?.voice_id || "" };
    });
  }, [models]);
  useEffect(() => {
    dialog.current.showModal();
    return () => dialog.current?.close();
  }, []);
  useEffect(() => {
    if (Object.keys(initial || {}).length || episode.output?.subtitle_cues ||
        !episode.output?.subtitles) return;
    let cancelled = false;
    setLoading(true);
    api.request(`/api/files/${encodeURIComponent(episode.output.subtitles)}`)
      .then(response => response.text()).then(text => {
        if (!cancelled && !appliedGeneration.current) setSettings(value => ({ ...value, cues: parseSrt(text) }));
      }).catch(failure => { if (!cancelled) setError(failure.message); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, []);
  useEffect(() => {
    if (!running) return;
    let cancelled = false, fetching = false;
    const timer = setInterval(async () => {
      if (fetching) return;
      fetching = true;
      try {
        const next = await api.json(`/api/jobs/${job.id}`);
        if (cancelled) return;
        setJob(next);
        if (next.status === "succeeded" && next.payload?.operation !== "edit_generation") {
          setPreview(next.output);
          setVersions(values => [...values.filter(v => v.file !== next.output?.file), next.output]);
        } else if (next.status === "failed" || next.status === "cancelled")
          setError(next.error?.message || (typeof next.error === "string" ? next.error : "") || t("合成未完成，原成片已保留，请查看任务详情"));
      } catch (failure) { if (!cancelled) setError(failure.message); }
      finally { fetching = false; }
    }, 1500);
    return () => { cancelled = true; clearInterval(timer); };
  }, [job?.id, running, api]);
  useEffect(() => {
    if (!generating || job.status !== "succeeded" || !job.output || appliedGeneration.current === job.id) return;
    const result = job.output;
    appliedGeneration.current = job.id;
    setMusicOnly(false);
    setSettings(value => ({ ...value, generation_job_id: job.id,
      ...(result.target !== "subtitles" ? { tracks: result.tracks, source_audio: "original" } : {}),
      ...(result.target !== "voice" ? { cues: result.cues, subtitles: "custom", bilingual: result.bilingual } : {}),
    }));
    setGeneration(value => ({ ...value, ...job.payload.settings }));
  }, [job, generating]);
  useEffect(() => {
    if (["failed", "cancelled"].includes(job?.status))
      setError(job.error?.message || (typeof job.error === "string" ? job.error : "") ||
        t("合成未完成，原成片已保留，请查看任务详情"));
  }, [job?.id, job?.status]);
  const change = patch => { setSettings(value => ({ ...value, ...patch })); setError(""); setInvalidCue(null); };
  const trackChange = (index, patch) => change({ tracks: settings.tracks.map((v, i) => i === index ? { ...v, ...patch } : v) });
  const cueChange = (index, patch) => change({ cues: settings.cues.map((v, i) => i === index ? { ...v, ...patch } : v) });
  async function upload(event) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setUploading(true); setError("");
    try {
      const form = new FormData(); form.append("File", file);
      const artifact = await api.json("/api/files", form);
      change({ tracks: [...settings.tracks, { file: artifact.file, name: file.name, volume: musicOnly ? 1 : 0.2,
        start: 0, end: seconds, offset: 0, loop: musicOnly, fade: 0.3 }] });
    } catch (failure) { setError(failure.message); }
    finally { setUploading(false); }
  }
  async function importCaptions(event) {
    const file = event.target.files?.[0]; event.target.value = "";
    if (!file) return;
    setLoading(true);
    try { change({ cues: parseSrt(await file.text()), subtitles: "custom" }); }
    catch (failure) { setError(failure.message); }
    finally { setLoading(false); }
  }
  async function generate() {
    if (locked || saving.current) return;
    if (!generation.requirements.trim()) { setError(t("请填写生成要求")); return; }
    saving.current = true; setSubmitting(true); setError(""); setInvalidCue(null);
    const body = { ...generation, bilingual: settings.bilingual,
      speech_model: generation.target === "subtitles" ? null : generation.speech_model,
      voice_id: generation.target === "subtitles" ? null : generation.voice_id || null };
    const fingerprint = JSON.stringify(body);
    if (generationRetry.current?.fingerprint !== fingerprint)
      generationRetry.current = { fingerprint, key: crypto.randomUUID() };
    try {
      setJob(await api.json(`/api/projects/${project.id}/episodes/${episode.script.number}/editing/generate`,
        body, { headers: { "Idempotency-Key": generationRetry.current.key } }));
    } catch (failure) { setError(failure.message); }
    finally { saving.current = false; setSubmitting(false); }
  }
  async function save(event) {
    event.preventDefault();
    if (locked || saving.current) return;
    setInvalidCue(null);
    if (musicOnly && !settings.tracks.length) { setError(t("请先上传背景音乐")); return; }
    const issue = validateEdit(settings, seconds);
    if (issue) {
      setError(t(issue.message, issue.values));
      if (issue.field) {
        setInvalidCue(issue);
        const input = dialog.current.querySelector(`[data-cue-field="${issue.index}-${issue.field}"]`);
        input?.focus({ preventScroll: true });
        input?.scrollIntoView({ block: "center", inline: "nearest" });
      }
      return;
    }
    saving.current = true;
    setSubmitting(true); setError("");
    const body = { ...settings, cues: settings.subtitles === "none" ? [] : settings.cues };
    if (!body.generation_job_id) delete body.generation_job_id;
    const fingerprint = JSON.stringify(body);
    if (retry.current?.fingerprint !== fingerprint)
      retry.current = { fingerprint, key: crypto.randomUUID() };
    try {
      const result = await api.json(`/api/projects/${project.id}/episodes/${episode.script.number}/editing`, body,
        { headers: { "Idempotency-Key": retry.current.key } });
      setJob(result);
      if (result.status === "succeeded") { setPreview(result.output); retry.current = null; }
    } catch (failure) { setError(failure.message); }
    finally { saving.current = false; setSubmitting(false); }
  }
  useEffect(() => {
    if (job && !["queued", "running"].includes(job.status)) retry.current = null;
  }, [job?.status]);
  const cueField = (index, field) => ({
    "data-cue-field": `${index}-${field}`,
    ...(invalidCue?.index === index && invalidCue.field === field
      ? { "aria-invalid": true, "aria-describedby": "editing-error" } : {}),
  });
  return <dialog ref={dialog} className="revision-dialog editing-dialog" aria-labelledby="editing-title"
    onCancel={event => { if (submitting || uploading) event.preventDefault(); else onClose(); }}>
    <form noValidate onSubmit={save}>
      <div className="revision-header">
        <div><span className="revision-eyebrow">{t("第 {0} 集", [episode.script.number])} · {seconds}s</span>
          <h2 id="editing-title">{t("编辑声音与字幕")}</h2>
          <p>{t("调整音乐、环境音和画面字幕，保存为新的成片版本。")}</p></div>
        <button type="button" className="revision-close" disabled={submitting || uploading}
          aria-label={t("关闭修改面板")} onClick={onClose}>×</button>
      </div>
      <div className="editing-body">
        <aside className="editing-preview">
          <label>{t("成片版本")}<select aria-label={t("成片版本")} value={preview?.file || ""}
            onChange={e => setPreview(versions.find(v => v.file === e.target.value))}>
            {versions.map((v, i) => <option key={v.file} value={v.file}>{t("版本 {0}", [i + 1])}{i === versions.length - 1 ? ` · ${t("最新")}` : ""}</option>)}
          </select></label>
          <MediaPreview artifact={preview} kind="video" api={api} onError={setError} />
          <p className="muted">{t("保存后在这里预览实际合成效果。修改前的版本仍可选择和下载。")}</p>
          <p className="muted">{t(musicOnly ? "上传音乐并试听后，保存为新版本。原镜头与旧成片保留。"
            : "先生成并试听草稿，再保存为新版本。原镜头与旧成片保留。")}</p>
        </aside>
        <div className="editing-controls">
          <div className="editing-purpose" role="group" aria-label={t("声音编辑方式")}>
            <button type="button" disabled={locked} aria-pressed={musicOnly} onClick={() => {
              setMusicOnly(true);
              if (!musicOnly) change({ source_audio: "mute", tracks: [], generation_job_id: null });
            }}>{t("仅背景音乐（不配音）")}</button>
            <button type="button" disabled={locked} aria-pressed={!musicOnly}
              onClick={() => setMusicOnly(false)}>{t("配音与字幕生成")}</button>
          </div>
          {musicOnly && <p className="editing-music-note">{t("仅使用下方音乐音轨，原有声音已关闭。切换到此模式会清空待合成音轨；上传背景音乐后直接保存，无需配音模型或音色。目前支持上传音乐，暂不支持按文字自动生成或搜索歌曲。")}</p>}
          {!musicOnly && <fieldset className="editing-generation" disabled={locked}>
            <legend>{t("按要求自动生成")}</legend>
            <label>{t("生成要求")}<textarea aria-label={t("生成要求")} rows="3" maxLength={4000} value={generation.requirements}
              placeholder={t("例如：用温和的中文旁白讲述画面，保留停顿，并生成中英双语字幕。")}
              onChange={e => setGeneration(value => ({ ...value, requirements: e.target.value }))} /></label>
            <div className="editing-grid">
              <label>{t("生成内容")}<select aria-label={t("生成内容")} value={generation.target}
                onChange={e => setGeneration(value => ({ ...value, target: e.target.value }))}>
                <option value="both">{t("配音与字幕")}</option>
                <option value="voice">{t("仅配音")}</option>
                <option value="subtitles">{t("仅字幕")}</option>
              </select></label>
              <label>{t("文本模型")}<select aria-label={t("文本模型")} value={generation.text_model}
                onChange={e => setGeneration(value => ({ ...value, text_model: e.target.value }))}>
                {!available("text").length && <option value="">{t("暂无可用模型")}</option>}
                {available("text").map(m => <option key={m.id} value={m.id}>{m.version || m.model}</option>)}
              </select></label>
            </div>
            {generation.target !== "subtitles" && <div className="editing-grid">
              <label>{t("配音模型")}<select aria-label={t("配音模型")} value={generation.speech_model} onChange={e => {
                const model = available("speech").find(m => m.id === e.target.value);
                setGeneration(value => ({ ...value, speech_model: e.target.value, voice_id: model?.voice_id || "" }));
              }}>
                {!available("speech").length && <option value="">{t("暂无可用模型")}</option>}
                {available("speech").map(m => <option key={m.id} value={m.id}>{m.version || m.model}</option>)}
              </select></label>
              <label>{t("配音音色")}<select aria-label={t("配音音色")} value={generation.voice_id}
                onChange={e => setGeneration(value => ({ ...value, voice_id: e.target.value }))}>
                {(speechModel?.voice_ids || []).map(id => <option key={id} value={id}>{speechModel.voice_names?.[id] || id}</option>)}
              </select></label>
            </div>}
            {generation.target !== "voice" && <label className="editing-check"><input type="checkbox"
              checked={settings.bilingual} onChange={e => change({ bilingual: e.target.checked })} />
              {t("生成中英双语字幕")}</label>}
            <p className="muted">{t("生成配音将替换下方音轨，生成字幕将替换时间轴；均可试听或修改后再保存。")}</p>
            <p className="muted">{t("生成会按所选模型计费；保存合成不调用模型。当前未接入音乐与环境音生成模型，这两类素材可上传。")}</p>
            <button type="button" className="primary" disabled={!generation.text_model ||
              generation.target !== "subtitles" && !generation.speech_model || !generation.requirements.trim()}
              onClick={generate}>{t("生成并预览草稿")}</button>
          </fieldset>}
          <fieldset disabled={locked}>
            <legend>{t("声音与音乐")}</legend>
            <div className="editing-grid">
              <label>{t("基础声音")}<select aria-label={t("基础声音")} value={settings.source_audio}
                disabled={musicOnly} onChange={e => change({ source_audio: e.target.value })}>
                <option value="existing">{t("沿用当前镜头声音方案")}</option>
                <option value="original">{t("仅保留原视频片段声音")}</option>
                <option value="mute">{t("静音基础声音")}</option>
              </select></label>
              <label>{t("基础音量")} · {Math.round(settings.source_volume * 100)}%
                <input type="range" min="0" max="2" step="0.05" value={settings.source_volume}
                  onChange={e => change({ source_volume: Number(e.target.value) })} /></label>
            </div>
            {settings.tracks.map((track, index) => <div className="editing-track" key={`${track.file}-${index}`}>
              <div className="editing-track-heading"><b>{track.name || t("音轨 {0}", [index + 1])}</b>
                <button type="button" onClick={() => change({ tracks: settings.tracks.filter((_, i) => i !== index) })}>{t("移除")}</button></div>
              <MediaPreview artifact={track} kind="audio" api={api} onError={setError} />
              <label>{t("音轨音量")} · {Math.round(track.volume * 100)}%
                <input type="range" min="0" max="2" step="0.05" value={track.volume}
                  onChange={e => trackChange(index, { volume: Number(e.target.value) })} /></label>
              <div className="editing-grid">
                {[["start", "视频开始秒数"], ["end", "视频结束秒数"], ["offset", "素材开始秒数"], ["fade", "淡入淡出秒数"]].map(([key, label]) =>
                  <label key={key}>{t(label)}<input type="number" step="0.01" min="0" max={key === "fade" ? 10 : key === "offset" ? undefined : seconds}
                    value={Number.isFinite(track[key]) ? track[key] : ""} onChange={e => trackChange(index, { [key]: e.target.value === "" ? NaN : Number(e.target.value) })} /></label>)}
              </div>
              <label className="editing-check"><input type="checkbox" checked={track.loop}
                onChange={e => trackChange(index, { loop: e.target.checked })} />{t("循环至播放时段结束")}</label>
            </div>)}
            <label className="editing-upload">{uploading ? t("正在上传…") :
              t(musicOnly ? "＋ 上传背景音乐" : "＋ 上传音乐 / 背景音 / 配音")}
              <input type="file" accept=".mp3,.wav,.m4a" disabled={locked || settings.tracks.length >= 16} onChange={upload} /></label>
          </fieldset>
          <fieldset disabled={locked}>
            <legend>{t("画面字幕")}</legend>
            <label>{t("字幕显示")}<select aria-label={t("字幕显示")} value={settings.subtitles} onChange={e => change({ subtitles: e.target.value })}>
              <option value="custom">{t("使用下方时间轴")}</option><option value="none">{t("移除后期字幕")}</option>
            </select></label>
            {settings.subtitles === "custom" && <>
              <label className="editing-check"><input type="checkbox" checked={settings.bilingual}
                onChange={e => change({ bilingual: e.target.checked })} />{t("中英双语：中文在上，英文在下")}</label>
              <p className="muted">{t("时间为本集起点的秒数。字幕不参与配音；双语正文第一行中文，第二行英文。")}</p>
              {settings.cues.map((cue, index) => <div className="editing-cue" key={index}>
                <div className="editing-grid">
                  <label>{t("开始秒数")}<input {...cueField(index, "start")} type="number" min="0" max={seconds} step="any" value={Number.isFinite(cue.start) ? cue.start : ""}
                    onChange={e => cueChange(index, { start: e.target.value === "" ? NaN : Number(e.target.value) })} /></label>
                  <label>{t("结束秒数")}<input {...cueField(index, "end")} type="number" min="0" max={seconds} step="any" value={Number.isFinite(cue.end) ? cue.end : ""}
                    onChange={e => cueChange(index, { end: e.target.value === "" ? NaN : Number(e.target.value) })} /></label>
                </div>
                <label>{t("字幕 {0}", [index + 1])}<textarea {...cueField(index, "text")} aria-label={t("字幕 {0}", [index + 1])} rows="2" maxLength={2000} value={cue.text}
                  onChange={e => cueChange(index, { text: e.target.value })} /></label>
                <button type="button" onClick={() => change({ cues: settings.cues.filter((_, i) => i !== index) })}>{t("删除这条字幕")}</button>
              </div>)}
              <div className="editing-grid"><button type="button" onClick={() => {
                const start = settings.cues.at(-1)?.end || 0;
                change({ cues: [...settings.cues, { start, end: Math.min(start + 3, seconds), text: "" }] });
              }} disabled={settings.cues.length >= 2000 || (settings.cues.at(-1)?.end || 0) >= seconds}>{t("＋ 添加字幕")}</button>
                <label className="editing-upload">{t("导入 SRT（替换时间轴）")}<input type="file" accept=".srt" onChange={importCaptions} /></label></div>
            </>}
          </fieldset>
        </div>
      </div>
      <div className="editing-status" aria-live="polite">
        {error && <p id="editing-error" className="revision-error" role="alert">{t(error)}</p>}
        {loading && <p>{t("正在读取现有字幕…")}</p>}
        {running && <p className="working-status">{t(generating ? "正在生成声音与字幕草稿，可关闭面板，重新打开后继续查看。" :
          "正在合成新版本，可关闭面板，完成后会自动更新成片。")}</p>}
        {job?.status === "succeeded" && <p className="approved">{t(generating ?
          "草稿已生成，请试听并检查字幕，再保存合成新版本。" : "新版本已保存，可播放检查声音与字幕。")}</p>}
      </div>
      <div className="revision-footer"><span className="revision-shortcut">{t("原镜头与旧成片保留")}</span>
        <div><button type="button" disabled={submitting || uploading} onClick={onClose}>{t("关闭")}</button>
          <button type="submit" className="revision-save" disabled={locked}>
            {submitting ? t("正在提交…") : t("保存并合成新版本")}<span aria-hidden="true">→</span>
          </button></div>
      </div>
    </form>
  </dialog>;
}
