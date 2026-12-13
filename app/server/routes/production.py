# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from app.server.request.production_request import (
    Brief, BudgetUpdate, Decision, ImportReference, NarrationUpdate, EpisodeNarrationUpdate, NarrationVoiceUpdate, PostProcess,
    Recovery, Retry, CheckVideo, ScriptCandidate, SelectScript, ScriptRevision, ShotPlan, Submit, ProductionNote, DialogueReview, EpisodeEdit, EditGeneration, VideoReference, ReferenceOptimization, MontagePlanRequest,
)
from app.server.routes.parameters import ResourceId, AssetId, EpisodeNumber, ShotId, IdempotencyKey, OptionalIdempotencyKey
from fastapi.responses import JSONResponse
from app.domain import uid


def register(router, service, runtime):
    @router.post("/api/projects/{id}/episodes/{number}/editing/generate", status_code=202,
                 summary="按要求生成配音与字幕草稿",
                 description="使用已配置模型生成可试听、可编辑的草稿；不改动原镜头或成片，需幂等键。")
    def generate_edit(id: ResourceId, number: EpisodeNumber, body: EditGeneration, idempotency_key: IdempotencyKey):
        return service.submit_edit_generation(id, number, body, idempotency_key)

    @router.post("/api/projects/{id}/episodes/{number}/editing", status_code=202,
                 summary="编辑成片声音与字幕", description="复用原镜头本地混音与字幕烧录，不调用模型，保留历史成片。")
    def editing(id: ResourceId, number: EpisodeNumber, body: EpisodeEdit, idempotency_key: IdempotencyKey):
        return service.submit_episode_edit(id, number, body, idempotency_key)

    @router.post("/api/projects/{id}/scripts/revise", status_code=202,
                 summary="按要求修订候选剧本", description="后台逐集修改指定方案，完整提交后保留上一版；需幂等键。")
    def revise_script(id: ResourceId, body: ScriptRevision, idempotency_key: IdempotencyKey):
        return service.revise_script(id, body, idempotency_key)

    @router.post("/api/projects/{id}/episodes/{number}/shots/{shot_id}/dialogue-check",
                 summary="核对原声对白", description="重跑本地原声识别，或提交试听校准句段及依据；不生成新视频。")
    async def dialogue_check(id: ResourceId, number: EpisodeNumber, shot_id: ShotId, body: DialogueReview):
        return await service.recheck_dialogue(id, number, shot_id, body)

    @router.post("/api/projects/{id}/episodes/{number}/shots/{shot_id}/generate", status_code=202,
                 summary="生成当前镜头",
                 description="按已确认分镜准备此镜头所用参考、视频提示词与配音，仅排队生成此镜头。")
    def generate_video(id: ResourceId, number: EpisodeNumber, shot_id: ShotId,
                       idempotency_key: IdempotencyKey):
        return service.generate_video(id, number, shot_id, idempotency_key)

    @router.post("/api/projects/{id}/episodes/{number}/shots/{shot_id}/montage-plan",
                 summary="根据现有分镜和参考素材规划蒙太奇中间阶段")
    async def montage_plan(id: ResourceId, number: EpisodeNumber, shot_id: ShotId, body: MontagePlanRequest):
        return await service.plan_montage(id, number, shot_id, body.direction.strip())

    @router.post("/api/projects/{id}/episodes/{number}/shots/{shot_id}/check",
                 summary="核实原视频任务", description="只查询原供应商任务并保存结果；可补录待核实任务编号，不生成新视频。")
    async def check_video(id: ResourceId, number: EpisodeNumber, shot_id: ShotId, body: CheckVideo):
        return await service.check_video(id, number, shot_id, body.task_id)

    @router.post("/api/projects/{id}/episodes/{number}/shots/{shot_id}/retry", status_code=202,
                 summary="查询原任务后重试当前镜头", description="需要付费授权及幂等键；先查询已有任务，仅确认失败时重新生成，运行中或成功时复用原任务。")
    def retry_video(id: ResourceId, number: EpisodeNumber, shot_id: ShotId, body: Retry,
                    idempotency_key: IdempotencyKey):
        return service.retry_video(id, number, shot_id, body.allow_paid_retry, idempotency_key,
                                   allow_unconfirmed_retry=body.allow_unconfirmed_retry)

    @router.post("/api/projects/{id}/episodes/{number}/shots/{shot_id}/reference",
                 summary="替换镜头被拒绝的参考图",
                 description="导入符合模型要求的图片，仅替换此镜头的对应参考；保留原图、任务与其他产物，不调用模型。")
    async def replace_video_reference(id: ResourceId, number: EpisodeNumber, shot_id: ShotId, body: VideoReference):
        return await service.replace_video_reference(id, number, shot_id, body.url, body.reference_key)

    @router.post("/api/projects/{id}/episodes/{number}/shots/{shot_id}/optimize-reference", status_code=202,
                 summary="自动优化被拒绝的参考图",
                 description="仅重新创作被拒图片，保留原图与其他产物；可继续制作当前镜头。需模型费用授权和幂等键。")
    def optimize_video_reference(id: ResourceId, number: EpisodeNumber, shot_id: ShotId,
                                 body: ReferenceOptimization, idempotency_key: IdempotencyKey):
        return service.optimize_video_reference(id, number, shot_id, body, idempotency_key)

    @router.post(
        "/api/projects",
        status_code=201,
        summary="创建制作项目",
        description="保存原文、风格、模型选择、时长及预算。",
    )
    def create(body: Brief):
        return service.create(body)

    @router.post(
        "/api/projects/list",
        summary="查询项目列表",
        description="返回项目概览及预算预留。",
    )
    def projects():
        return service.list_projects()

    @router.post(
        "/api/projects/{id}",
        summary="查询项目详情",
        description="读取完整剧本、分镜、产物引用和费用账本。",
    )
    def project(id: ResourceId):
        return service.project(id)

    @router.post(
        "/api/projects/{id}/next",
        summary="查询下一制作步骤",
        description="返回可执行阶段或当前确认阻塞原因。",
    )
    def next_action(id: ResourceId):
        stage, reason = service.next_action(service.project(id))
        return {"stage": stage, "reason": reason}

    @router.post(
        "/api/projects/{id}/clone",
        status_code=201,
        summary="创建项目新版本",
        description="复制制作需求为独立项目，不复制付费任务。",
    )
    def clone(id: ResourceId):
        return service.clone(id)

    @router.post(
        "/api/projects/{id}/budget",
        summary="更新历史预算字段（已弃用）",
        description="仅兼容旧客户端，不设置费用上限，也不影响制作预估。",
        deprecated=True,
    )
    def budget(id: ResourceId, body: BudgetUpdate):
        return service.update_budget(id, body.budget_cny)

    @router.post(
        "/api/projects/{id}/scripts/select",
        summary="选择剧本",
        description="新初稿只排队精修所选方向，验收后初始化分集；原有完整候选可直接选择。",
    )
    def select(id: ResourceId, body: SelectScript, idempotency_key: OptionalIdempotencyKey = None):
        return service.request_script_selection(id, body.candidate_id, idempotency_key)[0]

    @router.post(
        "/api/projects/{id}/scripts",
        summary="导入剧本",
        description="校验完整分集结构并作为选定剧本。",
    )
    def import_script(id: ResourceId, body: ScriptCandidate):
        return service.import_script(id, body)

    @router.post(
        "/api/projects/{id}/assets/{asset_id}/decision",
        summary="确认参考素材",
        description="确认素材或保存反馈；拒绝时重置变体与分镜。",
    )
    def asset_decision(id: ResourceId, asset_id: AssetId, body: Decision):
        return service.decide_asset(id, asset_id, body)

    @router.post(
        "/api/projects/{id}/assets/{asset_id}/reference",
        summary="导入参考图片",
        description="下载并归档公共 HTTPS 图片，保存持久引用，等待确认。",
    )
    async def import_reference(id: ResourceId, asset_id: AssetId, body: ImportReference):
        return await service.import_reference(id, asset_id, body.url, body.allow_paid_retry)

    @router.post(
        "/api/projects/{id}/episodes/{number}/decision",
        summary="确认分集分镜",
        description="校验后确认；声音冲突返回 202 修复任务，通过检查后自动确认。拒绝时清空分镜。",
    )
    def storyboard_decision(id: ResourceId, number: EpisodeNumber, body: Decision,
                            idempotency_key: IdempotencyKey = None):
        if body.approved:
            project, job = service.request_storyboard_confirmation(id, number, idempotency_key or uid())
            if job:
                return JSONResponse(status_code=202, content={
                    "project": project.model_dump(mode="json"), "job": job})
            return project
        return service.decide_storyboard(id, number, body)

    @router.post(
        "/api/projects/{id}/episodes/{number}/storyboard",
        summary="替换分集分镜",
        description="导入完整分镜，清除执行请求并重新等待确认。",
    )
    def storyboard(id: ResourceId, number: EpisodeNumber, body: ShotPlan):
        return service.replace_storyboard(id, number, body)

    @router.post(
        "/api/projects/{id}/episodes/{number}/shots/{shot_id}/narration",
        summary="修改镜头旁白",
        description="保留视频和修改前成片预览，按需重配并重新合成；保存旁白时长估算。",
    )
    def narration(id: ResourceId, number: EpisodeNumber, shot_id: ShotId, body: NarrationUpdate):
        return service.update_narration(id, number, shot_id, body.narration)

    @router.post("/api/projects/{id}/episodes/{number}/narration",
                 summary="批量修改分集旁白与字幕",
                 description="一次校验并保存镜头旁白；保留视频、素材与制作费用，随后重新合成。")
    def episode_narration(id: ResourceId, number: EpisodeNumber, body: EpisodeNarrationUpdate):
        return service.update_episode_narration(id, number, body)

    @router.post("/api/projects/{id}/narration/voices", summary="查看可用旁白音色与调节能力")
    def narration_voices(id: ResourceId):
        return service.narration_voices(id)

    @router.post("/api/projects/{id}/narration/voice", summary="在原项目修改旁白配音",
                 description="校验音色及模型控制项，保留视频、文本和原成片预览；随后重新合成。")
    def narration_voice(id: ResourceId, body: NarrationVoiceUpdate):
        return service.configure_narration_voice(id, body)

    @router.post("/api/projects/{id}/episodes/{number}/shots/{shot_id}/voice/options",
                 summary="查看本镜头实际声音与可用音色")
    def shot_voice_options(id: ResourceId, number: EpisodeNumber, shot_id: ResourceId):
        return service.narration_voices(id, number, shot_id)

    @router.post("/api/projects/{id}/episodes/{number}/shots/{shot_id}/voice",
                 summary="修改本镜头声音并保留原配音与视频")
    def shot_voice(id: ResourceId, number: EpisodeNumber, shot_id: ResourceId, body: NarrationVoiceUpdate):
        return service.configure_shot_voice(id, number, shot_id, body)

    @router.post(
        "/api/projects/{id}/jobs",
        status_code=202,
        summary="提交制作任务",
        description="校验确认门禁与幂等键，持久化排队任务；202 不代表完成。",
    )
    def submit(id: ResourceId, body: Submit, idempotency_key: IdempotencyKey):
        return service.submit(id, body, idempotency_key)

    @router.post(
        "/api/projects/{id}/jobs/list",
        summary="查询项目任务",
        description="返回项目全部持久化任务及状态。",
    )
    def project_jobs(id: ResourceId):
        service.project(id)
        return service.jobs(id)

    @router.post("/api/projects/{id}/jobs/cancel", summary="停止当前项目制作",
                 description="取消该项目排队和运行中的任务，保留已生成内容和供应商请求记录。")
    def cancel_project_jobs(id: ResourceId):
        return {"jobs": service.cancel_project_jobs(id)}

    @router.post(
        "/api/jobs/{id}",
        summary="查询任务详情",
        description="返回任务阶段、状态、错误及事件。",
    )
    def job(id: ResourceId):
        return service.storage.get("jobs", id)

    @router.post(
        "/api/jobs/{id}/cancel",
        summary="请求取消任务",
        description="持久化取消标志；无法撤销供应商已计费请求。",
    )
    def cancel(id: ResourceId):
        return service.cancel(id)

    @router.post(
        "/api/jobs/{id}/retry",
        status_code=202,
        summary="重试失败任务",
        description="不确定计费的请求需明确 AllowPaidRetry。",
    )
    def retry(id: ResourceId, body: Retry):
        return service.retry(id, body.allow_paid_retry, body.text_input_keys)

    @router.post(
        "/api/projects/{id}/recover-video",
        summary="关联已有视频任务",
        description="保存已知供应商 TaskId，通过原任务查询恢复，避免重复提交。",
    )
    def recover(id: ResourceId, body: Recovery):
        return service.recover_video(id, body)

    @router.post(
        "/api/projects/{id}/postprocess",
        status_code=202,
        summary="提交后期处理",
        description="排队执行字幕、提取音频、归一或混音，并归档产物。",
    )
    def postprocess(id: ResourceId, body: PostProcess, idempotency_key: IdempotencyKey):
        return service.submit_post(id, body, idempotency_key)

    @router.post(
        "/api/projects/{id}/artifacts",
        summary="查询中间产物历史",
        description="读取修订快照，含脚本、素材、媒体与字幕的持久引用。",
    )
    def artifacts(id: ResourceId):
        return service.artifacts(id)

    @router.post(
        "/api/projects/{id}/notes",
        status_code=201,
        summary="保存制作笔记",
        description="持久化策划、提示词评审、质检、发布方案或复盘。",
    )
    def note(id: ResourceId, body: ProductionNote):
        return service.save_note(id, body.kind, body.content)

    @router.post(
        "/api/projects/{id}/notes/list",
        summary="查询制作笔记",
        description="返回项目已保存的策划及优化记录。",
    )
    def notes(id: ResourceId):
        return service.notes(id)
