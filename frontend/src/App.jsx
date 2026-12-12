/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t, getLanguage, setLanguage, subscribeLanguage } from "./i18n.js";

import React, { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import useStudio from "./hooks/useStudio";
import Sidebar from "./components/Sidebar";
import Composer from "./components/Composer";
import Messages from "./components/Messages";
import ProductionResults from "./components/ProductionResults";
import { qualityMessage } from "./components/QualityRecovery";
import ProductionDock from "./components/ProductionDock";
import ProductionStop from "./components/ProductionStop";
import ShotRecovery from "./components/ShotRecovery";
import ResizableWorkspace from "./components/ResizableWorkspace";
import { currentJob } from "./productionJobs";
import { scriptWaitNotice } from "./productionProgress";
import SessionProjects from "./components/SessionProjects";

export default function App() {
  const language = useSyncExternalStore(subscribeLanguage, getLanguage);
  useEffect(() => {
    document.documentElement.lang = language === "zh" ? "zh-CN" : "en";
    document.title = t("ThinkReel · 视频创作工作室");
  }, [language]);
  const [token, setToken] = useState(() => sessionStorage.getItem("thinkreel-token") || "");
  const [tokenDraft, setTokenDraft] = useState(token);
  const [connecting, setConnecting] = useState(false);
  const [error, setError] = useState("");
  const [mobile, setMobile] = useState(false);
  const [draft, setDraft] = useState("");
  const [recovery, setRecovery] = useState(null);
  const onError = useCallback(message => setError(message), []);
  const onUnauthorized = useCallback(() => setConnecting(true), []);
  const studio = useStudio(token, onError, onUnauthorized);
  const productionJob = currentJob(studio.snapshot?.jobs);
  const scriptNotice = scriptWaitNotice(productionJob, studio.snapshot?.next);
  const hasProject = !!studio.snapshot?.project;
  const [panel, setPanel] = useState("production");
  const editDirection = useCallback(item => {
    const prompt = t("请调整当前项目的创作方向，以第 {0} 集镜头 {1} 为检查起点。先列出需要调整的参考素材和镜头、可保留的内容，以及适合先试做的镜头；现在只出方案，不提交生成。\n我希望改成：", [item.episode, item.shot.order]);
    setDraft(value => `${prompt}${value ? `\n${value}` : ""}`);
    setPanel("chat");
  }, []);
  const [unread, setUnread] = useState(false);
  const [storyboardTarget, setStoryboardTarget] = useState(null);
  useEffect(() => setRecovery(null), [studio.snapshot?.project?.id]);
  const workspace = useRef();
  const production = useRef();
  const storyboard = useRef();
  const showStoryboard = useCallback(item => {
    setPanel("production");
    setRecovery(null);
    if (item?.shot) setStoryboardTarget({ projectId: item.projectId, episode: item.episode, order: item.shot.order, request: Date.now() });
    else requestAnimationFrame(() => storyboard.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
  }, []);
  const showProduction = useCallback(() => {
    setPanel("production");
    setStoryboardTarget(null);
    setRecovery(null);
    requestAnimationFrame(() => {
      const buttons = production.current?.querySelectorAll(".continue");
      const button = buttons?.[buttons.length - 1];
      if (button) button.scrollIntoView({ behavior: "smooth", block: "center" });
      else if (production.current) production.current.scrollTop = 0;
    });
  }, []);
  const atBottom = useRef(true);
  const previousMessages = useRef(studio.messages);
  const dialog = useRef();
  const showLatest = useCallback(() => {
    const element = workspace.current;
    if (element) element.scrollTop = element.scrollHeight;
    atBottom.current = true;
    setUnread(false);
  }, []);
  useEffect(() => {
    setPanel("production");
    setStoryboardTarget(null);
    setUnread(false);
    atBottom.current = true;
    previousMessages.current = studio.messages;
    if (production.current) production.current.scrollTop = 0;
    showLatest();
  }, [studio.snapshot?.session?.id, studio.snapshot?.project?.id, showLatest]);
  useEffect(() => {
    const changed = previousMessages.current !== studio.messages;
    previousMessages.current = studio.messages;
    const hidden = hasProject && panel === "production" && window.matchMedia("(max-width: 1180px)").matches;
    if (atBottom.current && !hidden) showLatest();
    else if (changed && studio.messages.at(-1)?.role === "assistant") setUnread(true);
  }, [studio.messages, studio.progress, hasProject, panel, showLatest]);
  useEffect(() => { if (connecting) dialog.current.showModal(); else dialog.current.close(); }, [connecting]);
  return <div className="app">
    <Sidebar studio={{ ...studio, onError }} mobile={mobile} close={() => setMobile(false)}
      settings={() => { setTokenDraft(token); setConnecting(true); }} />
    <main>
      <header><div className="headtitle">
        <button className="mobilemenu" aria-label={t("打开侧栏")} onClick={() => setMobile(value => !value)}>☰</button>
        {studio.snapshot?.session?.name || t("创作对话")}<span className="hint">{t("从灵感到成片")}</span>
      </div><div className="header-controls">
        {hasProject && <ProductionStop key={studio.snapshot.project.id} projectId={studio.snapshot.project.id}
          jobs={studio.snapshot.jobs} onCancel={studio.cancelProject} onError={onError} />}
        <select className="language-select" aria-label={t("界面语言")} value={language}
          onChange={event => setLanguage(event.target.value)}>
          <option value="zh">中文</option><option value="en">English</option>
        </select>
        <div className="mode"><i className="dot" />{studio.mode === "mock" ? t("离线预演") : t("真实模型")}</div>
      </div></header>
      {hasProject && <nav className="workspace-tabs" aria-label={t("工作区")}>
        <button className={panel === "chat" ? "active" : ""} aria-pressed={panel === "chat"}
          onClick={() => { if (unread) atBottom.current = true; setPanel("chat"); }}>{t("✦ 创作对话")}{unread && <span className="reply-badge">{t("新回复")}</span>}</button>
        <button className={panel === "production" ? "active" : ""} aria-pressed={panel === "production"}
          onClick={() => setPanel("production")}>{t("▦ 制作项目")}</button>
      </nav>}
      <ResizableWorkspace hasProject={hasProject} panel={panel}>
      <section className="chat-pane" aria-label={t("创作对话")}>
      {hasProject && <div className="pane-heading"><div><span className="pane-symbol">✦</span><b>{t("创作对话")}</b></div>
        <button className="pane-jump" onClick={() => showStoryboard()}>{t("查看项目 →")}</button></div>}
      <div className="workspace" ref={workspace} onScroll={event => {
        const element = event.currentTarget;
        atBottom.current = element.scrollHeight - element.scrollTop - element.clientHeight < 120;
        if (atBottom.current && element.clientHeight > 0) setUnread(false);
      }}><div className="inner">
        {!studio.messages.length && !studio.snapshot?.project && <section className="welcome">
          <div className="spark">✦</div><h1>{t("让故事，成为画面")}</h1>
          <p>{t("发送你的灵感或长文，和 ThinkReel 一起完成视频创作")}</p>
          <div className="suggestions">{[
            [t("✎ 长文变剧本"), t("整理故事 · 设计分集"), t("请将下面的长文改编成短视频剧本：")],
            [t("◇ 打磨故事"), t("角色动机 · 叙事节奏"), t("请分析我的故事结构和叙事节奏：")],
            [t("▤ 规划分镜"), t("视觉参考 · 镜头语言"), t("请使用分镜技能规划角色、场景和视觉隐喻：")],
            [t("♫ 音频与字幕"), t("配音 · 混音 · 时间轴"), t("我想处理上传视频的音频和字幕：")],
          ].map(([title, label, prompt]) => <button key={title} onClick={() => setDraft(prompt)}>
            <b>{t(title)}</b><span>{label}</span></button>)}</div>
        </section>}
        <Messages messages={studio.messages} api={studio.api} onError={onError} />
        {(studio.progress || (studio.busy && !studio.pendingAction)) && <div className="toolstatus working-status" role="status">
          <i className="reference-spinner" aria-hidden="true" />
          {studio.progress || t("正在处理，请稍候…")}
        </div>}
        {scriptNotice && <p className="progress-wait-note" role="status">{t(scriptNotice)}</p>}
      </div></div>
      {unread && <button className="latest-reply" onClick={showLatest}>{t("↓ 查看最新回复")}</button>}
      <Composer api={studio.api} models={studio.models} skills={studio.skills} mode={studio.mode}
        projectLanguage={studio.snapshot?.project?.brief?.content_language}
        projectTitle={studio.snapshot?.project?.brief?.title}
        session={studio.snapshot?.session} send={studio.send} saveModels={studio.saveModels} busy={studio.busy} onError={onError}
        draft={draft} setDraft={setDraft} />
      </section>
      {hasProject && <section className="production-pane" aria-label={t("制作项目")}>
        <div className="pane-heading"><div><span className="pane-symbol">▦</span><b>{t("制作项目")}</b></div>
          <span>{t("查看素材 · 确认分镜 · 制作成片")}</span></div>
        <SessionProjects projects={studio.snapshot.projects} current={studio.snapshot.project.id}
          busy={studio.busy} onSwitch={studio.switchProject} />
        <div className="production-workspace" ref={production}><div className="inner">
          <ProductionResults key={studio.snapshot.project.id} snapshot={studio.snapshot}
            api={studio.api} action={studio.action} updateNarration={studio.updateNarration} models={studio.models}
            updateVoice={(projectId, number, shotId, body) => studio.recoverShot(projectId, number, shotId, "voice", body)}
            onSwitchProject={studio.switchProject} onCancelJob={studio.cancelJob} onDirection={editDirection}
            onQualityEdit={(episode, shot) => {
              setDraft(t("请优化第 {0} 集镜头 {1}：{2}。", [episode.script.number, shot.order, qualityMessage(episode, shot)]));
              setPanel("chat");
            }}
            pendingAction={studio.pendingAction} actionFeedback={studio.actionFeedback}
            busy={studio.busy} onError={onError} onRecover={setRecovery} boardRef={storyboard}
            storyboardTarget={storyboardTarget} />
        </div></div>
        {productionJob && <ProductionDock
          key={`${studio.snapshot.project.id}:${productionJob.id}`} snapshot={studio.snapshot}
          job={productionJob} api={studio.api} onError={onError} onRecover={setRecovery}
          onShowStoryboard={showStoryboard} onCancelJob={studio.cancelJob} onDirection={editDirection} />}
      </section>}</ResizableWorkspace>
      {recovery && <ShotRecovery key={recovery.key} item={recovery} studio={studio}
        close={() => setRecovery(null)} select={setRecovery} viewStoryboard={showStoryboard} viewProduction={showProduction} />}
    </main>
    {error && <div className="toast" role="alert">{t(error)}
      <button aria-label={t("关闭提示")} onClick={() => setError("")}>×</button></div>}
    <dialog ref={dialog} onCancel={() => setConnecting(false)}><h3>{t("连接设置")}</h3>
      <p>{t("填写服务访问令牌，令牌仅保存在当前浏览器会话中。")}</p>
      <input type="password" aria-label={t("访问令牌")} value={tokenDraft} onChange={e => setTokenDraft(e.target.value)} />
      <div className="actions"><button onClick={() => setConnecting(false)}>{t("取消")}</button>
        <button onClick={() => {
          sessionStorage.setItem("thinkreel-token", tokenDraft.trim());
          setToken(tokenDraft.trim());
          setConnecting(false);
          setError("");
        }}>{t("保存并连接")}</button></div>
    </dialog>
  </div>;
}
