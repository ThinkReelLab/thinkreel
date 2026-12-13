/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

import { t } from "./i18n.js";

export function actionText(action, target, approved, project, pending = false) {
  if (action === "video_remake") return pending ? t("正在创建视频新版本…")
    : t("已创建视频新版本，按当前模型重做所选片段并合成成片；可切回原作品");
  if (action === "video_revision_adopt") return pending ? t("正在采用镜头候选…") : t("已采用这一版");
  if (action === "text_recovery") return pending ? t("正在恢复文本制作…") : t("已恢复本集文本制作，保留其他请求和已完成产物");
  if (action === "assets_confirm") return pending ? t("正在批量确认…") : t("参考素材已批量确认");
  if (action === "cast_refresh") return pending ? t("正在提交群像更新…") : t("已提交群像更新，完成后按最新版角色原图复核");
  if (action === "cast_recheck") return pending ? t("正在提交群像复核…") : t("已提交现有群像复核，不会重新生成图片");
  if (action === "reference_review_repair") return pending ? t("正在提交参考图自动修复…")
    : t("已提交参考图自动修复，复检通过后才会替换原图");
  if (action === "storyboard_generate") return pending ? t("正在提交分镜制作…")
    : t("已提交分镜制作，完成后等待你确认分镜");
  if (action === "variant_rebuild") return pending ? t("正在提交变体重做…") : t("已提交单张变体重做，确认候选前继续保留原图");
  if (action === "variant_apply") return pending ? t("正在采用候选图…") : t("已采用新版变体，原图可在该变体下查看");
  if (action === "variant_resume") return pending ? t("正在继续变体任务…") : t("已继续本张变体的原任务，确认候选前继续保留原图");
  if (action === "storyboard_repair") return pending ? t("正在提交第 {0} 集分镜声音调整…", [target])
    : t("已提交第 {0} 集分镜声音调整，完成后请重新审阅并确认", [target]);
  if (action === "optimize") return pending ? t("正在提交优化任务…") : t("已提交优化，修复后继续制作");
  if (action === "export") return pending ? t("正在提交重新合成…") : t("已提交声音与字幕重新合成");
  if (action === "asset_import") return pending ? t("正在导入参考图片…") : t("参考图片已导入，请预览并确认");
  if (action === "script_options") return pending ? t("正在提交方向初稿修改…")
    : t("已提交方向初稿修改，完成后可对照上一版并继续选择");
  if (action === "asset") {
    const name = project?.assets?.find(asset => asset.id === target)?.name || t("参考素材");
    return pending ? t("正在保存「{0}」…", [name])
      : approved ? t("已确认「{0}」", [name]) : t("已提交「{0}」的修改，正在生成新版参考图片", [name]);
  }
  if (action === "script") {
    const name = [...(project?.script_options || []), ...(project?.candidates || [])]
      .find(candidate => candidate.id === target)?.title || t("剧本");
    return approved ? pending ? t("正在选择「{0}」…", [name]) : t("已选择「{0}」", [name])
      : pending ? t("正在提交「{0}」的修改…", [name]) : t("已提交「{0}」的修改，后台调整并审稿", [name]);
  }
  if (action === "storyboard") return pending ? t("正在检查并确认第 {0} 集分镜…", [target])
    : approved ? t("第 {0} 集分镜已确认", [target]) : t("已记录第 {0} 集分镜的修改要求", [target]);
  return pending ? t("正在提交制作任务…") : t("已提交制作任务，后台继续处理");
}

export function activityText(event, project) {
  return event.legacy ? actionText(event.action, event.target_id, event.approved, project) : event.text;
}
