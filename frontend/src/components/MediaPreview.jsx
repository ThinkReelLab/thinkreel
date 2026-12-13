/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { downloadFile } from "../api/client";

function ImagePreview({ url, name, onError }) {
  const dialog = useRef(null);
  const trigger = useRef(null);
  const [open, setOpen] = useState(false);
  const close = () => dialog.current.close();
  return <>
    <button ref={trigger} type="button" className="image-preview-trigger" aria-haspopup="dialog"
      aria-label={t("放大查看：{0}", [name])} onClick={() => {
        dialog.current.showModal();
        setOpen(true);
      }}>
      <img src={url} alt={name} onError={onError} />
      <span className="image-preview-affordance" aria-hidden="true">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
          <path d="M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4" />
        </svg>
        {t("放大查看")}
      </span>
    </button>
    {createPortal(<dialog ref={dialog} className="image-lightbox" aria-label={t("图片大图预览")}
      onClick={event => { if (event.target === event.currentTarget) close(); }}
      onClose={() => {
        setOpen(false);
        trigger.current?.focus({ preventScroll: true });
      }}>
      <button type="button" className="image-lightbox-close" autoFocus onClick={close}>
        <span aria-hidden="true">×</span>{t("关闭大图")}
      </button>
      {open && <img src={url} alt={name} onClick={close} onError={onError} />}
    </dialog>, document.body)}
  </>;
}

export function MediaPreview({ artifact, api, kind, name, onError }) {
  const file = typeof artifact === "string" ? artifact : artifact?.file || artifact?.filename;
  const [source, setSource] = useState(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [downloading, setDownloading] = useState(false);
  const media = useRef(null);
  const position = useRef(0);
  useEffect(() => {
    if (!file) return;
    const controller = new AbortController();
    let timer;
    async function resolve() {
      try {
        const result = await api.json(`/api/files/${encodeURIComponent(file)}/resolve`, undefined,
          { signal: controller.signal });
        if (!controller.signal.aborted) {
          position.current = media.current?.currentTime || 0;
          setSource(result);
          setError("");
          timer = setTimeout(resolve, Math.max(1000, result.expires_at * 1000 - Date.now() - 60000));
        }
      } catch (err) {
        if (!controller.signal.aborted) setError(err.message);
      }
    }
    setSource(null);
    setError("");
    resolve();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [file, api, attempt]);
  if (!file) return null;
  const type = kind || (source?.mime?.startsWith("image/") ? "image"
    : source?.mime?.startsWith("video/") ? "video" : source?.mime?.startsWith("audio/") ? "audio" : "file");
  function failed() { setError(t("素材加载失败，点击重试可刷新访问地址")); }
  function loaded() {
    if (media.current && position.current) media.current.currentTime = position.current;
  }
  return <div className="media-preview">
    {error ? <div className="error">{t(error)} <button type="button" onClick={() => setAttempt(n => n + 1)}>{t("重试预览")}</button></div>
      : !source ? <span className="muted working-status" role="status">
        <i className="reference-spinner" aria-hidden="true" />{t("正在读取素材…")}</span>
      : type === "image" ? <ImagePreview key={file} url={source.url}
        name={name || artifact?.name || t("制作素材")} onError={failed} />
      : type === "video" ? <video ref={media} src={source.url} controls preload="metadata"
        onError={failed} onLoadedMetadata={loaded} />
      : type === "audio" ? <audio ref={media} src={source.url} controls preload="metadata"
        onError={failed} onLoadedMetadata={loaded} /> : <span className="muted">{artifact?.name || file}</span>}
    <button type="button" className="download" disabled={downloading} onClick={async () => {
      setDownloading(true);
      try { await downloadFile(api, file); }
      catch (err) { onError(err.message); }
      finally { setDownloading(false); }
    }}>
      {downloading ? t("正在下载…") : t("下载{0}", [t(type === "video" ? "视频" : type === "audio" ? "音频" : type === "image" ? "图片" : "文件")])}
    </button>
  </div>;
}
