/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "../i18n.js";

import React, { useRef, useState } from "react";
import { MediaPreview } from "./MediaPreview";
import ProductionProgress from "./ProductionProgress";
import ProductionActivity from "./ProductionActivity";
import ProductionShots from "./ProductionShots";
import ProductionJobHistory from "./ProductionJobHistory";
import RevisionDialog from "./RevisionDialog";
import NarrationDialog from "./NarrationDialog";
import VideoRemakeDialog from "./VideoRemakeDialog";
import EditingDialog from "./EditingDialog";
import StoryboardBoard from "./StoryboardBoard";
import QualityRecovery from "./QualityRecovery";
import ReferenceProgress from "./ReferenceProgress";
import { canRepairReference, imageProgress, referenceRevisionProgress } from "../imageProgress";
import { isActiveJob } from "../productionProgress";
import { failureSummary, orderedJobs } from "../productionJobs";
import { productionShots } from "../productionShots";
import { scriptPreview } from "../scriptPreview";
import { imageRecovery } from "../imageRecovery";
import { stageActivity } from "../stageActivity";
import StageNotice from "./StageNotice";
import { budgetTotals } from "../budget";
import SessionProjects from "./SessionProjects";
import EpisodeOutput from "./EpisodeOutput";
import VoiceDialog from "./VoiceDialog";
import ProductionStop from "./ProductionStop";

