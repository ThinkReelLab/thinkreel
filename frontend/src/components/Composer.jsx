/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t, getLanguage } from "../i18n.js";

import React, { useEffect, useRef, useState } from "react";
import { modelAvailable, modelLabel, modelSupportsProject, selectModel } from "../api/modelSelection";
import { browserSettingsStorage, compatibleSettings, modelPreferences, restoreSettings, saveSettings, sessionSettingsKey } from "../api/composerSettings";

const skillNames = { "video-production": "视频制作", storyboard: "分镜设计", "audio-subtitles": "音频与字幕",
  "seedance-generation": "Seedance 视频生成", "content-strategy": "内容策划", "web-research": "联网搜索",
  "prompt-optimization": "提示词优化", "quality-review": "成片质检", "publishing-analytics": "发布与复盘" };
const modelDetails = model => model
  ? `${modelLabel(model)}${model.default ? t("\n推荐模型") : ""}`
    + (!model.configured ? t("\n未配置 API 密钥") : !model.priced ? t("\n未配置价格") : "")
  : t("没有匹配当前配置的可用模型");
function ModelIcon({ kind }) {
  const paths = {
    text: <><path d="M4 5h12M10 5v12M7 17h6" /></>,
    image: <><rect x="3" y="3" width="14" height="14" rx="2" /><path d="m3 14 4-4 3 3 3-5 4 6" /><circle cx="7" cy="7" r="1" /></>,
    video: <><rect x="2" y="4" width="12" height="12" rx="2" /><path d="m14 8 4-2v8l-4-2" /></>,
    speech: <path d="M3 8v4M6.5 5v10M10 2v16M13.5 5v10M17 8v4" />,
  };
  return <svg className="model-icon" viewBox="0 0 20 20" fill="none" stroke="currentColor"
    strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{t(paths[kind])}</svg>;
}
export default function Composer({ api, models, skills, mode, session, projectTitle, projectLanguage, send, saveModels, busy, onError, draft, setDraft }) {
  const [projectTarget, setProjectTarget] = useState("current");
  const currentProject = !!session?.project_id && projectTarget === "current";
  const settingsSession = currentProject ? session : { ...session, project_id: null };
  const [settings, setSettings] = useState(() => restoreSettings(models, mode, session, browserSettingsStorage()));
  const { choices, resolution, seconds, ratio, imageSize, voice, audio, ambientAudio, subtitles, contentLanguageChoice } = settings;
  const settingsRef = useRef(settings);
  const [preferenceStatus, setPreferenceStatus] = useState("");
  const preferenceRequest = useRef(0);
  function updateSettings(changes) {
    const next = compatibleSettings({ ...settingsRef.current, ...changes }, models, mode, settingsSession);
    settingsRef.current = next;
    setSettings(next);
    if (!saveSettings(next, mode, settingsSession, browserSettingsStorage())) {
      onError(t("浏览器无法保存制作设置，请检查浏览器存储权限；当前选择仍可用于发送消息。"));
    }
    if ((changes.choices || "resolution" in changes || "voice" in changes
        || "ambientAudio" in changes || "subtitles" in changes) && session?.id && projectTarget !== "new") {
      const request = ++preferenceRequest.current;
      setPreferenceStatus("saving");
      saveModels(session.id, modelPreferences(next.choices, next)).then(() => {
        if (request === preferenceRequest.current) setPreferenceStatus("saved");
      }).catch(() => {
        if (request !== preferenceRequest.current) return;
        setPreferenceStatus("failed");
        onError(t("模型选择已保存在当前浏览器，但服务端未保存成功。请确认后端已更新，稍后重新选择以保存。"));
      });
    }
  }
  const setChoices = change => updateSettings({ choices: change(settingsRef.current.choices) });
  const setResolution = resolution => updateSettings({ resolution });
  const setSeconds = seconds => updateSettings({ seconds });
  const setRatio = ratio => updateSettings({ ratio });
  const setImageSize = imageSize => updateSettings({ imageSize });
  const setVoice = voice => updateSettings({ voice });
  const setAudio = audio => updateSettings({ audio });
  const setSubtitles = subtitles => updateSettings({ subtitles });
  const setContentLanguage = contentLanguageChoice => updateSettings({ contentLanguageChoice });
  const [skill, setSkill] = useState("");
  const [files, setFiles] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(null);
  const contentLanguage = currentProject ? projectLanguage || session.content_language || "zh"
    : contentLanguageChoice || session?.content_language || getLanguage();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const input = useRef();
  const options = { ratio, resolution, seconds, audio, ambientAudio, imageSize, voice };
  const effective = Object.fromEntries(["text", "image", "video", "speech"].map(kind => [kind,
    selectModel(models, mode, kind, choices[kind], options)]));
  // 没有匹配规格时，用已选模型的能力引导修正新项目参数。
  // When specifications do not match, use selected model capabilities to guide corrections to new
  // project parameters.
  const video = effective.video || selectModel(models, mode, "video", choices.video);
  const image = effective.image || selectModel(models, mode, "image", choices.image);
  const speech = effective.speech || selectModel(models, mode, "speech", choices.speech);
  const videos = video ? [video] : [];
  const images = image ? [image] : [];
  const speeches = speech ? [speech] : [];
  const unique = values => [...new Set(values)];
  const ratios = unique(videos.flatMap(value => value.aspect_ratios || [])).filter(value =>
    images.some(image => image.aspect_ratios?.includes(value)));
  const candidates = videos.filter(value => value.aspect_ratios?.includes(ratio) &&
    (audio !== "native" || value.native_audio));
  const resolutions = unique(candidates.flatMap(value => value.resolutions));
  const durations = unique(candidates.filter(value => value.resolutions.includes(resolution))
    .flatMap(value => value.durations)).sort((a, b) => a - b);
  const imageSizes = unique(images.flatMap(value => (value.image_sizes || [])
    .filter(size => value.size_profiles?.[size]?.[ratio])));
  const voices = unique(speeches.flatMap(value => value.voice_ids || []));
  const valid = !!effective.image && !!effective.video
    && resolutions.includes(resolution) && durations.includes(Number(seconds)) && ratios.includes(ratio)
    && (!imageSize || images.some(value => value.size_profiles?.[imageSize]?.[ratio]))
    && (audio !== "voiceover" || !!effective.speech);
  const acceptedSettingsKey = sessionSettingsKey(session);
  useEffect(() => {
    if (!models.length || preferenceStatus === "saving" || preferenceStatus === "failed") return;
    const next = restoreSettings(models, mode, session, browserSettingsStorage());
    settingsRef.current = next;
    setSettings(next);
  }, [acceptedSettingsKey, models, mode, preferenceStatus]);
  useEffect(() => {
    setFiles([]);
    ++preferenceRequest.current;
    setPreferenceStatus("");
  }, [session?.id]);
  useEffect(() => { setProjectTarget("current"); }, [session?.id, session?.project_id]);
  useEffect(() => {
    if (projectTarget !== "current" || preferenceStatus === "saving" || preferenceStatus === "failed") return;
    const next = restoreSettings(models, mode, session, browserSettingsStorage());
    settingsRef.current = next;
    setSettings(next);
  }, [projectTarget]);
  async function submit(event) {
    event?.preventDefault();
    if (!draft.trim() || busy || uploading) return;
    const body = { Message: draft.trim(), Language: getLanguage(),
      ProjectTarget: currentProject ? "current" : "new",
      ...(!currentProject ? { ContentLanguage: contentLanguage } : {}),
      RequestId: crypto.randomUUID(), Model: choices.text || "auto",
      ModelOverrides: Object.fromEntries(Object.entries(choices).filter(([kind, value]) => kind !== "text" && value)),
      Skill: skill || null, Attachments: files.map(file => file.filename),
      Delivery: { subtitles, ambient_audio: ambientAudio },
      ...(valid ? { Resolution: resolution, VoiceId: voice,
        ...(!currentProject ? { ShotSeconds: Number(seconds), Ratio: ratio,
          ImageSize: imageSize, NativeAudio: audio === "native",
          Voiceover: audio === "voiceover" } : {}) } : {}) };
    // 保留输入和附件直至服务端接收完成，失败时可以继续编辑。
    // Retain input and attachments until server acceptance completes so failed submissions remain
    // editable.
    if (await send(body, files)) { setDraft(""); setFiles([]); }
  }
  async function upload(event) {
    const selected = Array.from(event.target.files);
    event.target.value = "";
    if (!selected.length) return;
    setUploading(true);
    try {
      for (const [index, file] of selected.entries()) {
        setUploadProgress({ name: file.name, index: index + 1, total: selected.length });
        const form = new FormData();
        form.append("File", file);
        const result = await api.json("/api/files", form);
        setFiles(values => [...values, result]);
      }
    } catch (error) { onError(error.message); }
    finally { setUploading(false); setUploadProgress(null); }
  }
  return <div className="bottom"><form className="composer" onSubmit={submit}
    onKeyDown={event => { if (event.key === "Escape") setSettingsOpen(false); }}>
    {session?.project_id ? <div className="composer-context">
      <div id="composer-context" className={`composer-context-status${currentProject ? "" : " is-new"}`}
        role="status" title={currentProject ? projectTitle : t("新题材独立制作，原项目保留")}>
        <span className="composer-context-marker" aria-hidden="true" />
        <span className="composer-context-label">{t(currentProject ? "当前项目" : "新项目")}</span>
        <span className="composer-context-name">{currentProject ? projectTitle || t("制作项目") : t("原项目保留")}</span>
      </div>
      <button type="button" className="composer-context-action" disabled={busy}
        onClick={() => setProjectTarget(currentProject ? "new" : "current")}>
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3"
          strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          {currentProject ? <path d="M8 3v10M3 8h10" /> : <path d="m6 4-4 4 4 4M2 8h11" />}
        </svg>
        {t(currentProject ? "另做新项目" : "返回当前项目")}
      </button>
    </div> : <div className="composer-caption"><span className="agentmode"><span aria-hidden="true">✦</span> ThinkReel
      <span className="studio-divider">/</span><span className="studio-label">{t("创作控制台")}</span></span>
      <span><kbd>Enter</kbd>{t("发送")}<span className="caption-divider">·</span> <kbd>Shift + Enter</kbd>{t("换行")}</span>
    </div>}
    {uploading && <div className="working-status upload-status" role="status">
      <i className="reference-spinner" aria-hidden="true" />
      <span>{t("正在上传素材")}{uploadProgress && ` ${uploadProgress.index} / ${uploadProgress.total}：${uploadProgress.name}`}</span>
    </div>}
    {!!files.length && <div className="attachlist">{files.map(file => <button type="button" key={file.filename}
      disabled={busy} onClick={() => setFiles(values => values.filter(f => f.filename !== file.filename))}>
      {file.name} ×</button>)}</div>}
    <textarea aria-label={t("创作消息")} aria-describedby={session?.project_id ? "composer-context" : undefined} placeholder={t(currentProject
      ? "直接说想改哪里，例如：第 1 集第 3 镜改用低机位，其他镜头不变…" : "描述新题材，或先讨论创作方向…")}
      value={draft} disabled={busy} onChange={e => setDraft(e.target.value)} rows={2}
      onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) submit(e); }} />
    <div className="composer-toolbar">
      <button type="button" className={`settings-toggle ${settingsOpen ? "active" : ""}`}
        aria-expanded={settingsOpen} aria-controls="composer-settings"
        onClick={() => setSettingsOpen(value => !value)}>{t("☷ 模型与制作设置")}<span>{settingsOpen ? "⌃" : "⌄"}</span></button>
      <span className="composer-spec">{t(ratio)} · {t(resolution)}</span>
      <div className="controltail">
        <input ref={input} type="file" className="file-input" aria-label={t("选择素材文件")} multiple onChange={upload}
          accept=".mp4,.mov,.wav,.mp3,.m4a,.png,.jpg,.webp,.srt,.txt,.md" />
        <button type="button" className="attach" aria-label={uploading ? t("正在上传素材") : t("上传素材")} disabled={busy || uploading}
          onClick={() => input.current.click()}>{uploading ? <i className="reference-spinner" aria-hidden="true" /> : "＋"}</button>
        <button className="send" aria-label={t("发送消息")} disabled={busy || uploading || !draft.trim()}>
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8"
            strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 15 15 5M5 5h10v10" /></svg>
        </button>
      </div>
    </div>
    <div className="controls composer-settings" id="composer-settings" hidden={!settingsOpen}><div className="model-controls">
      {Object.entries({ text: t("文本"), image: t("图片"), video: t("视频"), speech: t("音频") }).map(([kind, label]) =>
        <label key={kind} className="model-field"><span className="model-kind"><ModelIcon kind={kind} />{label}</span>
        <select className="model-select" aria-label={t("{0}模型", [label])} disabled={busy} value={choices[kind]}
          title={modelDetails(effective[kind])}
          onChange={e => setChoices(value => ({ ...value, [kind]: e.target.value }))}>
          {!choices[kind] && <option value="" disabled>{t("暂无可用模型")}</option>}
          {choices[kind]
            && !models.some(model => model.kind === kind && model.id === choices[kind])
            && <option value={choices[kind]} disabled>{t(choices[kind])}{t("· 已移除")}</option>}
          {models.filter(model => model.kind === kind).map(model => <option key={model.id} value={model.id}
            title={modelDetails(model)}
            disabled={!modelAvailable(model, mode) || !modelSupportsProject(model, mode, settingsSession)}>
            {modelLabel(model)}{model.default ? t(" · 推荐") : ""}
            {mode !== "mock" && (!model.configured ? t(" · 未配置") : !model.priced ? t(" · 未报价") : "")}
            {!modelSupportsProject(model, mode, settingsSession) ? t(" · 与当前项目规格不兼容") : ""}
          </option>)}
        </select></label>)}</div>
      <div className="composer-footer"><div className="production-controls">
      <select aria-label={t("视频分辨率")} title={t("视频分辨率")} disabled={busy} value={resolution} onChange={e => setResolution(e.target.value)}>
        {!resolutions.includes(resolution) && <option value={resolution} disabled>{resolution}</option>}
        {resolutions.map(value => <option key={value}>{value}</option>)}
      </select>
      <select aria-label={t("画幅")} title={t("画幅")} disabled={busy || currentProject} value={ratio} onChange={e => setRatio(e.target.value)}>
        {!ratios.includes(ratio) && <option value={ratio} disabled>{ratio}</option>}
        {ratios.map(value => <option key={value}>{value}</option>)}
      </select>
      <select aria-label={t("图片尺寸")} disabled={busy || currentProject} value={imageSize} onChange={e => setImageSize(e.target.value)}>
        <option value="">{t("图片尺寸 · 默认")}</option>
        {imageSize && !imageSizes.includes(imageSize) && <option value={imageSize} disabled>{imageSize}</option>}
        {imageSizes.map(value => <option key={value}>{value}</option>)}
      </select>
      <select aria-label={t("声音制作")} disabled={busy || currentProject} value={audio} onChange={e => setAudio(e.target.value)}>
        <option value="voiceover">{t("后期配音")}</option>
        <option value="native" disabled={!videos.some(value => value.native_audio)}>{t("原生声音")}</option>
        <option value="silent">{t("保留原声 · 不配音")}</option>
      </select>
      <select aria-label={t("环境声音")} disabled={busy || !video?.native_audio}
        value={video?.native_audio ? (ambientAudio ? "generate" : "none") : "unavailable"}
        onChange={e => updateSettings({ ambientAudio: e.target.value === "generate" })}>
        {video?.native_audio ? <>
          <option value="generate">{t("环境声 · 自动生成")}</option>
          <option value="none">{t("环境声 · 不生成")}</option>
        </> : <option value="unavailable">{t("环境声 · 需后期添加")}</option>}
      </select>
      <select aria-label={t("创作语言")} title={t("创作语言")} disabled={busy || currentProject}
        value={contentLanguage} onChange={e => setContentLanguage(e.target.value)}>
        <option value="zh">{t("中文创作")}</option><option value="en">{t("英文创作")}</option>
      </select>
      <select aria-label={t("字幕语言")} disabled={busy} value={subtitles} onChange={e => setSubtitles(e.target.value)}>
        <option value="zh">{t("中文字幕")}</option>
        <option value="en">{t("英文字幕")}</option>
        <option value="bilingual">{t("中英双字幕")}</option>
        <option value="none">{t("不加字幕")}</option>
      </select>
      {audio === "voiceover" && <select aria-label={t("音色")} disabled={busy} value={voice}
        onChange={e => setVoice(e.target.value)}>
        <option value="">{t("音色 · 默认")}</option>
        {voice && !voices.includes(voice) && <option value={voice} disabled>{voice}</option>}
        {voices.map(value => <option key={value} value={value} title={value}>
          {t(speech?.voice_names?.[value] || value)}
        </option>)}
      </select>}
      <select aria-label={t("镜头时长")} disabled={busy || currentProject} value={seconds} onChange={e => setSeconds(Number(e.target.value))}>
        {!durations.includes(Number(seconds)) && <option value={seconds} disabled>{seconds}{t("秒/镜头")}</option>}
        {durations.map(value => <option key={value} value={value}>{value}{t("秒/镜头")}</option>)}
      </select>
      <select aria-label={t("选择技能")} disabled={busy} value={skill} onChange={e => setSkill(e.target.value)}>
        <option value="">{t("技能 · 自动")}</option>
        {skills.map(skill => <option key={skill.id} value={skill.id}>{skillNames[skill.id] || skill.name}</option>)}
      </select></div>
      </div>
    </div></form>
    {settingsOpen && currentProject && <div className="note">{t("在聊天中描述要调整的制作要求；草稿直接修改，影响已有内容时保留原版并建立同题材调整版。配音和字幕可在原项目修改。")}</div>}
    {preferenceStatus && <div className="note" role="status">{t(preferenceStatus === "saving"
      ? "正在保存模型选择…" : preferenceStatus === "saved" ? "模型选择已保存"
        : "模型选择仅保存在当前浏览器，服务端保存未完成。")}</div>}
    <div className="note">{!valid ? t("可继续文本对话；开始制作前请配置支持当前规格的模型。") : mode === "mock"
      ? t("当前为离线预演，尚未调用模型 API。")
      : t("剧本、参考素材与分镜需确认 · 制作任务支持按集提交")}</div></div>;
}
