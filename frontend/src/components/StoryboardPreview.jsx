/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */
import React, { useEffect, useRef, useState } from "react";
import { t } from "../i18n.js";

// This is a local edit preview: resolving existing files must never enqueue production.
function Player({ api, project, episode, close }) {
  const shots = episode.shots;
  const [index, setIndex] = useState(0);
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [media, setMedia] = useState(null);
  const [error, setError] = useState("");
  const clock = useRef(0), video = useRef(null), audio = useRef(null);
  const shot = shots[index];
  const asset = project.assets.find(a => a.id === shot.asset_ids[0]);
  const variant = asset?.variants?.[shot.asset_variants?.[asset.id]];
  const image = variant?.visual_review?.status === "sampled" ? variant : asset?.reference;
  const clip = shot.clip?.file;
  const picture = clip || image?.file;
  const voice = ["native", "silence"].includes(shot.audio_source) ? null : shot.voice?.file;
  const offset = shot.narration_start || 0;
  useEffect(() => {
    const controller = new AbortController();
    setMedia(null); setError("");
    const resolve = file => file ? api.json(`/api/files/${encodeURIComponent(file)}/resolve`, undefined,
      { signal: controller.signal }).then(v => v.url) : Promise.resolve(null);
    Promise.allSettled([resolve(picture), resolve(voice)]).then(([pictureResult, voiceResult]) => {
      if (controller.signal.aborted) return;
      setMedia({ src: pictureResult.value, sound: voiceResult.value });
      if (pictureResult.status === "rejected" || voiceResult.status === "rejected")
        setError(t("部分素材暂不可播放，已保留分镜文字。"));
    });
    return () => controller.abort();
  }, [api, index, picture, voice]);
  useEffect(() => {
    if (!playing || !media) return;
    const start = performance.now() - clock.current * 1000;
    const v = video.current, a = audio.current;
    let disposed = false, startedVoice = false;
    const failed = () => {
      if (!disposed) { setPlaying(false); setError(t("媒体未能播放，请重试或切换镜头。")); }
    };
    if (v) { v.currentTime = clock.current; v.play().catch(failed); }
    const timer = setInterval(() => {
      const now = v ? v.currentTime : (performance.now() - start) / 1000;
      if (a && !startedVoice && now >= offset) {
        startedVoice = true; a.currentTime = now - offset; a.play().catch(failed);
      }
      clock.current = Math.min(shot.duration, now);
      setTime(clock.current);
      if (now >= shot.duration || v?.ended) {
        clock.current = 0; setTime(0);
        setMedia(null);
        if (index + 1 < shots.length) setIndex(index + 1);
        else { setPlaying(false); setIndex(0); if (index === 0) setMedia(media); }
      }
    }, 80);
    return () => { disposed = true; clearInterval(timer); v?.pause(); a?.pause(); };
  }, [playing, media, index, shots.length, shot.duration, offset]);
  const cue = shot.subtitle_cues?.find(c => c.start <= time && time < c.end);
  const go = i => { clock.current = 0; setTime(0); setMedia(null); setIndex(i); };
  return <div className="storyboard-preview">
    <header><b>{t("分镜粗剪预览")}</b><button onClick={close}>{t("关闭")}</button></header>
    <div className="storyboard-preview-frame">
      {media?.src ? (clip ? <video ref={video} src={media.src} playsInline muted={shot.audio_source === "silence" ||
        !!media.sound && (shot.audio_source !== "native_then_voiceover" || time >= offset)}
        onError={() => setMedia(m => ({ ...m, src: null }))} /> :
        <img src={media.src} alt={shot.visual} onError={() => setMedia(m => ({ ...m, src: null }))} />) : <p>{shot.visual}</p>}
      {(cue?.text || time >= offset && shot.narration) && <span>{cue?.text || shot.narration}</span>}
    </div>
    {media?.sound && <audio ref={audio} src={media.sound} preload="auto" />}
    <p>{t("镜头 {0}", [shot.order])} · {time.toFixed(1)} / {shot.duration}s · {shot.beat}</p>
    <div className="actions">
      <button disabled={!index} onClick={() => go(index - 1)}>{t("上一个分镜")}</button>
      <button className="primary" disabled={!media} onClick={() => { setError(""); setPlaying(v => !v); }}>
        {playing ? t("暂停") : t("播放")}</button>
      <button disabled={index + 1 >= shots.length} onClick={() => go(index + 1)}>{t("下一个分镜")}</button>
    </div>
    {error && <p role="alert">{error}</p>}
    <small>{t("按镜长播放已有片段、参考图与配音；缺少素材时显示分镜文字。")}</small>
  </div>;
}

export default function StoryboardPreview(props) {
  const [open, setOpen] = useState(false);
  return open ? <Player {...props} close={() => setOpen(false)} /> :
    <button onClick={() => setOpen(true)}>{t("分镜粗剪预览")}</button>;
}