export default function ProductionResults({ snapshot, api, action, updateNarration, pendingAction,
  actionFeedback, busy, onError, onRecover, boardRef, storyboardTarget, onQualityEdit, onDirection, models = [],
  onSwitchProject, updateVoice, onCancelJob }) {
  const [voiceEditor, setVoiceEditor] = useState(null);
  const [excluded, setExcluded] = useState([]);
  const [revision, setRevision] = useState(null);
  const [narrationEditor, setNarrationEditor] = useState(null);
  const [remake, setRemake] = useState(null);
  const [editing, setEditing] = useState(null);
  const [revisionDrafts, setRevisionDrafts] = useState({});
  const [variantBriefs, setVariantBriefs] = useState({});
  const [variantShots, setVariantShots] = useState({});
  const [textRetryConsent, setTextRetryConsent] = useState({});
  const pendingReferenceRef = useRef(null);
  const project = snapshot?.project;
  if (!project) return null;
  const { assets = [], episodes = [] } = project;
  const currentAppearance = asset => {
    if (asset.preparation?.appearance_override) return asset.preparation.appearance_override;
    const reference = asset.reference;
    if (reference?.status !== "ready" || reference.imported) return "";
    const contract = reference.reference_contract;
    const frame = contract?.frame;
    const legacy = contract?.revision_feedback || reference.revision_feedback;
    return frame?.appearance_revision ?? (legacy ? [legacy, frame?.subject].filter(Boolean).join("；") : "");
  };
  const visualRevisions = assets.map(asset => [asset, currentAppearance(asset)]).filter(([, text]) => text);
  const scriptOnly = !!project.selected_script && !assets.length &&
    episodes.every(episode => !(episode.shots || []).length &&
      !(episode.output_history || []).length &&
      !Object.keys(episode.output || {}).length && !Object.keys(episode.storyboard_draft || {}).length);
  const costs = budgetTotals(project);
  const estimate = snapshot.production_estimate;
  const jobs = orderedJobs(snapshot.jobs);
  const scripts = scriptPreview(project, jobs);
  const activeJobs = jobs.filter(isActiveJob);
  const active = !!activeJobs.length;
  const hasPendingCandidate = (project.video_remake?.comparison_clip || project.video_remake?.comparison_clips)
    && !project.video_remake.adopted_at;
  const pendingCandidate = number => hasPendingCandidate && project.video_remake.episode_numbers?.includes(number);
  const openScriptRevision = (candidate) => {
    const type = scripts.options ? "script_options" : "script";
    const target = candidate?.id || "";
    const key = `${project.id}:${type}:${target}`;
    setRevision({ type, target, key, name: candidate?.title || t("全部方向初稿"),
      description: candidate?.rationale || scripts.candidates.map(c => c.title).join(" · "),
      episodeNumbers: candidate?.episodes.map(e => e.number) });
    setRevisionDrafts(values => ({ ...values, [key]: values[key] ?? "" }));
  };
  const textRecoveries = snapshot.text_recoveries || [];
  const selectedTextBlocked = textRecoveries.some(value =>
    value.requires_paid_retry && !excluded.includes(value.episode_number));
  const videoStarted = episodes.some(episode => (episode.shots || []).some(shot =>
    [shot.remote, shot.clip].some(artifact => artifact && Object.keys(artifact).length > 0)));
  const storyboardStage = ["variants", "storyboard"].includes(snapshot.next?.[0]);
  const castRefresh = snapshot.next?.[0] === "references"
    && snapshot.next?.[1] === "角色原图已更新或群像待复核，请先处理受影响的群像";
  const readyAssets = assets.filter(asset => !asset.approved && asset.reference?.status === "ready");
  const castNeedsReview = asset => asset.cast?.length && !asset.reference?.mock
    && (snapshot.cast_reference_states?.[asset.id]
      ? snapshot.cast_reference_states[asset.id] !== "current"
      : asset.reference?.visual_review?.status !== "sampled");
  const batchAssets = readyAssets.filter(asset => asset.reference.visual_review?.status !== "review"
    && !castNeedsReview(asset));
  const pendingAssets = assets.filter(asset => !asset.approved || castNeedsReview(asset));
  const reviewReferences = !active && !videoStarted && project.selected_script
    && !snapshot.next?.[0] && readyAssets.length > 0;
  const problems = productionShots(project)
    .filter(item => !excluded.includes(item.episode) && ["failed", "checking"].includes(item.state));
  const blocked = !active && problems.length > 0;
  const independentVideoWork = blocked && !problems.some(item => item.state === "checking")
    && productionShots(project).some(item => !excluded.includes(item.episode)
      && (["generating", "downloading"].includes(item.state)
        || item.state === "pending" && !item.generationBlock && item.shot.preflight?.status !== "blocked"));
  const plannedShots = project.brief.episode_seconds / project.brief.shot_seconds;
  const pendingStoryboards = episodes.filter(episode => episode.shots.length !== plannedShots);
  const variantsOnly = snapshot.next?.[0] === "variants" && !pendingStoryboards.length;
  const selectableEpisodes = storyboardStage && !variantsOnly ? pendingStoryboards : episodes;
  const preview = (artifact, kind, name) => <MediaPreview artifact={artifact} kind={kind} name={name} api={api} onError={onError} />;
  const openRevision = (type, target, suggested = "") => {
    const asset = type === "asset" ? assets.find(value => value.id === target) : null;
    const episode = type === "storyboard" ? episodes.find(value => String(value.script.number) === target) : null;
    const key = `${type}:${target}`;
    const contract = asset?.reference?.reference_contract;
    const frame = asset?.reference?.status === "ready" ? contract?.frame : null;
    const applied = frame && ["subject", "setting", "state", "composition", "lighting", "style"]
      .filter(field => !contract.omitted_optional_fields?.includes(field))
      .map(field => frame[field]).filter(Boolean).join("\n");
    setRevision({
      type, target, key, name: asset?.name || t("第 {0} 集 · {1}", [target, episode?.script.title || "分镜"]),
      description: (asset && currentAppearance(asset)) || asset?.description || episode?.script.synopsis,
      reference: asset?.reference, invariants: frame ? frame.must_keep.join("\n") : asset?.invariants,
      visualPrompt: applied || asset?.visual_prompt,
      recovery: asset ? imageRecovery(asset) : null,
    });
    const unapplied = !contract?.revision_feedback ? asset?.feedback : "";
    setRevisionDrafts(values => ({ ...values, [key]: values[key]?.trim() ? values[key] : suggested || unapplied || "" }));
  };
  const confirm = (type, target, ready = true, confirmed = false, flagged = false, needsReview = false, options = {}) => <div className="actions">
    {ready && !confirmed && !needsReview &&
    <button className={flagged ? undefined : "primary"} disabled={busy || active} onClick={() => action(type, target, true, "", [], options)}>
      {pendingAction?.action === type && pendingAction.target === target && pendingAction.approved
        ? t("正在确认…") : type === "storyboard" && snapshot.storyboard_checks?.[target]?.status === "blocked"
          ? t("确认并自动修复分镜") : flagged ? t("采用当前图片")
            : t("确认{0}", [t(type === "asset" ? "参考素材" : "本集分镜")])}</button>}
    <button disabled={busy || active || (type === "asset" && videoStarted)}
      title={type === "asset" && videoStarted ? t("视频制作已开始，调整素材请创建新项目版本") : undefined}
      onClick={() => openRevision(type, target)}>{ready ? t("提出修改") : t("修改或导入参考素材")}</button>
  </div>;
  return <section className="resultbox">
    {voiceEditor && <VoiceDialog project={project} {...voiceEditor} api={api} disabled={busy || active}
      onSave={updateVoice} onClose={() => setVoiceEditor(null)} />}
    {editing && <EditingDialog project={project} episode={editing} models={models} jobs={jobs}
      api={api} onClose={() => setEditing(null)} />}
    {narrationEditor && <NarrationDialog key={narrationEditor.shot.id} {...narrationEditor}
      api={api} disabled={busy || active} onClose={() => setNarrationEditor(null)}
      onSave={value => updateNarration(project.id, narrationEditor.episode.script.number,
        narrationEditor.shot.id, value)} />}
    {revision && <RevisionDialog key={revision.key} item={revision} api={api}
      value={revisionDrafts[revision.key] || ""} disabled={busy || active}
      onChange={value => setRevisionDrafts(values => ({ ...values, [revision.key]: value }))}
      onClose={() => setRevision(null)} onSubmit={async (feedback, numbers, options = {}) => {
        const result = await action(options.ReferenceUrl ? "asset_import" : revision.type,
          revision.target, false, feedback, numbers, options);
        if (result?.ok) setRevisionDrafts(values => ({ ...values, [revision.key]: "" }));
        return result;
      }} />}
    <div className="resulthead"><b>{project.brief.title}</b><span className="badge">
      {project.mode === "mock" ? t("预演项目") : t("制作项目")} · {project.brief.episodes}{t("集")}</span></div>
    <p className="muted production-costs">
      <span title={t("制作预估包含已提交费用及剩余视频、参考图与变体、配音和文本制作费用；按当前分镜和配置报价更新，额外修改与重试会增加费用。")}>
        {t("制作预估")}{estimate ? <> {estimate.partial ? "≥" : "≈"} ¥{estimate.total_cny.toFixed(2)}</>
          : <> · {t("待估算")}</>}
      </span>
      <span title={t("按供应商用量与配置单价核算；待核算金额包含处理中、缺少用量及历史请求，最终以供应商账单为准。")}>
      {t("· 已核算 ¥")}{costs.known.toFixed(2)}
      {costs.estimated > 0 && <>{t("· 待核算预估 ¥")}{costs.estimated.toFixed(2)}</>}
      </span>
      <span>· {project.brief.ratio} · {project.brief.episode_seconds}{t("秒/集")}</span></p>
    {estimate && (estimate.partial || estimate.assumptions.length > 0) &&
      <p className="muted production-estimate-note">
        {estimate.unknown.includes("assets") && t("参考素材数量待确定，暂未计入图片费用。")}
        {estimate.unknown.some(kind => kind !== "assets") && t("部分模型暂无可用报价，预估尚不完整。")}
        {estimate.assumptions.includes("narration") && t("旁白暂按时长估算，分镜确定后按实际字数更新。")}
        {estimate.assumptions.includes("text") && t("文本按预计制作与审稿次数保守估算，实际用量可能更低。")}
      </p>}
    {actionFeedback && <div className="review-bar">
      <span className={`review-feedback${actionFeedback?.saving ? " saving" : ""}`} role="status" aria-live="polite">
        {actionFeedback && <><span aria-hidden="true">{actionFeedback.saving ? "◌" : actionFeedback.failed ? "!" : "✓"}</span> {t(actionFeedback.text)}</>}
      </span>
    </div>}
    {activeJobs.map(job => <StageNotice key={job.id}
      activity={stageActivity(project, [job], snapshot.next)}>
      <ProductionStop job={job} onCancel={onCancelJob} onError={onError} />
    </StageNotice>)}
    {!!activeJobs.length && <details className="production-detail">
      <summary>{t("展开制作进度与任务详情")}<span>{activeJobs.length}{t("个进行中")}</span></summary>
      {activeJobs.map(job => <ProductionProgress key={job.id} project={project} job={job} next={snapshot.next} />)}
    </details>}
    <StoryboardBoard api={api} snapshot={snapshot} boardRef={boardRef} target={storyboardTarget}
      onVoice={(episode, shot) => setVoiceEditor({ episode, shot })}
      onRemake={(episode, shot) => setRemake({ episode, shot, direction: true })}
      pendingRemake={!!hasPendingCandidate}
      onOriginal={onSwitchProject && snapshot.projects?.some(item => item.id === project.video_remake?.source_project_id)
        ? () => onSwitchProject(project.video_remake.source_project_id) : undefined}
      onTryShot={onRecover && ((number, shotId) => {
        const item = productionShots(project, [number]).find(value => value.shot.id === shotId);
        if (item) onRecover(item);
      })}
      confirm={number => action("storyboard", String(number))} busy={busy} />
    {episodes.some(episode => episode.preflight?.status) && <div className="preflight-overview" aria-label={t("视频生成前检查")}>
      <b>{t("视频生成前检查")}</b>
      {episodes.filter(episode => episode.preflight?.status).map(episode => <p key={episode.script.number}>{t("第")}{episode.script.number}{t("集 ·")}{t(({ passed: "本次目标镜头检查通过", blocked: "部分镜头待优化，通过检查的镜头可继续",
          checking: stageActivity(project, jobs, snapshot.next,
            { stages: ["video", "edit", "optimize"], episodeNumber: episode.script.number })?.waiting === false
            ? "正在检查配音、字幕与人物参考" : "检查尚未完成，可继续制作" })[episode.preflight.status])}
        {(episode.shots || []).filter(shot => shot.preflight?.status === "blocked").map(shot =>
          <span className="preflight-problem" key={shot.id}>{t("镜头")}{shot.order}：{shot.preflight.issues.join("；")}</span>)}
      </p>)}
    </div>}
    <ProductionShots project={project} api={api} onError={onError} onRecover={onRecover} onDirection={onDirection}
      onAdopt={id => action("video_revision_adopt", id)}
      onOriginal={onSwitchProject && (() => onSwitchProject(project.video_remake.source_project_id))}
      busy={busy || active} directionBusy={busy} onRemake={item => setRemake({
        episode: episodes.find(episode => episode.script.number === item.episode), shot: item.shot,
      })} />
    <QualityRecovery project={project} action={action} busy={busy} active={active} jobs={activeJobs}
      referenceRepairs={snapshot.storyboard_reference_repairs}
        onEditReference={!videoStarted ? (id, feedback, slot) => {
          const index = slot?.match(/:variant:(\d+)$/)?.[1];
          if (index === undefined) return openRevision("asset", id, feedback);
          const variant = document.getElementById(`reference-variant-${id}-${index}`);
          if (!variant) return;
          for (let details = variant.closest("details"); details; details = details.parentElement?.closest("details")) {
            details.open = true;
          }
          const editor = variant.querySelector(".variant-rebuild");
          if (editor) editor.open = true;
          variant.scrollIntoView({ block: "nearest" });
          variant.focus({ preventScroll: true });
        } : undefined}
      pendingAction={pendingAction} onRecover={onRecover}
      onEdit={(episode, shot, kind) => {
        if (kind === "narration" && project.brief.voiceover && updateNarration) {
          setNarrationEditor({ episode, shot });
        } else onQualityEdit?.(episode, shot);
      }} />
    {!project.selected_script && project.script_draft?.quality_status === "needs_repair"
      && !!project.script_draft.unresolved_issues?.length && <section className="production-section" role="status">
      <h3>{t("剧本修订与复核")}</h3>
      <p className="muted">{t("继续制作会核对保存的当前稿，只修订有当前证据的问题。通过复审后开放选择。")}</p>
      <ul>{project.script_draft.unresolved_issues.map((issue, index) =>
        <li key={issue.direction_id || index}>
          {issue.verification_required ? <>
            <p>{issue.location} · {t("待核对当前稿")}</p>
            <details><summary>{t("查看历史审稿意见")}</summary><p>{issue.evidence}</p></details>
          </> : <>
            <p>{issue.location}：{issue.evidence}</p>
            <p>{t("修改建议：")}{issue.fix}</p>
          </>}
        </li>)}</ul>
    </section>}
    {scripts.options && scripts.candidates.length > 1 && <div className="actions">
      <button type="button" disabled={busy || active} onClick={() => openScriptRevision()}>
        {t("修改全部方向")}
      </button>
    </div>}
    {project.selected_script && !!visualRevisions.length && <details className="episode-synopsis">
      <summary>{t("剧本视觉修订")}</summary>
      <p>{t("以下设定应用于对应素材和形态的变体与分镜，剧情和台词沿用已确认剧本。")}</p>
      <ul>{visualRevisions.map(([asset, text]) => <li key={asset.id}><b>{asset.name}：</b>{text}</li>)}</ul>
    </details>}
    {(!project.selected_script || scriptOnly) && scripts.candidates.length > 0 && <div className="cards">
      {scripts.candidates.filter(candidate => !scriptOnly || candidate.id === project.selected_script)
        .map((candidate, index) => <article className="card" key={candidate.id}>
        <span className="card-type">{scripts.options
          ? `${t("方向 {0}", [index + 1])} · ${t(candidate.id === scripts.choice
            ? active ? "已选 · 正在精修" : "已选 · 待验收" : "方向初稿")}`
          : scripts.status || t(scriptOnly ? "已选剧本" : "剧本候选")}</span>
        <h3>{candidate.title}</h3><p>{candidate.rationale}</p>
        {scripts.status && <p className="muted" role="status">{t("第")}{scripts.draftNumber}{t("集内容已返回，可先阅读。审稿与修订完成后开放选择，内容可能调整。")}</p>}
        <details><summary>{t(scripts.options ? "阅读首集样稿" : "展开剧本")}</summary>{candidate.episodes.map(episode => <div key={episode.number}>
          <h4>{t("第")}{episode.number}{t("集 ·")}{episode.title}
            {!scripts.options && episode.number === scripts.draftNumber && t(" · 待复核")}</h4>
          <p>{t("开场：")}{episode.hook}</p>
          {scripts.options && <p>{t("情节与结尾：")}{episode.synopsis}</p>}
          <pre>{episode.script}</pre>
        </div>)}</details>
        {scripts.options && scripts.choice === candidate.id && <>
          {scripts.polishStatus && <p className="muted" role="status">{scripts.polishStatus}</p>}
          {!!scripts.polished.length && <details>
            <summary>{t("查看精修进度")}</summary>
            {scripts.polished.map(e => <div key={e.number}>
              <h4>{t("第")}{e.number}{t("集 ·")}{e.title}{e.number === scripts.draftNumber && t(" · 待复核")}</h4>
              <pre>{e.script}</pre>
            </div>)}
          </details>}
        </>}
        {scripts.revisionDraft?.candidate_id === candidate.id && <details>
          <summary>{t("修改中的新版 · 第")}{scripts.revisionDraft.episode_number}{t("集")}{["running", "queued"].includes(scripts.revisionDraft.status) ? t(" · 待审阅") : t(" · 尚未完成")}</summary>
          <p>{scripts.revisionDraft.feedback}</p>
          {scripts.revisionDraft.quality_message && <p>{scripts.revisionDraft.quality_message}</p>}
          <p className="muted">{t("整份新版尚未替换当前方案。可在任务详情中查看进度或处理失败。")}</p>
          {scripts.revisionDraft.candidates.flatMap(c => c.episodes).map(e =>
            <div key={e.number}><h4>{t("第")}{e.number}{t("集 ·")}{e.title}</h4><pre>{e.script}</pre></div>)}
        </details>}
        {(project.script_revisions || []).filter(item => item.candidate_id === candidate.id).slice().reverse().map(item =>
          <details key={item.job_id}>
            <summary>{t("版本对照 ·")}{item.feedback.slice(0, 36)}</summary>
            <p>{t("修改要求：")}{item.feedback}</p>
            <details><summary>{t("本次修改后的剧本")}</summary>
              {item.operation === "revise_options" && <><h4>{item.revised.title}</h4><p>{item.revised.rationale}</p></>}
              {item.revised.episodes.map(e =>
              <div key={e.number}><h4>{t("第")}{e.number}{t("集 ·")}{e.title}</h4><pre>{e.script}</pre></div>)}</details>
            <details><summary>{t("修改前的剧本")}</summary>
              {item.operation === "revise_options" && <><h4>{item.previous.title}</h4><p>{item.previous.rationale}</p></>}
              {item.previous.episodes.map(e =>
              <div key={e.number}><h4>{t("第")}{e.number}{t("集 ·")}{e.title}</h4><pre>{e.script}</pre></div>)}</details>
          </details>)}
        <div className="actions">
        {!scriptOnly && (!scripts.options || candidate.id !== scripts.choice) &&
        <button disabled={busy || active || !scripts.selectable} onClick={() => action("script", candidate.id)}>
          {scripts.status ? t("审稿完成后可选择") : pendingAction?.action === "script" && pendingAction.target === candidate.id
            ? t("正在选择…") : t(scripts.options ? scripts.choice ? "切换并精修此稿" : "选择并精修此稿" : "选择这个剧本")}</button>}
        <button type="button" disabled={busy || active || !scripts.selectable} onClick={() => openScriptRevision(candidate)}>
          {t("提出修改")}</button>
        </div>
      </article>)}
    </div>}
    {assets.length > 0 && <details className="production-section reference-section" open={!videoStarted}>
      <summary className="production-section-heading">
        <h2>{t("参考素材")}</h2>
        <span className="review-count"><b>{assets.length - pendingAssets.length} / {assets.length}</b>{t("已确认")}</span>
      </summary>
      {!videoStarted && assets.some(asset => !asset.approved) &&
        <div className="reference-review-actions">
          <button className="batch-confirm" disabled={busy || active || !batchAssets.length}
            title={t("批量确认跳过未生成及视觉审阅发现问题的素材。")}
            onClick={() => action("assets_confirm", "", true, "", [], {
              AssetIds: batchAssets.map(asset => asset.id),
            })}>
            {pendingAction?.action === "assets_confirm" ? t("正在批量确认…")
              : t("批量确认（{0}）", [batchAssets.length])}
          </button>
        </div>}
      <div className="cards reference-cards">
      {assets.map(asset => {
        const castConfirmationKey = snapshot.cast_confirmation_keys?.[asset.id];
        const progress = referenceRevisionProgress(asset, jobs, snapshot.next, pendingAction, castConfirmationKey)
          || imageProgress(asset.reference, jobs, "references", snapshot.next, asset.id);
        const recovery = imageRecovery(asset, jobs, snapshot.next);
        const variantCount = project.brief.variants_per_asset || 0;
        const variants = Array.from({ length: Math.max(asset.variants.length, variantCount) },
          (_, index) => asset.variants[index] || {});
        const variantPending = variants.find(variant =>
          ["generating", "saving"].includes(imageProgress(variant, jobs, "variants", snapshot.next)?.state))
          || variants.find(variant => imageProgress(variant, jobs, "variants", snapshot.next));
        const variantDone = variants.filter(variant => variant.status === "ready").length;
        const review = asset.reference?.visual_review;
        const reviewFlagged = review?.status === "review" && !asset.approved;
        const previouslyReviewed = review?.status === "review" && asset.approved && !asset.cast?.length;
        const castState = snapshot.cast_reference_states?.[asset.id];
        const castManuallyApproved = asset.approved && castState === "current" && castConfirmationKey
          && castConfirmationKey === asset.reference?.cast_manual_approval;
        const castStale = castState === "stale" || castState === "sources";
        const readyCast = !!asset.cast?.length && asset.reference?.status === "ready";
        const castBlocked = readyCast && castNeedsReview(asset);
        const approvalOptions = {
          ExpectedReference: asset.reference?.sha256 || asset.reference?.file || asset.reference?.url,
        };
        const unconfirmedCast = castStale ? assets.filter(member => asset.cast.includes(member.id)
          && (!member.approved || member.reference?.status !== "ready")).map(member => member.name) : [];
        const castSourcesReady = castState === "unverified" && !asset.approved && asset.cast.every(id =>
          assets.some(member => member.id === id && member.approved && member.reference?.status === "ready"));
        const retryCast = castSourcesReady && reviewFlagged;
        const recheckCast = castSourcesReady && !review?.comparison_version;
        const reviewDetails = review && <>
          <p>{t(review.reason)}</p>
          {!!asset.cast?.length && Number.isInteger(review.visible_count) &&
            <p>{t("群像识别人数：{0} / {1}", [review.visible_count, asset.cast.length])}</p>}
          {(review.checks || []).filter(check => check.status !== "clear")
            .map(check => {
              const member = asset.cast?.includes(check.sample_id) && assets.find(item => item.id === check.sample_id);
              return <p key={check.sample_id}>{member && <b>{member.name}： </b>}
                {check.evidence}{check.fix && ` · ${check.fix}`}</p>;
            })}
        </>;
        const suggestion = (review?.checks || []).filter(check => check.status === "issue" && check.fix?.trim())
          .map(check => check.fix).join("\n").slice(0, 4000);
        const repairStatus = asset.reference?.visual_repair?.status;
        const frame = asset.reference?.reference_contract?.frame;
        const appliedAnchors = frame?.must_keep || [];
        const previous = asset.preparation?.reference_history?.at(-1)?.reference;
        return <article className={`card${progress?.active ? " reference-updating" : ""}`}
          key={asset.id} ref={asset.id === pendingAssets[0]?.id ? pendingReferenceRef : null}
          tabIndex={asset.id === pendingAssets[0]?.id ? -1 : undefined}>
        <span className="card-type">{t("参考素材")}</span>
        <h3>{asset.name}</h3>{preview(asset.reference, "image", asset.name)}
        <ReferenceProgress record={asset.reference} jobs={jobs} next={snapshot.next}
          assetId={asset.id} progress={progress} />
        {castBlocked && <div className="actions">
          {castConfirmationKey && !castStale &&
            <button type="button" className="primary" disabled={busy || active || videoStarted}
              onClick={() => action("asset", asset.id, true, "", [], { ExpectedReference: castConfirmationKey })}>
              {t("人工确认并采用当前群像")}
            </button>}
          {retryCast && !videoStarted && <button type="button" disabled={busy || active}
            title={t("仅重新生成这张群像，可能产生图片生成费用。")}
            onClick={() => action("cast_refresh", asset.id)}>{t("按最新角色原图重建群像")}</button>}
          {recheckCast && !videoStarted && <button type="button" disabled={busy || active}
            onClick={() => action("cast_recheck", asset.id, true, "", [], {
              ExpectedReference: asset.reference.sha256 || asset.reference.file,
            })}>{t("只复核现有群像")}</button>}
          {!castStale && <button type="button" disabled={busy || active || videoStarted}
            title={videoStarted ? t("视频制作已开始，调整素材请创建新项目版本") : undefined}
            onClick={() => openRevision("asset", asset.id, suggestion)}>
            {t(suggestion ? "按审阅建议修改" : "修改或导入参考素材")}
          </button>}
        </div>}
        {readyCast && !castBlocked && !asset.approved &&
          confirm("asset", asset.id, true, false, false, false, approvalOptions)}
        {castStale ? <div className="reference-visual-issue" role="status">
          <p>{t("这张群像使用的是上一版角色原图")}</p>
          {unconfirmedCast.length > 0 ? <p>{t("请先确认这些角色的当前原图：{0}", [unconfirmedCast.join("、")])}</p>
            : castState === "stale" && !videoStarted &&
              <button type="button" disabled={busy || active}
                title={t("仅重新生成这张群像，可能产生图片生成费用。")}
                onClick={() => action("cast_refresh", asset.id)}>{t("按最新角色原图重建群像")}</button>}
        </div> : castManuallyApproved && review ? <details className="muted">
          <summary>{t("已人工确认 · 查看自动审阅记录")}</summary>{reviewDetails}
        </details> : castBlocked && review ? <details className="reference-visual-issue">
          <summary>{t("查看画面差异和修复建议")}</summary>{reviewDetails}
        </details> : previouslyReviewed ? <details className="muted">
          <summary>{t("已采用当前图片 · 查看自动检查记录")}</summary>{reviewDetails}
        </details> : reviewFlagged && !asset.cast?.length ? <details className="muted">
          <summary>{t("查看画面差异和修复建议")}</summary>{reviewDetails}
        </details> : review && <div className={reviewFlagged ? "reference-visual-issue" : "muted"} role="status">
          {reviewDetails}
          {reviewFlagged && <p>{t("如果当前造型符合你的要求，可直接采用这张图。")}</p>}
        </div>}
        {canRepairReference(asset) && !videoStarted &&
          <button className="primary" type="button" disabled={busy || active} onClick={() =>
            action("reference_review_repair", asset.id, false, "", [], {
              ExpectedReference: asset.reference.sha256 || asset.reference.file,
            })}>{t(repairStatus === "running" ? "继续上次自动修复" : "自动修复并复检（可能计费）")}</button>}
        {reviewFlagged && !castBlocked && suggestion && !videoStarted && !progress?.active &&
          <button className={!canRepairReference(asset) && !asset.cast?.length ? "primary" : undefined}
            type="button" disabled={busy || active} onClick={() => openRevision("asset", asset.id, suggestion)}>
            {t("按审阅建议修改")}
          </button>}
        {asset.reference?.prompt && <details>
          <summary>{t("查看实际生成依据")}</summary>
          {asset.reference.revision_feedback && <p>{t("本次修改要求：{0}", [asset.reference.revision_feedback])}</p>}
          <p>{asset.reference.prompt}</p>
        </details>}
        {previous && <details>
          <summary>{t("查看上一版参考图")}</summary>
          {preview(previous, "image")}
        </details>}
        {variantPending && <ReferenceProgress record={variantPending} jobs={jobs} stage="variants"
          next={snapshot.next} compact label={t("变体已完成 {0} / {1}", [variantDone, variants.length])} />}
        <p>{currentAppearance(asset) || asset.description}</p>
        {asset.preparation?.appearance_override && <p className="muted">
          {t("这份设定已同步到后续制作；上方参考图仍是上一版。")}
        </p>}
        <details><summary>{t("视觉锚点与变体 ·")}{asset.variants.length}</summary>
          {frame ? !!appliedAnchors.length && <p>{t("本图采用的视觉锚点：{0}", [appliedAnchors.join(" · ")])}</p>
            : <><p>{asset.invariants}</p><p>{asset.visual_prompt}</p></>}
          {variants.map((variant, i) => {
            const draft = asset.preparation?.variant_candidates?.[i];
            const candidate = draft?.image;
            const variantKey = JSON.stringify([project.id, asset.id, i]);
            const brief = variantBriefs[variantKey] || "";
            const independent = candidate?.reference_contract?.variant_brief;
            const eligible = independent ? episodes.flatMap(episode => (episode.shots || [])
              .filter(shot => shot.asset_ids?.includes(asset.id) &&
                ![shot.remote, shot.clip].some(value => Object.keys(value || {}).length))
              .map(shot => ({ id: shot.id, order: shot.order, episode: episode.script.number,
                bound: shot.asset_variants?.[asset.id] === i }))) : [];
            const selected = variantShots[draft?.job_id] || [];
            const bindingsConfirmed = eligible.every(shot => !shot.bound || selected.includes(shot.id));
            const latest = jobs.findLast(job =>
              job.payload?.variant_index === i && job.payload.asset_ids?.[0] === asset.id);
            const protectedVariant = episodes.some(episode => (episode.shots || []).some(shot =>
              shot.asset_variants?.[asset.id] === i &&
              [shot.remote, shot.clip].some(value => Object.keys(value || {}).length)));
            const working = latest && isActiveJob(latest);
            const unfinished = ["submitting", "generated", "adapting", "repairing"].includes(candidate?.status);
            const canResume = ["generated", "adapting", "repairing"].includes(candidate?.status)
              && ["failed", "cancelled"].includes(jobs.find(job => job.id === draft?.job_id)?.status);
            const duplicate = candidate?.sha256 &&
              [asset.reference?.sha256, variant.sha256].includes(candidate.sha256);
            const ready = candidate?.status === "ready";
              return <div key={i} id={`reference-variant-${asset.id}-${i}`} tabIndex={-1} className="variant-entry">
              <ReferenceProgress record={variant} jobs={jobs} stage="variants" next={snapshot.next}
                compact label={variant.label || t("变体 {0}", [i + 1])} />
              <div className={`variant-compare${ready ? " has-candidate" : ""}`}>
                <div>{ready && <b>{t("当前变体")}</b>}{preview(variant, "image")}</div>
                {ready && <div><b>{t("候选变体")}</b>{preview(candidate, "image")}</div>}
              </div>
              {variant.visual_review && <p className="muted">{t(variant.visual_review.reason)}</p>}
              {variant.reference_contract?.variant_brief && <p>{variant.reference_contract.variant_brief}</p>}
              {(variant.visual_review?.checks || []).filter(check => check.status === "issue")
                .map(check => <p className="revision-error" key={check.sample_id}>{check.evidence}</p>)}
              {ready && candidate.visual_review?.status === "review" && <p className="revision-error">
                {(candidate.visual_review.checks || []).filter(check => check.status === "issue")
                  .map(check => check.evidence).join(" · ")}
              </p>}
              {variant.previous_image?.file && <details><summary>{t("查看替换前的原图")}</summary>
                {preview(variant.previous_image, "image")}
              </details>}
              {variant.status === "ready" && <>
                {working && <p role="status">{t("正在重做这一张，原图仍可使用。")}</p>}
                {!working && latest?.status === "failed" && <p className="revision-error" role="status">
                  {failureSummary(latest, project)}
                </p>}
                {!working && candidate?.status === "submitting" && <p className="muted">
                  {t("供应商未返回可确认的结果。系统不会自动再提交，原图仍可使用。")}
                </p>}
                {protectedVariant ? <p className="muted">{t("此图已用于视频镜头，请在项目新版本中重做。")}</p>
                  : <details open={ready || working || undefined} className="variant-rebuild">
                    <summary>{t("重做此变体")}</summary>
                    <p className="muted">{t("按这个变体的取景重新生成，并沿用当前主参考图的主体设定和修改要求。采用前保留原图。")}</p>
                    <label>
                      {t("独立画面要求（可选）")}
                      <textarea value={brief} maxLength={4000} disabled={working || unfinished}
                        placeholder={t("描述一个时刻的主体、外形、地点和构图。填写后按此独立生成，不沿用旧主图。")}
                        onChange={event => {
                          const value = event.target.value;
                          setVariantBriefs(previous => ({ ...previous, [variantKey]: value }));
                        }} />
                    </label>
                    {ready && independent && <p>{independent}</p>}
                    {ready && !!eligible.length && <fieldset>
                      <legend>{t("选择使用这张候选图的镜头")}</legend>
                      {eligible.map(shot => <label key={shot.id}>
                        <input type="checkbox" checked={selected.includes(shot.id)}
                          onChange={event => {
                            const checked = event.target.checked;
                            setVariantShots(previous => {
                              const ids = previous[draft.job_id] || [];
                              return { ...previous, [draft.job_id]: checked
                                ? [...ids, shot.id] : ids.filter(id => id !== shot.id) };
                            });
                          }} />{t("第 {0} 集 · 镜头 {1}", [shot.episode, shot.order])}
                        {shot.bound && ` (${t("已绑定")})`}
                      </label>)}
                      {!bindingsConfirmed && <p className="muted">
                        {t("此位置已被镜头使用。请确认这些镜头都应替换；若要保留它们，请重做其他未绑定的变体。")}
                      </p>}
                    </fieldset>}
                    {ready && <p className="muted">{duplicate
                      ? t("候选图与已有图片完全相同，请重新生成。")
                      : t("请对照景别、角度和主体特征，满意后再采用。")}</p>}
                    <div className="actions">
                      {ready && <button className="primary" disabled={busy || active || !!duplicate || !bindingsConfirmed}
                        onClick={() => action("variant_apply", asset.id, true, "", [], {
                          VariantIndex: i, CandidateJobId: draft.job_id,
                          ...(independent ? { VariantShotIds: selected } : {}),
                        })}>{t("采用候选图")}</button>}
                      {canResume ? <button disabled={busy || active}
                        onClick={() => action("variant_resume", asset.id, true, "", [], {
                          VariantIndex: i, CandidateJobId: draft.job_id,
                        })}>{t(candidate.status === "generated" ? "继续保存候选图" : "继续上次变体任务")}</button>
                      : <button disabled={busy || active || unfinished}
                        onClick={() => action("variant_rebuild", asset.id, true, brief.trim(), [], {
                          VariantIndex: i, AllowPaidRetry: true,
                        })}>{t("生成候选图（可能计费）")}</button>}
                    </div>
                  </details>}
              </>}
            </div>;
          })}
        </details>
        {!castBlocked && (asset.approved ? <>
          <p className="approved">{t("✓ 已确认")}</p>
          {confirm("asset", asset.id, true, true)}
          {videoStarted && <p className="muted">{t("视频制作已开始，调整素材请创建新项目版本")}</p>}
        </>
          : asset.reference?.status === "ready"
            ? !readyCast && confirm("asset", asset.id, true, false, reviewFlagged, false, approvalOptions) : <>
            {!progress && <p className={recovery.rejected ? "revision-error" : "muted"}>{t(recovery.message)}</p>}
            {confirm("asset", asset.id, false)}
          </>)}
        {asset.approved && recovery.unknown && <>
          <p className="muted">{t(recovery.message)}</p>
        </>}
        {asset.approved && recovery.rejected && <>
          <p className="revision-error">{t(recovery.message)}</p>
        </>}
        {asset.reference?.mock && <p className="muted">{t("离线参考记录，真实模式生成图片")}</p>}
      </article>;
      })}
      </div>
    </details>}
    {episodes.length > 0 && <section className="production-section episode-section" aria-label={t("分集制作")}>
      <div className="production-section-heading">
        <h2>{t("分集制作")}</h2>
        <span className="section-count">{episodes.length}{t("集")}</span>
      </div>
      {onSwitchProject && snapshot.projects?.length > 1 && <div className="production-versions">
        <SessionProjects projects={snapshot.projects} current={project.id} busy={busy}
          onSwitch={onSwitchProject} id="production-version" label="作品与版本" />
        <div className="production-versions-note">
          <span>{t("换模型重做会切到新项目，原作品仍保留，可在这里切换。")}</span>
          {snapshot.projects.some(item => item.id === project.video_remake?.source_project_id) &&
            <button disabled={busy} onClick={() => onSwitchProject(project.video_remake.source_project_id)}>
              {t("查看重做前的作品")}</button>}
        </div>
      </div>}
      <div className="episode-cards">
      {episodes.map(episode => <article className="card episode-card" key={episode.script.number}>
        {!active && snapshot.episode_next?.[episode.script.number]?.[0] &&
          snapshot.episode_next[episode.script.number][0] !== snapshot.next?.[0] &&
          !snapshot.text_recoveries?.some(r => r.episode_number === episode.script.number) &&
          <button disabled={busy} onClick={() => action("continue", "", true, "", [episode.script.number])}>
            {t("只继续第 {0} 集", [episode.script.number])}</button>}
        <h3>{t("第")}{episode.script.number}{t("集 ·")}{episode.script.title}</h3>
        {project.brief.voiceover && episode.shots.some(s => s.narration?.trim()) && updateVoice &&
          <button disabled={busy || active} onClick={() => setVoiceEditor({ episode })}>{t("调整镜头声音")}</button>}
        {episode.script.synopsis && <details className="episode-synopsis">
          <summary>{t("剧情梗概")}</summary><p>{episode.script.synopsis}</p>
        </details>}
        {assets.length > 0 && <details className="episode-synopsis">
          <summary>{t("展开剧本")}</summary><pre>{episode.script.script}</pre>
        </details>}
        <StageNotice compact activity={stageActivity(project, jobs, snapshot.next, {
          stages: ["storyboard", "prompts", "video", "voice", "edit", "optimize"], episodeNumber: episode.script.number,
        })} />
        <EpisodeOutput episode={episode} api={api} onError={onError} />
        {episode.preflight?.export_issue && <p className="error" role="status">{t("本集合成待处理：")}{t(episode.preflight.export_issue.message)}{t("。其他集可继续制作。")}</p>}
        {!pendingCandidate(episode.script.number) && !!episode.shots.length && episode.shots.every(shot => shot.clip?.file) &&
          <button className="primary" disabled={busy || activeJobs.some(j => j.payload?.operation !== "edit_generation")}
            onClick={() => setEditing(episode)}>
            {t("编辑声音与字幕")}</button>}
        {!pendingCandidate(episode.script.number) && !!episode.shots.length && episode.shots.every(shot => shot.clip?.file) &&
          <button disabled={busy || active}
            onClick={() => action("export", "", true, "", [episode.script.number])}>
            {pendingAction?.action === "export" && pendingAction.episodeNumbers?.includes(episode.script.number)
              ? t("正在提交合成…") : t("重新合成声音与字幕")}</button>}
        {!hasPendingCandidate && !!episode.shots.length && episode.shots.every(shot => shot.clip?.file) &&
          <button disabled={busy || active} onClick={() => setRemake({ episode })}>
            {t("按当前模型重做本集")}</button>}
        {!hasPendingCandidate && episode.shots.filter(shot => shot.clip?.file).length >= 2 &&
          <button disabled={busy} onClick={() => setRemake({
            episode, shot: episode.shots.find(shot => shot.clip?.file), direction: true, batch: true,
          })}>{t("批量修改拍法")}</button>}
        <details><summary>{episode.shots.length
          ? t("分镜与提示词 · {0} / {1} 个镜头", [episode.shots.length, plannedShots])
          : stageActivity(project, jobs, snapshot.next, { stages: ["storyboard"], episodeNumber: episode.script.number })
            ? t("分镜正在制作 · 展开查看") : t("分镜尚未生成")}</summary>
          {!episode.shots.length && <p className="muted">
            {stageActivity(project, jobs, snapshot.next, { stages: ["storyboard"], episodeNumber: episode.script.number })
              ? t("计划 {0} 个镜头，首稿返回后自动展示。", [plannedShots]) : t("计划 {0} 个镜头，参考素材准备完成后生成分镜。", [plannedShots])}
          </p>}
          {episode.shots.map(shot => <div className="shot" key={shot.id}>
            <b>{shot.order}. {shot.beat} · {shot.duration}s</b>
            <p>{shot.visual}<br />{t("镜头：")}{shot.camera}<br />{t("台词：")}{shot.narration}</p>
            {shot.narration && shot.narration_timing?.estimated_seconds !== undefined && <p className="muted">{t("旁白估算")}{shot.narration_timing.estimated_seconds.toFixed(2)}{t("秒 （含停顿")}{shot.narration_timing.pause_seconds.toFixed(2)}{t("秒） / 镜头")}{shot.duration}{t("秒")}{shot.narration_timing.estimate_status === "over" ? t(" · 有超时风险，请审阅")
                : shot.narration_timing.estimate_status === "tight" ? t(" · 时长较紧，请注意情绪停顿") : ""}
            </p>}
            {shot.narration_timing?.original_narration && <details><summary>
              {shot.narration_timing.revision_status === "revised" ? t("旁白已局部缩短 · 查看原文") : t("旁白修订待审阅")}
            </summary><p>{shot.narration_timing.original_narration}</p>
              {shot.narration_timing.revision_note && <p>{shot.narration_timing.revision_note}</p>}
            </details>}
            {shot.voice?.seconds !== undefined && <p className={shot.voice.duration_status === "over" ? "error" : "muted"}>{t("配音实测")}{shot.voice.seconds.toFixed(2)}{t("秒 / 镜头")}{shot.duration}{t("秒")}{shot.voice.duration_status === "over" ? t(" · 请缩短旁白后重新配音，或调整镜头安排") : t(" · 时长通过")}
            </p>}
            {shot.voice?.original_audio && <details><summary>{t("已本地调速 · 试听保留的原配音")}</summary>
              {preview(shot.voice.original_audio, "audio")}
            </details>}
            {project.brief.voiceover && updateNarration && <button disabled={busy || active}
              onClick={() => {
                setNarrationEditor({ episode, shot });
              }}>{pendingAction?.action === "narration" && pendingAction.target === shot.id
                ? t("正在保存旁白…") : t("修改本镜旁白")}</button>}
            {shot.video_prompt && <pre>{shot.video_prompt}</pre>}
            {preview(shot.clip, "video")}{preview(shot.voice, "audio")}
            {!hasPendingCandidate && shot.clip?.file && <div className="actions">
              <button className="primary" disabled={busy}
                onClick={() => setRemake({ episode, shot, direction: true })}>{t("修改这一镜")}</button>
              <button disabled={busy || active}
                onClick={() => setRemake({ episode, shot })}>{t("按当前模型重做片段")}</button>
            </div>}
          </div>)}
        </details>
        {episode.shots.length === plannedShots && (episode.storyboard_approved ? <p className="approved">{t("✓ 分镜已确认")}</p>
          : snapshot.storyboard_checks?.[String(episode.script.number)]?.status === "references_pending"
            ? <p className="muted">{t("已有分镜和配音已保留。请先处理并确认参考素材：{0}。",
                [snapshot.storyboard_checks[String(episode.script.number)].references.join("、")])}</p>
            : confirm("storyboard", String(episode.script.number)))}
      </article>)}
      </div>
    </section>}
    {remake && <VideoRemakeDialog item={remake} project={project} models={models}
      session={snapshot.session} action={action} busy={busy} active={active} close={() => setRemake(null)} />}
    <ProductionActivity activity={snapshot.activity} project={project} />
    <ProductionJobHistory jobs={jobs} project={project} api={api} onError={onError} onRecover={onRecover}
      referenceRepairs={snapshot.storyboard_reference_repairs}
      textRecoveries={active ? [] : textRecoveries}
      onEditReference={!busy && !active && !videoStarted ? id => openRevision("asset", id) : undefined} />
    {!active && textRecoveries.map(value => <div className="review-bar" key={value.input_key}
      id={`text-recovery-${value.input_key}`}>
      <div>
        <b>{t(value.operation === "storyboard" ? "第 {0} 集 · 分镜恢复"
          : value.operation === "script" ? "第 {0} 集 · 剧本审稿恢复" : "第 {0} 集 · 文本制作恢复", [value.episode_number])}</b>
        <p>{value.operation === "storyboard"
          ? value.end ? t("镜头 {0}–{1} 的分镜文本请求中断。已保存的分镜和草稿会保留。", [value.start, value.end])
            : t("从镜头 {0} 开始的分镜文本请求中断。已保存的分镜和草稿会保留。", [value.start])
          : value.content_changed
          ? t("原分镜已改变，已保存的旧补丁不能直接应用。重新修订可能再次计费，原结果仍会保留。")
          : value.operation === "script" && value.requires_paid_retry
          ? t("审稿请求未返回完整结果，最后有效修订已保存。重试将从该修订继续验收，原请求可能已经计费。")
          : value.requires_paid_retry
          ? t("原优化请求未完成，原稿和已完成产物已保留。重试仅处理本集文本，原请求可能已经计费。")
          : t("完整文本响应已保存，可直接复用并继续制作，无需重新请求该文本。")}</p>
        {value.requires_paid_retry && <label>
          <input type="checkbox" checked={!!textRetryConsent[value.input_key]}
            onChange={event => setTextRetryConsent(values => ({ ...values, [value.input_key]: event.target.checked }))} />
          {t("我确认重试可能再次计费")}
        </label>}
      </div>
      <button className="continue" disabled={busy || (value.requires_paid_retry && !textRetryConsent[value.input_key])}
        onClick={() => action("text_recovery", value.input_key, true, "", [value.episode_number],
          { AllowPaidRetry: !!textRetryConsent[value.input_key] })}>
        {t(value.operation === "storyboard" ? "恢复本集分镜"
          : value.operation === "script" && value.requires_paid_retry ? "恢复本集审稿并继续制作"
          : value.requires_paid_retry ? "重试本集文本并继续制作" : "复用文本并继续制作")}
      </button>
    </div>)}
    {!active && snapshot.next && <p className="muted">{blocked
      ? t("下一步：先处理失败或待核实的镜头，再继续制作；已完成片段保留。")
      : reviewReferences ? t("下一步：请确认剩余 {0} 项参考素材，确认后可继续制作。", [pendingAssets.length])
      : selectedTextBlocked ? t("下一步：先恢复所选集的文本请求。")
        : t("下一步：{0}", [t(snapshot.next[1])])}</p>}
    {reviewReferences && <div className="next-review" role="region" aria-label={t("待确认参考素材")}>
      <p>{t("待确认：{0}", [pendingAssets.map(asset => asset.name).join("、")])}</p>
      <div className="actions">
        <button disabled={busy} onClick={() => {
          const card = pendingReferenceRef.current;
          if (!card) return;
          const section = card.closest("details");
          if (section) section.open = true;
          card.scrollIntoView({ block: "center" });
          card.focus({ preventScroll: true });
        }}>{t("查看待确认素材")}</button>
        {!!batchAssets.length && <button className="continue" disabled={busy} onClick={() => action("assets_confirm", "", true, "", [], {
          AssetIds: batchAssets.map(asset => asset.id),
        })}>{pendingAction?.action === "assets_confirm" ? t("正在批量确认…")
          : t(batchAssets.length === pendingAssets.length
            ? "确认剩余参考素材（{0}）" : "确认已生成素材（{0}）", [batchAssets.length])}</button>}
      </div>
    </div>}
    {!active && snapshot.next?.[0] && <>
      {storyboardStage && <p className="muted">{t(variantsOnly
        ? "本次只需补齐参考素材变体，现有分镜会保留。"
        : "参考素材改完并确认后，再生成分镜。系统会补齐需要的变体，完成后等待审阅。")}</p>}
      <div className="episodepick">{selectableEpisodes.map(episode => <label key={episode.script.number}>
        <input type="checkbox" checked={!excluded.includes(episode.script.number)} onChange={event =>
          setExcluded(values => event.target.checked ? values.filter(n => n !== episode.script.number)
            : [...values, episode.script.number])} />{t("第")}{episode.script.number}{t("集")}</label>)}</div>
      <button className="continue" disabled={busy || selectedTextBlocked} onClick={() => {
        if (blocked && !storyboardStage) { onRecover(problems[0]); return; }
        const numbers = selectableEpisodes.map(episode => episode.script.number).filter(n => !excluded.includes(n));
        if (episodes.length && !numbers.length) onError(t("请至少选择一集"));
        else if (storyboardStage) action("storyboard_generate", "", true, "", numbers);
        else action("continue", "", true, "", numbers, { AllowPaidRetry: true });
      }}>{pendingAction?.action === "storyboard_generate" ? t(variantsOnly ? "正在提交变体制作…" : "正在提交分镜制作…")
        : pendingAction?.action === "continue" ? t("正在提交制作…")
        : storyboardStage ? t(variantsOnly ? "补齐参考素材变体" : "生成所选集分镜")
          : blocked ? t("处理失败镜头{0}", [problems.length > 1 ? ` · ${problems.length} 个` : ""])
          : castRefresh ? t("处理受影响的群像")
          : scripts.options && scripts.choice ? t("继续精修已选剧本") : t("✦ 继续制作所选集")}</button>
      {!storyboardStage && independentVideoWork && <button disabled={busy || selectedTextBlocked} onClick={() =>
        action("continue", "", true, "", episodes.map(e => e.script.number).filter(n => !excluded.includes(n)))}>
        {t("继续其他镜头（失败镜头保留）")}</button>}
      {!storyboardStage && !blocked && !reviewReferences && !scripts.options && !selectedTextBlocked && <p className="muted">
        {t("参考图被拒时，系统会优先复用已通过的替代图；必要时生成新图，可能产生模型费用。")}
      </p>}
    </>}
  </section>;
}
