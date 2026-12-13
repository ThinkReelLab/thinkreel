/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { reconnectEvents, createClient } from "../api/client";
import { actionText } from "../productionActions";
import { referenceImageResult } from "../imageProgress";
import { SessionState } from "../sessionState";
import { SessionPreferences } from "../api/sessionPreferences";
import { createJobCancellation } from "../api/jobCancellation";

const toolLabels = { task: "正在委托制作专家", read_file: "正在读取制作技能",
  create_project: "正在创建制作项目", submit_production: "正在提交制作任务",
  revise_script: "正在提交剧本修改",
  edit_production: "正在提交指定环节的修改",
  edit_episode_output: "正在处理成片声音与字幕",
  inspect_project: "正在检查进度", remember_preference: "正在保存创作偏好",
  recall_memory: "正在检索创作偏好", postprocess_media: "正在处理音视频",
  internet_search: "正在搜索资料", read_production_notes: "正在读取创作记录",
  save_production_note: "正在保存创作方案", production_guidance: "正在整理创作要求" };

export default function useStudio(token, onError, onUnauthorized) {
  const api = useMemo(() => createClient(token, onUnauthorized), [token, onUnauthorized]);
  const jobCancellation = useMemo(() => createJobCancellation(api), [api]);
  const [catalog, setCatalog] = useState({ models: [], mode: "mock" });
  const [skills, setSkills] = useState([]);
  const [sessions, setSessions] = useState([]);
  const [snapshot, setSnapshot] = useState(null);
  const [messages, setMessages] = useState([]);
  const [current, setCurrent] = useState(null);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState("");
  const [pendingAction, setPendingAction] = useState(null);
  const [actionFeedback, setActionFeedback] = useState(null);
  const currentRef = useRef(null);
  const busyRef = useRef(false);
  const epoch = useRef(0);
  const subscription = useRef(null);
  const uncertainActions = useRef(new Map());
  const sessionState = useMemo(() => new SessionState(), [api]);
  const scope = useRef(sessionState);
  scope.current = sessionState;
  const modelPreferences = useMemo(() => new SessionPreferences(async (id, changes) => {
    const session = await api.json(`/api/sessions/${encodeURIComponent(id)}/models`, changes,
      { signal: AbortSignal.timeout(10000) });
    if (scope.current !== sessionState || sessionState.deleted.has(id)) return;
    const newest = sessionState.merge(session);
    setSessions(values => values.map(value => value.id === id ? newest : value));
    if (currentRef.current === id) setSnapshot(value => value ? { ...value, session: newest } : value);
    if (currentRef.current === id && newest.project_id) {
      try {
        const data = await api.json(`/api/sessions/${encodeURIComponent(id)}`);
        if (currentRef.current === id && scope.current === sessionState)
          setSnapshot(sessionState.snapshot(jobCancellation.reconcile(data)));
      } catch (error) {
        // The preference write has succeeded; a failed refresh must not block future submissions.
        if (currentRef.current === id && scope.current === sessionState) onError(error.message);
      }
    }
    return newest;
  }), [api, sessionState, jobCancellation, onError]);
  const saveModels = useCallback((id, choices) => modelPreferences.save(id, choices), [modelPreferences]);
  const listSessions = useCallback(async () => {
    const history = await api.json("/api/sessions/list");
    if (scope.current === sessionState) setSessions(sessionState.list(history));
  }, [api, sessionState]);
  const applySnapshot = useCallback(data => {
    // #region debug-point A:snapshot-input
    if (typeof window !== "undefined" && new URLSearchParams(window.location.search).has("debugStoryboard")) fetch("http://127.0.0.1:7777/event", { method: "POST", body: JSON.stringify({ sessionId: "storyboard-confirmation-block", runId: new URLSearchParams(window.location.search).get("debugRun") || "pre-fix", hypothesisId: "A", location: "useStudio:applySnapshot", msg: "[DEBUG] snapshot input", data: { statuses: Object.values(data.storyboard_checks || {}).map(check => check.status) } }) }).catch(() => {});
    // #endregion
    if (scope.current === sessionState) setSnapshot(sessionState.snapshot(jobCancellation.reconcile(data)));
  }, [sessionState, jobCancellation]);
  const apply = useCallback(data => {
    if (scope.current !== sessionState) return;
    applySnapshot(data);
    if (data.messages) setMessages(previous =>
      JSON.stringify(previous) === JSON.stringify(data.messages) ? previous : data.messages);
  }, [applySnapshot, sessionState]);
  useEffect(() => {
    if (!actionFeedback || pendingAction || actionFeedback.jobId) return;
    const timer = setTimeout(() => setActionFeedback(null), 4500);
    return () => clearTimeout(timer);
  }, [actionFeedback, pendingAction]);
  useEffect(() => {
    if (!actionFeedback?.jobId) return;
    const job = snapshot?.jobs?.find(item => item.id === actionFeedback.jobId);
    if (!job || ["queued", "running"].includes(job.status)) return;
    const assetRevision = actionFeedback.action === "asset";
    const reference = assetRevision && snapshot?.project?.assets?.find(item => item.id === actionFeedback.target)?.reference;
    const result = reference ? referenceImageResult(reference, job) : null;
    setActionFeedback({ saving: false, failed: job.status !== "succeeded" || result?.state === "needs_changes", text: assetRevision
      ? job.status === "succeeded" ? (result && result.state !== "ready" ? result.label : t("新版参考图片已生成，请预览并确认"))
        : job.status === "cancelled" ? t("参考图片生成已取消，请查看素材卡片")
          : t("新版参考图片生成失败，请查看素材卡片中的提示")
      : job.status === "succeeded"
      ? t("第 {0} 集分镜已自动修复并确认，可继续制作", [actionFeedback.target])
      : job.status === "cancelled" ? t("自动修复已取消，原分镜已保留")
        : t("自动修复未通过，原分镜已保留，请查看任务提示") });
  }, [snapshot?.jobs, snapshot?.project?.assets, actionFeedback]);
  const detach = useCallback(() => {
    subscription.current?.abort();
    subscription.current = null;
    busyRef.current = false;
    setBusy(false);
    setProgress("");
  }, []);
  const consume = useCallback(async (id, messageId, path, body, initialText, version, controller) => {
    let text = initialText, success = false;
    const activeTools = new Map();
    const valid = () => epoch.current === version && !controller.signal.aborted;
    await reconnectEvents(api, path, body, (event, nextIndex) => {
      if (!valid()) return;
      if (event.type === "TEXT_MESSAGE_CONTENT") {
        if (!activeTools.size) setProgress("");
        text += event.delta;
        setMessages(values => values.map(value => value.id === messageId ? {
          ...value, text, content: { ...value.content, response_content: text }, next_index: nextIndex,
        } : value));
      } else if (event.type === "TOOL_CALL_START") {
        const label = toolLabels[event.toolCallName] || t("ThinkReel 正在制作");
        activeTools.set(event.toolCallId, label);
        setProgress(label);
      } else if (event.type === "TOOL_CALL_RESULT") {
        activeTools.delete(event.toolCallId);
        setProgress(activeTools.size ? [...activeTools.values()].at(-1) : t("正在整理结果"));
      } else if (event.type === "RUN_STARTED") {
        setProgress(t("正在分析创作需求"));
      } else if (event.type === "STATE_SNAPSHOT") {
        applySnapshot(event.external);
      } else if (event.type === "RUN_ERROR") {
        // 回合错误属于这条回答；顶部通知只用于请求/连接等界面错误。
        // Turn errors belong to that response; top notifications cover UI errors such as requests or
        // connections only.
        text = event.message;
        setProgress("");
        setMessages(values => values.map(value => value.id === messageId ? {
          ...value, text, content: { ...value.content, response_content: text },
          stream_error: text, stream_status: "failed", next_index: nextIndex,
        } : value));
      } else if (event.type === "RUN_FINISHED") {
        success = true;
        activeTools.clear();
        setProgress("");
      }
    }, {
      signal: controller.signal,
      onReconnect: attempt => { if (valid()) setProgress(t("连接中断，正在续接（{0}/5）", [attempt])); },
      isComplete: async cursor => {
        const status = await api.json(`/api/sessions/${id}/chat/status`, { MessageId: messageId },
          { signal: controller.signal });
        return status.status !== "running" && status.next_index === cursor;
      },
    });
    if (!valid()) return false;
    const data = await api.json(`/api/sessions/${id}`, undefined, { signal: controller.signal });
    if (!valid()) return false;
    apply(data);
    await listSessions();
    return success;
  }, [api, apply, applySnapshot, listSessions]);
  const restore = useCallback((id, data, version) => {
    if (version !== epoch.current) return;
    apply(data);
    const active = data.active_streams?.[0];
    if (!active) return;
    const controller = new AbortController();
    subscription.current = controller;
    busyRef.current = true;
    setBusy(true);
    setProgress(t("正在续接回答"));
    const message = data.messages.find(value => value.id === active.message_id);
    consume(id, active.message_id, `/api/sessions/${id}/chat/resume`,
      { MessageId: active.message_id, FromIndex: active.next_index },
      message?.content?.response_content || "", version, controller)
      .catch(error => {
        if (version === epoch.current && !controller.signal.aborted) onError(error.message);
      }).finally(() => {
        if (version === epoch.current && subscription.current === controller) detach();
      });
  }, [apply, consume, detach, onError]);
  const open = useCallback(async id => {
    if (sessionState.deleting.has(id) || sessionState.deleted.has(id)) return;
    // 界面确认的写操作完成前仍禁止切换；流式订阅可随时切换。
    // Block switching until confirmed UI writes finish; streaming subscriptions can switch at any
    // time.
    if (busyRef.current && !subscription.current) return;
    detach();
    setPendingAction(null);
    setActionFeedback(null);
    const version = ++epoch.current;
    const controller = new AbortController();
    subscription.current = controller;
    busyRef.current = true;
    setBusy(true);
    setProgress(t("正在读取对话…"));
    try {
      await modelPreferences.flush(currentRef.current, { requireSaved: false });
      if (version !== epoch.current || controller.signal.aborted) return;
      const data = await api.json(`/api/sessions/${id}`, undefined, { signal: controller.signal });
      if (version !== epoch.current || controller.signal.aborted || sessionState.deleted.has(id)) return;
      currentRef.current = id;
      setCurrent(id);
      sessionStorage.setItem("thinkreel-session", id);
      onError("");
      restore(id, data, version);
    } catch (error) {
      if (version === epoch.current && !controller.signal.aborted) throw error;
    } finally {
      if (version === epoch.current && subscription.current === controller) detach();
    }
  }, [api, detach, restore, onError, sessionState, modelPreferences]);
  const newChat = useCallback(async () => {
    if (busyRef.current && !subscription.current) return;
    const version = ++epoch.current;
    detach();
    await modelPreferences.flush(currentRef.current, { requireSaved: false });
    if (version !== epoch.current) return;
    currentRef.current = null;
    setCurrent(null);
    setSnapshot(null);
    setMessages([]);
    setPendingAction(null);
    setActionFeedback(null);
    sessionStorage.removeItem("thinkreel-session");
  }, [detach, modelPreferences]);
  const deleteSession = useCallback(async id => {
    if (sessionState.deleting.has(id)) return sessionState.deleting.get(id);
    if (sessionState.deleted.has(id)) return;
    if (busyRef.current && !subscription.current) throw new Error(t("请等待当前操作完成后再删除。"));
    const request = (async () => {
      try {
        await modelPreferences.flush(id, { requireSaved: false });
        await api.json(`/api/sessions/${encodeURIComponent(id)}/delete`);
        if (scope.current !== sessionState) return;
        sessionState.deleted.add(id);
        sessionState.metadata.delete(id);
        setSessions(values => values.filter(session => session.id !== id));
        if (currentRef.current === id) {
          // 删除确认期间可有读请求在途，重置版本会让它们的结果失效。
          // Reads may be in flight during deletion confirmation; resetting the version invalidates their
          // results.
          ++epoch.current;
          detach();
          currentRef.current = null;
          setCurrent(null);
          setSnapshot(null);
          setMessages([]);
          setPendingAction(null);
          setActionFeedback(null);
        }
        if (sessionStorage.getItem("thinkreel-session") === id) sessionStorage.removeItem("thinkreel-session");
        onError("");
      } finally { sessionState.deleting.delete(id); }
    })();
    sessionState.deleting.set(id, request);
    return request;
  }, [api, detach, onError, sessionState, modelPreferences]);
  const updateSession = useCallback(async (id, changes) => {
    const session = await api.json(`/api/sessions/${encodeURIComponent(id)}/update`, changes);
    if (scope.current !== sessionState || sessionState.deleted.has(id)) return;
    const newest = sessionState.merge(session);
    setSessions(values => values.map(value => value.id === id ? newest : value));
    if (currentRef.current === id) setSnapshot(value => value ? { ...value, session: newest } : value);
    return newest;
  }, [api, sessionState]);
  useEffect(() => {
    let cancelled = false;
    scope.current = sessionState;
    currentRef.current = null;
    busyRef.current = false;
    setCurrent(null);
    setSessions([]);
    setSnapshot(null);
    setMessages([]);
    setPendingAction(null);
    setActionFeedback(null);
    setBusy(false);
    setProgress("");
    async function init() {
      try {
        const info = await api.json("/api/models");
        const availableSkills = await api.json("/api/skills");
        const history = await api.json("/api/sessions/list");
        if (cancelled) return;
        setCatalog(info);
        setSkills(availableSkills);
        setSessions(sessionState.list(history));
        const id = sessionStorage.getItem("thinkreel-session");
        if (id && history.some(session => session.id === id)) await open(id);
      } catch (error) { if (!cancelled) onError(error.message); }
    }
    init();
    return () => {
      cancelled = true;
      if (scope.current === sessionState) scope.current = null;
      ++epoch.current;
      subscription.current?.abort();
      subscription.current = null;
      busyRef.current = false;
    };
  }, [api, open, onError, sessionState]);
  useEffect(() => {
    const controller = new AbortController();
    let fetching = false;
    const timer = setInterval(async () => {
      // 聊天订阅期间也刷新后台制作；确认写操作期间仍避免读到过渡状态。
      // Refresh background production during chat subscriptions while avoiding transitional reads during
      // confirmed writes.
      if (!currentRef.current || (busyRef.current && !subscription.current) || fetching) return;
      const id = currentRef.current, version = epoch.current;
      fetching = true;
      try {
        const data = await api.json(`/api/sessions/${id}`, undefined, { signal: controller.signal });
        if (!controller.signal.aborted && epoch.current === version) {
          if (busyRef.current && subscription.current) applySnapshot(data);
          else if (!busyRef.current) restore(id, data, version);
        }
      } catch (error) {
        if (!controller.signal.aborted && epoch.current === version && !sessionState.deleted.has(id)) onError(error.message);
      }
      finally { fetching = false; }
    }, 3000);
    return () => { controller.abort(); clearInterval(timer); };
  }, [api, restore, applySnapshot, onError, sessionState]);
  const send = useCallback(async (body, attachments) => {
    if (busyRef.current) return false;
    const version = ++epoch.current;
    const controller = new AbortController();
    subscription.current = controller;
    busyRef.current = true;
    setBusy(true);
    setProgress(t("正在提交创作消息…"));
    onError("");
    try {
      let id = currentRef.current;
      await modelPreferences.flush(id);
      if (version !== epoch.current || controller.signal.aborted) return false;
      if (!id) {
        const session = await api.json("/api/sessions", { Model: body.Model }, { signal: controller.signal });
        if (version !== epoch.current) return false;
        id = session.id;
        currentRef.current = id;
        setCurrent(id);
        sessionStorage.setItem("thinkreel-session", id);
        await modelPreferences.save(id, { Model: body.Model, ModelOverrides: body.ModelOverrides || {} });
        if (version !== epoch.current || controller.signal.aborted) return false;
      }
      const messageId = body.MessageId || crypto.randomUUID();
      setMessages(values => [...values, { id: body.RequestId, role: "user", text: body.Message, attachments },
        { id: messageId, message_id: messageId, role: "assistant", text: "", stream_status: "running" }]);
      return await consume(id, messageId, `/api/sessions/${id}/chat`, { ...body, MessageId: messageId },
        "", version, controller);
    } catch (error) {
      if (version !== epoch.current || controller.signal.aborted) return false;
      onError(error.message);
      if (currentRef.current) {
        try {
          const data = await api.json(`/api/sessions/${currentRef.current}`);
          if (version === epoch.current) apply(data);
        } catch {
          // 保留已显示的回答，点击会话可重新续接。
          // Retain displayed replies; selecting the session can resume the stream.
        }
      }
      return false;
    } finally {
      if (version === epoch.current && subscription.current === controller) detach();
    }
  }, [api, apply, consume, detach, onError, modelPreferences]);
  const action = useCallback(async (Action, TargetId = "", Approved = true, Feedback = "", EpisodeNumbers = [], options = {}) => {
    if (busyRef.current || !currentRef.current) return { ok: false, error: t("请等待当前操作完成后再保存。") };
    busyRef.current = true;
    ++epoch.current;
    setBusy(true);
    onError("");
    setPendingAction({ action: Action, target: TargetId, approved: Approved, episodeNumbers: EpisodeNumbers });
    setActionFeedback({ text: actionText(Action, TargetId, Approved, snapshot?.project, true), saving: true });
    const signature = JSON.stringify([currentRef.current, Action, TargetId, Approved, Feedback, EpisodeNumbers, options]);
    const requestId = uncertainActions.current.get(signature) || crypto.randomUUID();
    uncertainActions.current.set(signature, requestId);
    try {
      const id = currentRef.current;
      await modelPreferences.flush(id);
      const result = await api.json(`/api/sessions/${id}/actions`, {
        Action, TargetId, Approved, Feedback, EpisodeNumbers, ...options, RequestId: requestId,
      });
      uncertainActions.current.delete(signature);
      apply(result);
      const repairJobId = (Action === "storyboard" && Approved) || (Action === "asset" && !Approved)
        ? result.action_notice?.job_id : null;
      setActionFeedback({ text: result.action_notice?.text
        || actionText(Action, TargetId, Approved, snapshot?.project),
        saving: !!repairJobId, jobId: repairJobId, target: TargetId, action: Action });
      await listSessions().catch(() => {});
      return { ok: true };
    } catch (error) {
      if (error.status) uncertainActions.current.delete(signature);
      setActionFeedback(null);
      onError(error.message);
      return { ok: false, error: error.message };
    }
    finally { busyRef.current = false; setBusy(false); setPendingAction(null); }
  }, [api, apply, listSessions, onError, snapshot?.project, modelPreferences]);
  const updateNarration = useCallback(async (projectId, number, shotId, narration) => {
    if (busyRef.current || !currentRef.current) return { ok: false, error: t("请等待当前操作完成") };
    busyRef.current = true;
    ++epoch.current;
    setBusy(true);
    setPendingAction({ action: "narration", target: shotId, episodeNumbers: [number] });
    onError("");
    try {
      const id = currentRef.current;
      await api.json(`/api/projects/${projectId}/episodes/${number}/shots/${shotId}/narration`,
        { Narration: narration });
      apply(await api.json(`/api/sessions/${id}`));
      return { ok: true };
    } catch (error) {
      onError(error.message);
      return { ok: false, error: error.message };
    }
    finally { busyRef.current = false; setBusy(false); setPendingAction(null); }
  }, [api, apply, onError]);
  const recoverShot = useCallback(async (projectId, number, shotId, operation, body, key) => {
    if (busyRef.current || !currentRef.current) throw new Error(t("请等待当前操作完成"));
    busyRef.current = true;
    const version = ++epoch.current;
    setBusy(true);
    const id = currentRef.current;
    try {
      await modelPreferences.flush(id);
      const path = `/api/projects/${encodeURIComponent(projectId)}/episodes/${number}/shots/${encodeURIComponent(shotId)}/${operation}`;
      const result = await api.json(path, body, key ? { headers: { "Idempotency-Key": key } } : {});
      const data = await api.json(`/api/sessions/${id}`);
      if (epoch.current === version) apply(data);
      return result;
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }, [api, apply, modelPreferences]);
  const switchProject = useCallback(async projectId => {
    if (busyRef.current || !currentRef.current || projectId === snapshot?.project?.id) return;
    const id = currentRef.current, version = ++epoch.current;
    busyRef.current = true;
    setBusy(true);
    setProgress(t("正在切换项目…"));
    setActionFeedback(null);
    onError("");
    try {
      await modelPreferences.flush(id, { requireSaved: false });
      const data = await api.json(`/api/sessions/${id}/projects/switch`, { ProjectId: projectId });
      if (version !== epoch.current || currentRef.current !== id) return;
      applySnapshot(data);
      await listSessions();
    } catch (error) {
      if (version === epoch.current) onError(error.message);
    } finally {
      if (version === epoch.current) {
        busyRef.current = false;
        setBusy(false);
        setProgress("");
      }
    }
  }, [api, applySnapshot, listSessions, onError, snapshot?.project?.id, modelPreferences]);
  const refreshCancelledJobs = useCallback(() => {
    if (scope.current === sessionState) setSnapshot(value => jobCancellation.reconcile(value));
  }, [jobCancellation, sessionState]);
  const cancelJob = useCallback(async jobId => {
    await jobCancellation.cancel(jobId);
    refreshCancelledJobs();
  }, [jobCancellation, refreshCancelledJobs]);
  const cancelProject = useCallback(async projectId => {
    await jobCancellation.cancelProject(projectId);
    refreshCancelledJobs();
  }, [jobCancellation, refreshCancelledJobs]);
  return { api, ...catalog, skills, sessions, snapshot, messages, current, busy, progress, open, newChat, send, cancelJob, cancelProject,
    action, updateNarration, recoverShot, switchProject, pendingAction, actionFeedback, deleteSession, updateSession, saveModels };
}
