/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import React, { useEffect, useRef, useState } from "react";
import { productionShots } from "../productionShots";
import { isActiveJob, referenceOptimizationProgress } from "../productionProgress";
import { orderedJobs, recoveryMessage } from "../productionJobs";
import { MediaPreview } from "./MediaPreview";
import VideoRemakeDialog from "./VideoRemakeDialog";

export default function ShotRecovery({ item, studio, close, select, viewStoryboard, viewProduction }) {
  const dialog = useRef(null);
  const retryKey = useRef(crypto.randomUUID());
  const submitting = useRef(false);
  const [taskId, setTaskId] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [working, setWorking] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [retryJobId, setRetryJobId] = useState(null);
  const [remaking, setRemaking] = useState(item.directionDraft ? (item.batchDraft ? "batch" : "direction") : "");
  const [referenceUrl, setReferenceUrl] = useState("");
  const [referenceKey, setReferenceKey] = useState("");
  const [optimizeConsent, setOptimizeConsent] = useState(false);
  const [resumeAfterOptimize, setResumeAfterOptimize] = useState(true);
  const [submittedOptimization, setSubmittedOptimization] = useState(null);
  const [optimizationFeedback, setOptimizationFeedback] = useState("");
  const [optimizationFailure, setOptimizationFailure] = useState("");
  const project = studio.snapshot?.project;
  const remake = project?.video_remake;
  const pendingCandidate = (remake?.comparison_clip || remake?.comparison_clips) && !remake.adopted_at;
  const items = productionShots(project);
  const history = items.filter(value => !item.scopeKeys || item.scopeKeys.includes(value.key));
  const current = items.find(value => value.key === item.key);
  const shot = current?.shot || item.shot;
  const remote = shot.remote || {};
  const active = studio.snapshot?.jobs?.some(isActiveJob);
  const queued = studio.snapshot?.jobs?.find(value => isActiveJob(value) && !value.cancel_requested
    && value.episode_numbers?.includes(item.episode) && value.payload?.shot_ids?.includes(shot.id));
  const disabled = studio.busy || !!working;
  const pending = current?.state === "pending";
  const generationBlock = current?.generationBlock;
  const canRetry = !current?.playable && ["failed", "submitting", "submitted", "succeeded"].includes(remote.status);
  const rejected = !remote.task_id && remote.status === "failed" && remote.submission_state === "rejected";
  const unknown = !remote.task_id && remote.status === "submitting";
  const missingTask = !remote.task_id && !rejected && !unknown;
  const retryJob = orderedJobs(studio.snapshot?.jobs).filter(value =>
    value.payload?.video_operation === "retry" && value.episode_numbers?.includes(item.episode)
    && value.payload?.shot_ids?.includes(shot.id) && (!retryJobId || value.id === retryJobId)).at(-1);
  const retryResult = retryJob?.events?.filter(value => value.retry_outcome).at(-1);
  const outcomeNotice = retryJob?.status === "failed" ? recoveryMessage(retryJob.error) : retryResult?.message || "";
  const interruptedJob = orderedJobs(studio.snapshot?.jobs).filter(value =>
    value.status === "failed" && ["video", "auto", "optimize"].includes(value.stage)
    && value.episode_numbers?.includes(item.episode)
    && (!value.payload?.shot_ids?.length || value.payload.shot_ids.includes(shot.id))).at(-1);
  const preflight = shot.preflight || {};
  const localIssue = preflight.status === "blocked" ? preflight.issues?.[0] : "";
  const reason = !current?.playable && (recoveryMessage(remote.error?.message)
    || (preflight.reference_block ? recoveryMessage(localIssue) : localIssue)
    || (!remote.task_id && recoveryMessage(interruptedJob?.error)));
  const rejectedReferences = preflight.reference_block ? preflight.rejected_references || []
    : remote.error?.kind === "input_image_rejected"
    ? remote.error.references?.length ? remote.error.references : remote.error.reference ? [remote.error.reference] : remote.reference_inputs || []
    : preflight.rejected_references || [];
  const referenceReplaced = ref => {
    const value = shot.reference_overrides?.[ref.key];
    return !!value && value.reference_fingerprint !== ref.fingerprint;
  };
  const rejectedReference = rejectedReferences.find(ref => ref.key === referenceKey)
    || rejectedReferences.find(ref => !referenceReplaced(ref)) || rejectedReferences[0];
  const rejectedAsset = project?.assets?.find(asset => asset.id === rejectedReference?.asset_id);
  const rejectedImage = rejectedAsset && (rejectedReference.variant_index == null
    ? rejectedAsset.reference : rejectedAsset.variants?.[rejectedReference.variant_index]);
  const replacement = shot.reference_overrides?.[rejectedReference?.key];
  const referenceBlocked = rejectedReferences.some(ref => !referenceReplaced(ref));
  const optimization = shot.reference_optimization || {};
  const restoreStyle = !!optimization.job_id && optimization.prompt_version !== 2;
  const optimizationJobs = orderedJobs(studio.snapshot?.jobs).filter(value =>
    value.payload?.video_operation === "optimize_reference"
    && value.episode_numbers?.includes(item.episode) && value.payload.shot_ids?.includes(shot.id));
  const optimizationJob = submittedOptimization
    ? optimizationJobs.find(value => value.id === submittedOptimization.id) || submittedOptimization
    : optimizationJobs.at(-1);
  const optimizing = optimizationJob && isActiveJob(optimizationJob);
  const optimizationEvent = referenceOptimizationProgress(shot, optimizationJob)
    || optimizationJob?.events?.at(-1)?.message;
  const optimizationError = optimizationJob?.status === "failed" ? recoveryMessage(optimizationJob.error) : "";
  const problemReferenceCount = rejectedReferences.filter(ref => !referenceReplaced(ref)).length;
  const canOptimizeReference = (remote.error?.kind === "input_image_rejected" || preflight.reference_block)
    && rejectedReferences.some(ref => ref.asset_id);
  const optimizeCount = canOptimizeReference ? (restoreStyle ? rejectedReferences.length : problemReferenceCount) : 0;
  const optimizeBlock = queued ? t("此镜头操作已排队，结果自动更新。")
    : disabled ? t("当前操作正在处理中，请等待完成或刷新状态后再操作。")
    : !optimizeConsent ? t("请先勾选模型费用确认项，再自动优化参考图。") : "";
  const retryBlock = generationBlock?.reason || (missingTask ? t("原任务编号缺失，请先关联已有任务。")
    : referenceBlocked ? t("请先替换被拒绝的参考图，系统不会重复提交原图。")
    : queued ? t("此镜头操作已排队，结果自动更新。")
    : disabled ? t("当前操作正在处理中，请等待完成或刷新状态后再操作。")
    : !confirmed ? t("请先勾选下方确认项，再重试此镜头。") : "");
  const choose = value => select({ ...value, scopeKeys: item.scopeKeys });
  useEffect(() => {
    if (remaking) return;
    const element = dialog.current;
    element.showModal();
    return () => element.close();
  }, [remaking]);
  async function run(operation) {
    if (submitting.current) return;
    if (!["check", "reference", "optimize-reference"].includes(operation) && generationBlock) {
      setError(generationBlock.reason);
      return;
    }
    submitting.current = true;
    setWorking(operation);
    setNotice("");
    setError("");
    if (operation === "optimize-reference") {
      setOptimizationFeedback("");
      setOptimizationFailure("");
    }
    try {
      const result = await studio.recoverShot(project.id, item.episode, shot.id, operation,
        operation === "optimize-reference" ? { AllowPaidRetry: true, ResumeVideo: resumeAfterOptimize,
          ...(restoreStyle ? { RestoreStyle: true } : {}) }
          : operation === "reference" ? { Url: referenceUrl.trim(), ReferenceKey: rejectedReference?.key }
          : operation === "retry" ? { AllowPaidRetry: true, AllowUnconfirmedRetry: unknown } : operation === "generate" ? {}
          : { TaskId: remote.task_id || taskId.trim() || null },
        operation !== "check" ? retryKey.current : undefined);
      if (operation !== "check") retryKey.current = crypto.randomUUID();
      if (operation === "optimize-reference") {
        setSubmittedOptimization(result);
        if (result.status === "failed" || result.status === "cancelled") {
          setOptimizationFailure(recoveryMessage(result.error) || t("操作未完成，请稍后重试；已完成的内容会保留。"));
          return;
        }
        setOptimizeConsent(false);
        setOptimizationFeedback(isActiveJob(result)
          ? t("已安排自动优化问题参考图，进度会自动更新，无需重复点击。")
          : t("此镜头参考图已自动优化；其他镜头与已完成产物保留"));
        return;
      }
      if (operation === "retry") setRetryJobId(result.id);
      setConfirmed(false);
      if (operation === "reference") { setReferenceUrl(""); setReferenceKey(""); }
      setNotice(operation === "reference"
        ? t("此镜头的参考图已替换，原图与已完成内容保留；请确认后重新提交此镜头。")
        : operation !== "check"
        ? operation === "retry" ? remote.task_id
          ? t("已安排检查原任务：仍在运行就继续等待，已完成就保存片段，确认失败后才重新生成。")
          : t("已安排重新提交此镜头，已完成片段保留。")
          : t("已安排第 {0} 集镜头 {1}生成，完成后会自动更新片段。", [item.episode, shot.order])
        : recoveryMessage(result.notice));
    } catch (failure) {
      const message = recoveryMessage(failure.message);
      if (operation === "optimize-reference") setOptimizationFailure(message);
      else setError(message);
    }
    finally { submitting.current = false; setWorking(""); }
  }
  const episode = project.episodes.find(value => value.script.number === item.episode);
  if (remaking) return <VideoRemakeDialog key={remaking} item={{
    episode, shot, direction: remaking !== "repeat", batch: remaking === "batch",
  }} project={project} models={studio.models} session={studio.snapshot.session} busy={studio.busy} active={active}
    close={() => item.directionDraft ? close() : setRemaking("")}
    onSubmitted={close} action={studio.action} />;
  return <dialog className="shot-recovery" ref={dialog}
    aria-labelledby="recovery-title" onCancel={event => {
      if (working) event.preventDefault(); else close();
    }}>
    <div className="recovery-head"><span className="card-type">{t("视频片段制作")}</span>
      <button aria-label={t("关闭镜头恢复")} disabled={!!working} onClick={close}>×</button></div>
    <h3 id="recovery-title">{t("第")}{item.episode}{t("集 · 镜头")}{shot.order}</h3>
    <label className="recovery-task">{t("选择镜头")}<select aria-label={t("选择镜头")} value={item.key} disabled={!!working}
        onChange={event => choose(history.find(value => value.key === event.target.value))}>
        {history.map(value => <option key={value.key} value={value.key}>{t("第")}{value.episode}{t("集 · 镜头")}{value.shot.order} · {t(value.label)}
        </option>)}
      </select>
    </label>
    <p>{shot.beat}</p>
    <div className="recovery-storyboard-status"><span>{t("分镜")}</span><b>{current?.storyboardLabel || t("分镜已生成")}</b>
      {viewStoryboard && <button disabled={!!working} onClick={() => viewStoryboard(item)}>{t("查看分镜详情")}</button>}</div>
    <div className={`recovery-reason ${current?.state || ""}`}>
      <b>{current?.playable ? t("片段已保存") : current?.label || t("提交结果未确认")}</b>
      <p>{reason
        || (remote.status === "failed" ? t("此镜头生成失败，可以重新生成此镜头。")
          : remote.status === "submitting" ? t("系统未收到提交结果，可以关联已有任务或确认重新生成此镜头。")
          : pending ? generationBlock?.reason || t("分镜已准备好，对应的视频片段尚未生成，可以开始制作视频。")
          : current?.playable ? t("关闭面板后可预览，或继续制作其他镜头。") : t("查询原任务，完成后自动保存片段。"))}</p>
      {rejectedReferences.length > 0 && <>
        <b>{t("需要更换的参考图")}</b>
        <ul>{rejectedReferences.map((ref, index) => <li key={index}>
          {ref.name || project?.assets?.find(asset => asset.id === ref.asset_id)?.name} · {ref.variant_index != null ? t("参考变体 {0}", [ref.variant_index + 1]) : t("主参考图")}
        </li>)}</ul>
      </>}
      {remote.checked_at && <p>{t("最近更新：")}{new Date(remote.checked_at).toLocaleString("zh-CN", { hour12: false })}</p>}
    </div>
    {current?.playable && <MediaPreview artifact={shot.clip} kind="video" api={studio.api}
      onError={setError} />}
    {(canOptimizeReference && (problemReferenceCount > 0 || optimization.job_id)
      || optimizing || optimizationFeedback || optimizationFailure) && <div className="reference-optimization">
      <div className="reference-optimization-head">
        <span className="card-type">{t("镜头局部优化")}</span>
        <b>{t("自动优化问题参考图")}</b>
      </div>
      {problemReferenceCount > 0 && <p>{t("将重新创作本镜头的 {0} 张问题参考图，保留原图、分镜、配音和其他片段。", [problemReferenceCount])}</p>}
      <p>{t("按项目风格重新创作；写实电影保持摄影质感和自然人物造型。Seedance 人像可使用同账号近 30 天的 Seedream 5.0 Flash 或 Pro 原始文生图产物，或可用的官方人像资产。")}</p>
      {restoreStyle && <p>{t("已有参考图使用了旧优化方案，可按当前项目风格重新优化。")}</p>}
      {working !== "optimize-reference" && (optimizing || optimizationEvent) && <p className="reference-optimization-progress" role="status">
        {optimizing && <i className="reference-spinner" aria-hidden="true" />}
        {optimizationEvent || t("正在排队自动优化参考图…")}
      </p>}
      {working !== "optimize-reference" && !optimizationFailure && optimizationError &&
        <p className="error" role="alert">{optimizationError}</p>}
      {optimizeCount > 0 && !optimizing && <>
        {active && !queued && !disabled && <p role="status">
          {t("后台正在制作。此处操作会排队执行，镜头结果自动更新。")}
        </p>}
        <label className="recovery-confirm"><input type="checkbox" checked={resumeAfterOptimize} disabled={disabled}
          onChange={event => setResumeAfterOptimize(event.target.checked)} />{t("优化后自动继续制作此镜头")}</label>
        <label className="recovery-confirm"><input type="checkbox" checked={optimizeConsent} disabled={disabled}
          onChange={event => setOptimizeConsent(event.target.checked)} />{t("同意调用文本和图片模型；继续制作时可能产生视频费用")}</label>
        {optimizeBlock && <p id="optimization-block-reason" role="status">{optimizeBlock}</p>}
        <button className="continue" disabled={!!optimizeBlock}
          aria-describedby={optimizeBlock ? "optimization-block-reason" : undefined}
          onClick={() => run("optimize-reference")}>{working === "optimize-reference"
            ? t("正在提交…") : restoreStyle ? t("按项目风格重新优化")
              : resumeAfterOptimize ? t("自动优化并继续") : t("自动优化参考图")}</button>
      </>}
      {working === "optimize-reference" && <p role="status" className="reference-optimization-progress">
        <i className="reference-spinner" aria-hidden="true" />{t("正在提交…")}</p>}
      {optimizationFeedback && !optimizationError &&
        <p className="recovery-notice" role="status">{optimizationFeedback}</p>}
      {optimizationFailure && <p className="error" role="alert">{optimizationFailure}</p>}
      <p className="muted">{t("其他可制作镜头继续处理。新图仍需供应商审核，未通过时保留原因与手动替换入口。")}</p>
    </div>}
    {rejectedReference && rejectedAsset && <div className="recovery-retry">
      {rejectedReferences.length > 1 && <label className="recovery-task">{t("需要更换的参考图")}
        <select value={rejectedReference.key} disabled={disabled || active}
          onChange={event => { setReferenceKey(event.target.value); setReferenceUrl(""); }}>
          {rejectedReferences.map(ref => <option key={ref.key} value={ref.key}>
            {ref.name || project.assets.find(asset => asset.id === ref.asset_id)?.name} · {ref.variant_index == null
              ? t("主参考图") : t("变体 {0}", [ref.variant_index + 1])}
          </option>)}
        </select>
      </label>}
      <b>{t("被拒绝的参考图")}{t("：")}{rejectedAsset.name} · {rejectedReference.variant_index == null
        ? t("主参考图") : t("变体 {0}", [rejectedReference.variant_index + 1])}</b>
      {rejectedImage && <MediaPreview artifact={rejectedImage} kind="image" api={studio.api} onError={setError} />}
      <p>{t("请选择符合当前模型要求的原创角色参考图。替换只用于此镜头，原图、分镜、配音与其他片段保留。")}</p>
      {replacement && <><b>{t("此镜头的新参考图")}</b>
        <MediaPreview artifact={replacement} kind="image" api={studio.api} onError={setError} /></>}
      {replacement?.asset_uri && <p>{t("已选择官方人像资产：")}{replacement.asset_uri}</p>}
      <p>{t("官方人像资产需在当前视频账号下可用；可填入 asset://asset-…，最终可用性由供应商验证。")}</p>
      <label className="recovery-task">{t("新参考图地址或官方人像资产")}
        <input aria-label={t("新参考图地址或官方人像资产")} type="text" value={referenceUrl} disabled={disabled || active}
          onChange={event => setReferenceUrl(event.target.value)} placeholder="https://… / asset://asset-…" /></label>
      <button disabled={disabled || active || !/^(https:\/\/|asset:\/\/asset-[A-Za-z0-9-]{1,150}$)/i.test(referenceUrl.trim())}
        onClick={() => run("reference")}>{working === "reference" ? t("正在导入…") : t("导入并替换此镜头参考图")}</button>
    </div>}
    {!pendingCandidate && (current?.playable || ["generating", "downloading"].includes(current?.state)) &&
      <div className="actions">
        <button className="continue" disabled={disabled} onClick={() => setRemaking("direction")}>
          {t("修改这一镜")}</button>
        {episode.shots.filter(value => value.clip?.file).length > 1 &&
          <button disabled={disabled} onClick={() => setRemaking("batch")}>{t("批量修改拍法")}</button>}
        {current?.playable && <button disabled={disabled || active} onClick={() => setRemaking("repeat")}>
          {t("按当前模型重做片段")}</button>}
      </div>}
    {pending && !generationBlock && <>
      {!queued && <p className="shot-list-note">{t("自动准备本镜提示词和所需配音；不会提交其他镜头。")}</p>}
      <button className="continue" disabled={disabled || !!queued || referenceBlocked} onClick={() => run("generate")}>
        {working === "generate" ? t("正在提交…") : queued ? t("已排队生成视频") : t("仅生成此镜头")}</button>
    </>}
    {pending && generationBlock && <button className="continue" disabled={disabled}
      onClick={() => generationBlock.action === "storyboard" ? viewStoryboard?.(item) : viewProduction?.()}>
      {generationBlock.action === "storyboard" ? t("查看并确认分镜") : t("返回项目完成准备")}</button>}
    {!current?.playable && !pending && <>
      {!remote.task_id && !rejected && <details><summary>{t("关联已有任务并查看进度")}</summary>
      <label className="recovery-task">{t("供应商任务编号")}<input aria-label={t("供应商任务编号")} value={remote.task_id || taskId}
          readOnly={!!remote.task_id} disabled={disabled} maxLength={150}
          placeholder={t("输入已有视频任务编号")}
          onChange={event => { setTaskId(event.target.value); setError(""); }} />
      </label>
      <button disabled={disabled || !taskId.trim()} onClick={() => run("check")}>{t("关联并查看进度")}</button>
      </details>}
      {remote.task_id && <>
      <p>{t("系统查询已有视频任务，完成后自动保存片段。")}</p>
      <button disabled={disabled || !(remote.task_id || taskId.trim())} onClick={() => run("check")}>
        {working === "check" ? t("正在查询…") : t("查看最新进度")}</button>
      </>}
      {canRetry && <div className="recovery-retry">
        <b>{t(remote.task_id ? "检查原任务后重试此镜头" : "重新提交此镜头")}</b>
        <p>{t(rejected ? "模型服务已明确拒绝提交，没有创建视频任务。请先处理上述原因，再重试此镜头。"
          : unknown ? "没有收到原提交结果，也没有任务编号。可先关联已有任务；直接重新提交可能产生重复任务和重复计费。"
          : "系统先查询原任务：仍在运行就继续等待，已完成就保存片段，确认失败后才重新生成。查询未成功时保留原任务。")}</p>
        <label className="recovery-confirm"><input type="checkbox" checked={confirmed} disabled={disabled}
          onChange={event => setConfirmed(event.target.checked)} />{t(unknown
            ? "我已核实原提交情况，同意仅重新提交此镜头，并接受可能重复计费的风险"
            : rejected ? "我已处理失败原因，同意重新提交此镜头，可能产生模型费用"
            : "同意原任务确认失败后，仅重试此镜头，可能再次计费")}</label>
        {retryBlock && <p id="retry-block-reason" role="status">{retryBlock}</p>}
        <button className="continue" aria-describedby={retryBlock ? "retry-block-reason" : undefined}
          disabled={!!retryBlock} onClick={() => run("retry")}>
          {working === "retry" ? t("正在提交…") : queued ? t("镜头操作已排队")
            : t(remote.task_id ? "检查并重试此镜头" : "确认并重新提交此镜头")}</button>
      </div>}
    </>}
    {queued && <p role="status">{queued.status === "running" ? t("正在处理此镜头，结果自动更新。") : t("此镜头操作已排队，结果自动更新。")}</p>}
    {active && !queued && !notice && !canOptimizeReference &&
      <p>{t("后台正在制作。此处操作会排队执行，镜头结果自动更新。")}</p>}
    {(outcomeNotice || notice) && <p className="recovery-notice" role="status">{notice || outcomeNotice}</p>}
    {error && <p className="error" role="alert">{t(error)}</p>}
    <div className="actions">
      {history.filter(value => value.key !== item.key && ["failed", "checking"].includes(value.state))
        .slice(0, 1).map(value => <button key={value.key} disabled={disabled}
          onClick={() => choose(value)}>{t("处理下一个问题镜头")}</button>)}
      <button disabled={!!working} onClick={close}>{notice ? t("完成，返回制作") : t("返回制作")}</button>
    </div>
  </dialog>;
}
