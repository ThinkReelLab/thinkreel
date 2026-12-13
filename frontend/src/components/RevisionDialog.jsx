/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import React, { useEffect, useRef, useState } from "react";
import { MediaPreview } from "./MediaPreview";

export default function RevisionDialog({ item, value, onChange, onSubmit, onClose, disabled, api }) {
  const dialog = useRef(null);
  const feedbackInput = useRef(null);
  const submitting = useRef(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [numbers, setNumbers] = useState(item.episodeNumbers || []);
  const [visual, setVisual] = useState(item.visualPrompt || "");
  const [invariants, setInvariants] = useState(item.invariants || "");
  const [mode, setMode] = useState("edit");
  const [url, setUrl] = useState("");
  const [acknowledged, setAcknowledged] = useState(false);
  const asset = item.type === "asset";
  const script = item.type === "script";
  const direction = item.type === "script_options";
  const importing = asset && mode === "import";
  const valid = asset ? (importing ? !!url.trim() : !!visual.trim()) &&
    (!item.recovery?.unknown || acknowledged) : !!value.trim() && (!script || numbers.length > 0);
  const locked = saving || disabled;
  const suggestions = direction ? [t("方向标题"), t("首集样稿"), t("开场与结尾")]
    : script ? [t("剧情与人物"), t("对白与节奏"), t("开场与结尾")]
    : asset ? [t("人物与服装"), t("构图与镜头"), t("色彩与光线")] : [t("画面与动作"), t("镜头节奏"), t("对白与旁白")];

  useEffect(() => {
    const element = dialog.current;
    element.showModal();
    feedbackInput.current?.focus();
    return () => element.close();
  }, []);

  async function submit(event) {
    event.preventDefault();
    if (submitting.current || locked || !valid) return;
    submitting.current = true;
    setSaving(true);
    setError("");
    try {
      const options = asset ? { AllowPaidRetry: acknowledged, ...(importing
        ? { ReferenceUrl: url.trim() } : { VisualPrompt: visual.trim(), Invariants: invariants.trim() }) } : {};
      const result = await onSubmit(value.trim(), script ? numbers : [], options);
      if (result?.ok) onClose();
      else setError(result?.error || t("修改要求未保存，请稍后重试。"));
    } catch (failure) {
      setError(failure.message || t("修改要求未保存，请稍后重试。"));
    } finally {
      submitting.current = false;
      setSaving(false);
    }
  }

  function feedbackEditor() {
    return <>
      <label className="revision-section-label" htmlFor="revision-feedback">{t("你想怎么修改？")}</label>
      <textarea id="revision-feedback" ref={element => { feedbackInput.current = element; }}
        value={value} maxLength={4000} disabled={locked}
        aria-describedby="revision-input-hint" aria-invalid={!!error}
        placeholder={direction
          ? t("例如：围绕“如果智能进化的答案不是人类，而是它们？”改写标题和首集，在画面中展示它们第一次使用工具。")
          : script
          ? t("例如：减少唱词，增加李二与魏征的互动；保留朝堂舞台设定，结尾呼应开场，每集控制在 60 秒。")
          : asset
          ? t("例如：眼睛长在动物头部，露出眼睑和轮廓；保留废墟与冷蓝灰侧光，去掉机械眼和发光环。")
          : t("例如：第一镜直接展示冲突，缩短空镜停留，让人物动作与对白衔接更自然。")}
        onChange={event => { onChange(event.target.value); setError(""); }} />
      <div className="revision-input-meta" id="revision-input-hint">
        <span>{asset ? t("只写这里也可以。生成前会把新要求合入画面计划，保留未要求改变的视觉锚点。")
          : t("描述具体变化，也可以注明想保留的部分")}</span>
        <span>{value.length.toLocaleString()} / 4,000</span>
      </div>
      <div className="revision-suggestions" aria-label={t("修改方向")}>
        {suggestions.map(label => <button type="button" key={label} disabled={locked}
          onClick={() => {
            onChange(`${value}${value.trim() ? "\n" : ""}${label}：`.slice(0, 4000));
            setError("");
            feedbackInput.current?.focus();
          }}>+ {label}</button>)}
      </div>
    </>;
  }

  return <dialog ref={dialog} className="revision-dialog" aria-labelledby="revision-title"
    aria-describedby="revision-description" onCancel={event => {
      if (saving) event.preventDefault();
      else onClose();
    }}>
    <form onSubmit={submit} onKeyDown={event => {
      if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !event.nativeEvent.isComposing) {
        event.preventDefault();
        event.currentTarget.requestSubmit();
      }
    }}>
      <div className="revision-header">
        <div>
          <span className="revision-eyebrow"><svg width="14" height="14" viewBox="0 0 24 24" fill="none"
            stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
            <path d="m15 5 4 4M4 20l4-1L20 7a2.8 2.8 0 0 0-4-4L4 15z" />
          </svg>{t("创作调整")}</span>
          <h2 id="revision-title">{direction ? t(item.target ? "修改这个方向" : "修改全部方向")
            : <>{t("修改")}{script ? t("这个剧本") : asset ? t("参考素材") : t("本集分镜")}</>}</h2>
          <p id="revision-description">{t("把想调整的细节写下来，让下一版更接近你的构想。")}</p>
        </div>
        <button type="button" className="revision-close" aria-label={t("关闭修改面板")}
          disabled={saving} onClick={onClose}>×</button>
      </div>
      <div className="revision-body">
        <aside className="revision-context">
          <span className="revision-section-label">{direction ? t("当前方向")
            : <>{t("当前")}{script ? t("方案") : asset ? t("素材") : t("分镜")}</>}</span>
          <h3>{item.name}</h3>
          {asset && <MediaPreview artifact={item.reference} kind="image" api={api} onError={setError} />}
          <p>{item.description}</p>
          {item.invariants && <details><summary>{t("查看视觉锚点")}</summary><p>{item.invariants}</p></details>}
        </aside>
        <div className="revision-editor">
          {asset && <>
            <div className="revision-suggestions" aria-label={t("素材恢复方式")}>
              <button type="button" disabled={locked} aria-pressed={!importing} onClick={() => setMode("edit")}>{t("修改后生成")}</button>
              <button type="button" disabled={locked} aria-pressed={importing} onClick={() => setMode("import")}>{t("导入参考图片")}</button>
            </div>
            {item.recovery && <p className="revision-next">{t(item.recovery.message)}</p>}
            {importing ? <>
              <label className="revision-section-label" htmlFor="reference-url">{t("参考图片 HTTPS 地址")}</label>
              <input id="reference-url" type="url" value={url} required pattern="https://.*" maxLength={4000}
                disabled={locked} placeholder="https://…" onChange={event => { setUrl(event.target.value); setError(""); }} />
              <p className="revision-next">{t("使用你有权使用的图片。导入后预览并确认，再继续制作。")}</p>
            </> : <>
              {feedbackEditor()}
              <details className="revision-reference-fields">
              <summary>{t("手动编辑画面描述与视觉锚点")}</summary>
              <p className="muted">{t("这里是规划前的描述与保留项，可直接修改。生成后在素材卡片查看实际生成依据。")}</p>
              <label className="revision-section-label" htmlFor="reference-visual">{t("画面描述 · 本次规划的基础")}</label>
              <textarea id="reference-visual" value={visual} maxLength={8000} disabled={locked}
                onChange={event => { setVisual(event.target.value); setError(""); }} />
              <label className="revision-section-label" htmlFor="reference-invariants">{t("视觉锚点 · 希望保持的特征")}</label>
              <textarea id="reference-invariants" value={invariants} maxLength={4000} disabled={locked}
                onChange={event => { setInvariants(event.target.value); setError(""); }} />
              </details>
            </>}
            {item.recovery?.unknown && <label className="revision-next">
              <input type="checkbox" checked={acknowledged} disabled={locked}
                onChange={event => setAcknowledged(event.target.checked)} />{t("我已核实原请求，允许重置此素材；重新生成可能重复付费")}</label>}
          </>}
          {script && <fieldset className="revision-episodes" disabled={locked}>
            <legend className="revision-section-label">{t("修改哪些集？")}</legend>
            {(item.episodeNumbers || []).map(number => <label key={number}>
              <input type="checkbox" checked={numbers.includes(number)} onChange={event =>
                setNumbers(values => event.target.checked ? [...values, number].sort((a, b) => a - b)
                  : values.filter(value => value !== number))} />{t("第")}{number}{t("集")}</label>)}
          </fieldset>}
          {!asset && feedbackEditor()}
          <p className="revision-next">{direction
            ? t("可以修改标题、方向说明和首集样稿。上一版会保留，修改完成后可继续比较和选择。")
            : script
            ? t("提交后自动调整并审稿。整份新版完成前保留当前剧本，完成后可对照上一版再选择。")
            : importing ? t("导入只归档图片，不调用图片生成模型。")
            : asset ? t("提交后自动生成此素材的新版参考图片，进度将在素材卡片中显示。将按模型价格预留费用，完成后请重新确认。此素材的变体和相关分镜需要重新生成。")
              : t("提交后按反馈修改本集分镜，原稿保留。完成后请重新审阅。")}</p>
          {asset && <p className="revision-next">{t("上一版参考图会保留。相关分镜和试配音会从当前制作中移除；全部参考图确认后，由你发起分镜重跑。")}</p>}
          {error && <p className="revision-error" role="alert">{t(error)}</p>}
        </div>
      </div>
      <div className="revision-footer">
        <span className="revision-shortcut">{t("⌘ / Ctrl + Enter 保存")}</span>
        <div>
          <button type="button" disabled={saving} onClick={onClose}>{t("取消")}</button>
          <button type="submit" className="revision-save" disabled={locked || !valid}>
            {saving ? t("正在提交…") : importing ? t("导入参考图片") : direction ? t("提交方向修改") : script ? t("提交剧本修改")
              : asset ? t("提交修改并生成") : t("提交分镜修改")}<span aria-hidden="true">{saving ? "◌" : "→"}</span>
          </button>
        </div>
      </div>
    </form>
  </dialog>;
}
