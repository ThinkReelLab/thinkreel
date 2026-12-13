# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""用户错误文案与公开数据投影；不把异常字符串作为用户文案。

Public error wording and data projection; never use exception strings as user-facing messages.
"""
import json
import re
from uuid import uuid4

from app.utils.diagnostics import exception_details

DEFAULT_MESSAGE = "操作未完成，请稍后重试；已完成的内容会保留。"
RULES = (
    (r"请先对照原片并采用镜头候选，再合成成片", "请先对照原片并采用镜头候选，再合成成片"),
    (r"请等候选片段生成完成后再采用", "请等候选片段生成完成后再采用"),
    (r"当前作品没有可采用的镜头候选", "当前作品没有可采用的镜头候选"),
    (r"连续动作复核发现问题|连续动作复核未通过",
     "连续动作或终态造型复核发现问题。请在候选预览查看对应镜头和检查依据；已生成的内容仍可对比。"),
    (r"终态参考图已改变，旧视频需重新复核",
     "终态参考图已更新。请按当前参考重做镜头，再核对候选；旧版仍可预览。"),
    (r"当前要求连续变化|连续动作需要动态视频方案",
     "本镜要求连续变化，请使用动态视频重做。静图蒙太奇不能呈现中间动作。"),
    (r"群像或角色原图版本已变更，请查看当前素材后再确认", "群像或角色原图版本已变更，请查看当前素材后再确认"),
    (r"参考图版本已变更，请查看当前图片后再确认", "参考图版本已变更，请查看当前图片后再确认"),
    (r"^群像当前无法按最新版更新", "群像当前无法按最新版更新，请检查角色原图是否都已确认，或处理已提交的群像任务"),
    (r"^群像当前无法单独复核", "群像当前无法单独复核，请检查是否仍使用已确认的最新版角色原图"),
    (r"^当前群像已完成独立复核", "当前群像已完成独立复核，请按画面差异修改或重建"),
    (r"局部重绘未能可靠定位修改区域",
     "局部重绘未能可靠定位修改区域，尚未提交新图。请在参考素材区缩小修改范围，或导入已修正的图片。"),
    (r"局部重绘图片被供应商拒绝",
     "局部重绘未通过图片服务的内容检查。请调整修改说明，或导入已修正的图片；原图已保留。"),
    (r"尚未通过与当前角色原图的对照|群像尚未通过当前角色原图的对照|群像角色名单无效|需先生成或归档角色",
     "群像尚未通过当前角色原图的对照。请在参考素材区查看群像的复核结果，处理后再继续。"),
    (r"群像复核需要支持图片输入",
     "群像复核需要支持图片输入的文本模型。请在制作设置中切换模型后继续。"),
    (r"群像重建需要支持参考图输入|需要支持实图输入的 Seedream",
     "群像重建需要支持参考图输入的图片模型。请在制作设置中切换模型后继续。"),
    (r"^分镜参考图与确认内容不一致",
     "分镜参考图与确认内容不一致。请在质检区选择「修复参考图并复查」；分镜与已完成内容保留。"),
    (r"^新参考图尚未通过画面复核",
     "新参考图尚未通过画面复核。请查看质检区的对应素材和检查依据；原图与分镜保留。"),
    (r"^修复分镜参考图需要支持图片输入",
     "修复分镜参考图需要支持图片输入的文本模型复核。请在制作设置中选择可用的视觉模型后继续。"),
    (r"分镜文本请求遇到模型服务网关超时",
     "分镜文本请求遇到模型服务网关超时，原稿已保存；请使用本集分镜恢复入口。"),
    (r"分镜文本请求遇到模型服务异常",
     "分镜文本请求遇到模型服务异常，原稿已保存；请使用本集分镜恢复入口。"),
    (r"请确认重试该分镜文本可能再次计费",
     "重新生成可能再次计费，请确认后再操作。"),
    (r"分镜文本请求未返回可确认结果",
     "分镜文本请求未返回可确认结果，原稿已保存；请使用本集分镜恢复入口。"),
    (r"分镜恢复输入已改变",
     "分镜恢复输入已改变，无法重试原请求；本次未提交新请求，原草稿已保留。"),
    (r"参考素材画面计划需处理；已通过的素材可先生成",
     "参考素材画面计划需处理；已通过的素材可先生成。请查看待处理素材。"),
    (r"项目创建后画幅、时长和声音方案固定",
     "当前项目的制作参数已固定，请刷新页面同步实际设置后继续对话；如需修改镜头时长、画幅或声音方案，请新建项目。"),
    (r"参考图画面计划仍有明确冲突|参考图片修复画面计划有冲突|修复响应缺少结构化单帧计划",
     "参考图计划经自动修订仍有冲突，已保留原素材与问题记录。请调整该素材的主体、场景或固定特征后继续；本次尚未提交新的图片请求。"),
    (r"草稿已保存，尚未通过验收",
     "剧本尚未通过验收，请查看剧本草稿中的具体问题；原稿和已完成修改已保留。"),
    (r"旧参考图优化方案已停用",
     "旧参考图优化方案已停用，已保存图片保留。请在镜头处理面板点击按项目风格重新优化；本次未提交新的生成请求。"),
    (r"写实人像优化需要",
     "写实人像优化支持同账号的 Seedream 5.0 Flash 或 Pro 文生图模型。请在制作设置中选择已配置的图片模型；ep-* 接入点须声明正确的底层版本。也可导入当前视频账号可用的人像资产；本次未调用模型。"),
    (r"请确认自动优化参考图|自动继续制作前需要优化本镜头全部被拒参考图",
     "自动优化可能产生模型费用，请确认后处理本镜头全部问题参考图；原图和已完成内容保留。"),
    (r"参考图仍是已拒绝版本",
     "参考图仍是已拒绝的版本，本次未重新提交。请在镜头处理面板替换该参考图，再继续制作。"),
    (r"参考图自动修复已停止",
     "参考图自动修复已停止：当前输入没有可用的新替代图，请在镜头处理面板更换参考图；已完成内容保留。"),
    (r"供应商未能定位可自动更换的参考图",
     "供应商未能定位可自动更换的参考图，请在镜头面板选择合适的替代图。"),
    (r"参考图请求结果待核实",
     "参考图请求结果待核实；核实前不会再次提交，已完成内容保留。"),
    (r"原视频任务已终止，参考图未通过供应商检查",
     "原视频任务已终止，参考图未通过供应商检查；请在镜头处理面板查看替换选项。"),
    (r"InputImageSensitiveContentDetected\.PrivacyInformation|input image.*real person",
     "视频参考图因真人信息检查被拒绝，没有创建视频任务。请在镜头处理面板查看并替换该参考图，再继续制作。"),
    (r"PrivacyInformation|input image.*may contain real person|参考图被识别为可能包含真人",
     "视频参考图被识别为可能包含真人，供应商已拒绝提交。请在素材区更换对应参考图后再试；已完成内容会保留。"),
    (r"音轨或字幕超出",
     "音轨或字幕超出本集时长，请调整开始和结束时间；原成片已保留。"),
    (r"有旁白的镜头必须先生成语音",
     "镜头缺少可复用的配音。请先完成配音，或将基础声音改为原视频片段声音或静音后再合成；原成片已保留。"),
    (r"旁白节拍|配音时间窗无效|字幕时间轴|静默字幕",
     "镜头的旁白或字幕时间轴未通过检查，请检查对应镜头的文字与起止时间；原稿和已完成内容已保留。"),
    (r"自动优化文本结果待核实",
     "上次分镜优化的文本请求未收到完整结果，本次已停止，未重复调用审稿或生成视频。请核实原请求；确认可能再次计费后才能重试。"),
    (r"分镜结构经两轮自动纠正|连续动作镜头|首镜不能延续",
     "分镜衔接未通过检查，请继续制作以重新修正；已完成的素材会保留。"),
    (r"media not accessible|image_url.*403|参考图片访问链接已失效|参考图片文件校验失败",
     "视频服务无法读取参考图片。请恢复图片访问后再重试，已生成的内容会保留。"),
    (r"生成前检查缺失或内容已改变",
     "镜头内容更新后需要重新检查，系统会重新校验后继续制作。"),
    (r"生成前问题尚未解决",
     "生成前问题尚未解决，原任务已保留，本次未重新生成；请查看镜头的优化建议。"),
    (r"自动优化未取得有效进展",
     "镜头自动修订未通过检查，系统已停止重复请求。请查看对应镜头的具体问题；已完成内容会保留。"),
    (r"自动优化达到本任务轮数上限",
     "自动优化已达到本次处理上限，请查看保存的镜头问题并调整制作方案。"),
    (r"参考图片经两轮自动适配|参考图片自动适配未产生有效修改",
     "参考图片自动适配未完成，请调整该素材描述或导入参考图后继续；已完成素材会保留。"),
    (r"剧本修改的分集结构经两轮自动纠正",
     "剧本修改范围经自动纠正仍不符合要求，请缩小修改范围后重试；原稿和已完成分集已保留。"),
    (r"参考容量|人物参考数量|模型只能接收|未绑定的人物|参考能力|能力调整|分镜模型能力自动调整",
     "分镜参考与当前视频模型不兼容，请在分镜工作台调整拍法或模型后继续。"),
    (r"原生对白|原生台词|后期台词|后期配音仅支持|speech_plan|声音计划|逐句台词|说话角色|旁白说话人|画内对白|人物说话|剧情描述可能包含未登记对白",
     "分镜对白与当前声音方案不匹配，请在分镜工作台调整声音方案后重新确认。"),
    (r"(?:Input|Output)(?:Text|Image)SensitiveContentDetected|(?:input|output) (?:text|image) may contain sensitive|图片.*内容审核|参考图片被供应商拒绝",
     "参考素材的描述或图片未通过内容检查，请调整素材描述或导入参考图片后继续。"),
    (r"余额不足|insufficient[ _-]?(?:balance|credit|quota)|not enough (?:balance|credit)|Arrearage",
     "模型账户余额不足，请补足余额后继续；已完成的内容会保留。"),
    (r"预算不足|预算不能低于",
     "项目预算不足，请提高预算或调整制作方案。"),
    (r"HTTP\s*40[13]|invalid[_ -]?(?:api[_ -]?)?key|authentication|unauthorized",
     "模型服务认证失败，请检查 API Key 和访问权限后重试；已完成的内容会保留。"),
    (r"HTTP\s*429|rate[_ -]?limit|too many requests",
     "模型服务请求过于频繁，请稍后重试；已完成的内容会保留。"),
    (r"供应商请求超时|供应商连接失败",
     "模型服务连接中断，提交结果可能未确认。请先查看已有任务，再决定是否重新提交。"),
    (r"无法查询原任务|关联已有任务编号|补录供应商任务编号|请先补录供应商任务编号",
     "原任务编号缺失，请关联已有任务，或确认提交结果未知时重新提交的风险后重试。"),
    (r"待核实|结果待确认|提交结果未确认|原请求结果|重复付费",
     "生成结果待确认，请先核实已有结果，再决定是否重新生成，避免重复付费。"),
    (r"项目有任务执行中|正在响应|制作任务执行中|该操作尚未成功完成",
     "当前操作正在处理中，请等待完成或刷新状态后再操作。"),
    (r"项目已进入视频制作|剧本已选择",
     "当前版本已进入制作，请创建新项目版本后修改。"),
    (r"请先确认全部参考素材，再生成分镜",
     "请先确认全部参考素材，再生成分镜。"),
    (r"所选分集没有待生成的分镜",
     "所选分集没有待生成的分镜，请刷新项目后查看。"),
    (r"请先生成或导入|请确认全部素材|素材未确认",
     "请先准备并确认参考素材，再继续制作。"),
    (r"请明确确认.*再次计费|allow_paid_retry",
     "重新生成可能再次计费，请确认后再操作。"),
    (r"文本输出截断|输出截断",
     "模型返回的内容不完整，原响应和已完成内容已保留；请调整文本模型的输出额度后继续制作。"),
    (r"ScriptOptions 返回结构不符合",
     "剧本初稿返回内容未通过结构校验，原响应已保留；请查看文本恢复入口。"),
    (r"validation errors?|extra_forbidden|返回结构不符合",
     "内容处理未完成，请调整要求或稍后重试。"),
    (r"素材下载只支持公共 HTTPS|拒绝下载内网|素材重定向",
     "参考图片无法导入，请使用公开可访问的 HTTPS 图片地址。"),
    (r"文件路径必须位于|输入媒体不存在|附件不存在|文件不存在",
     "素材不可用，请重新选择或上传文件。"),
    (r"事件游标超出|MessageId 与 RequestId|同一幂等键|同一请求",
     "操作状态已变化，请刷新后重试。"),
)
SAFE_MESSAGES = {
    "请在任务记录继续本镜头的原重做任务。",
    "重做适用于已保存的视频片段；未完成镜头请使用生成或重试",
    "带画内对白的镜头不能使用阶段图片蒙太奇，以免破坏口型",
    "请先明确本镜声音方案，再使用阶段图片蒙太奇",
    "蒙太奇需要本镜已确认的主体参考图",
    "蒙太奇需要支持参考图的 Seedream 图片模型",
    "镜头太短，无法清楚呈现所有蒙太奇阶段",
    "每个蒙太奇阶段必须有不同的主体轮廓和背景变化",
    "指定的镜头编号不存在或重复",
    "当前分集还没有分镜",
    "目标镜头已有视频或待核实的任务；请先恢复原任务，或保留原片并重做视频新版本",
    "请先确认分镜，再单独修改视频提示词",
    "镜头修改结果与指定范围不符，原稿已保留",
    "镜头修改包含未授权字段，原稿已保留",
    "没有可保存的镜头修改，原稿已保留",
    "未能唯一定位参考素材，请核对素材名称",
    "方向初稿修改未通过检查，原稿已保留。请核对修改范围后再提交。",
    DEFAULT_MESSAGE, *(message for _, message in RULES),
    "输入信息不符合要求，请检查后重新提交。",
    "当前操作暂时无法执行，请刷新项目状态后重试。",
    "项目、任务或文件不存在。",
    "请先登录或检查连接设置。",
    "本轮对话处理步骤已达到上限。请查看项目进度后发送新消息继续。",
    "运行被中断。请查看项目状态后发送新消息继续。",
    "这条消息未完成处理，请在当前会话继续。",
    "服务暂时不可用，请稍后重试。",
}
DIAGNOSTIC_TEXT = re.compile(
    r"供应商|HTTP\s*\d{3}|Traceback|Error:|Exception|api[_ -]?key|access[_ -]?token|"
    r"Bearer\s|Request\s*id|错误码|request_id|task_id|FFmpeg|ffprobe|max_tokens|"
    r"validation errors?|extra_forbidden|input_value|OutputImageSensitiveContentDetected|"
    r"Seedream|Seedance|MiniMax|DeepSeek|OpenAI|langgraph|langchain|"
    r"https?://|/(?:Users|var|tmp|home)/", re.I)
PRIVATE_KEYS = {"raw_msgs", "text_cache", "diagnostic_fields", "error_location", "traceback",
                "error_type", "supplier_request_id", "error_code", "error_message", "account_signature",
                "reference_request", "reference_request_history"}
ERROR_PRIVATE_KEYS = {"code", "request_id", "method", "http_status", "url", "model",
                      "provider", "model_id", "api_host", "api_path", "endpoint",
                      "base_url", "response", "request", "headers", "body", "task_id"}


def public_error(value):
    """只返回固定文案；未知错误不回显任何原文。

    Return fixed messages only; unknown errors never echo original text.
    """
    # #region debug-point C:script-public-error
    import os
    if os.getenv("THINKREEL_DEBUG_SCRIPT") and ("草稿已保存" in str(value) or "剧本尚未" in str(value)):
        try:
            import json
            import urllib.request
            urllib.request.urlopen(urllib.request.Request(os.environ["THINKREEL_DEBUG_SCRIPT"], data=json.dumps({"sessionId": "script-review-deadlock", "runId": os.getenv("THINKREEL_DEBUG_RUN", "pre"), "hypothesisId": "C", "location": "public_errors:classification", "msg": "[DEBUG] acceptance classification", "data": {"known_safe": str(value) in SAFE_MESSAGES, "sample": str(value)[:160]}}).encode(), headers={"Content-Type": "application/json"}), timeout=1).close()
        except Exception:
            pass
    # #endregion
    fields = getattr(value, "diagnostic_fields", {})
    # Codes are authoritative even when the provider's human-readable message changes.
    if isinstance(fields, dict) and fields.get("error_code"):
        classified = public_error(str(fields["error_code"]))
        if classified != DEFAULT_MESSAGE:
            return classified
    fields = getattr(value, "diagnostic_fields", {})
    text = str(value)
    if fields:
        text += " " + str(fields.get("error_code") or "") + " " + str(fields.get("error_message") or "")
    if text in SAFE_MESSAGES:
        return text
    track = re.fullmatch(r"音轨 (\d{1,2}) (不是有效音频|素材开始位置超出音频时长)", text)
    if track:
        return (f"音轨 {track[1]} 无法读取声音，请重新上传有效的 MP3、WAV 或 M4A 文件；原成片已保留。"
                if track[2] == "不是有效音频" else
                f"音轨 {track[1]} 的素材开始位置超出音频时长，请减小素材开始秒数；原成片已保留。")
    if re.fullmatch(r"音轨 \d{1,2} (?:无法读取声音，请重新上传有效的 MP3、WAV 或 M4A 文件|"
                    r"的素材开始位置超出音频时长，请减小素材开始秒数)；原成片已保留。", text):
        return text
    timeline = re.fullmatch(r"(?:分镜时间轴经两轮纠正仍未通过：)?"
                            r"镜头 (\d{1,5}) (?:旁白节拍[^\n]*|当前配音时间窗无效[^\n]*|"
                            r"字幕时间轴无效[^\n]*|存在两份不同的静默字幕时间轴[^\n]*|静默字幕原稿[^\n]*)", text)
    if timeline:
        return (f"镜头 {timeline[1]} 的旁白或字幕时间轴未通过检查。请核对该镜头的文字与起止时间；"
                "原稿和已完成内容已保留。")
    if re.fullmatch(r"镜头 \d{1,5} 的旁白或字幕时间轴未通过检查。请核对该镜头的文字与起止时间；"
                    r"原稿和已完成内容已保留。", text):
        return text
    binding = re.fullmatch(
        r"(?:分镜模型能力自动调整(?:未通过，原分镜已保留：|未产生有效修改，已停止重复请求，原分镜已保留：))?"
        r"镜头 (\d{1,5}) 画面出现未绑定的人物：[^；\n]+；不能只删除人物参考而保留原多人画面", text)
    if binding:
        return (f"镜头 {binding[1]} 的画面人物未绑定参考。请检查该镜头的画面、机位及起止状态，"
                "为出镜人物绑定参考，或改为符合模型参考容量的拍法；原分镜和已完成内容已保留。")
    if re.fullmatch(
        r"镜头 \d{1,5} 的画面人物未绑定参考。请检查该镜头的画面、机位及起止状态，"
        r"为出镜人物绑定参考，或改为符合模型参考容量的拍法；原分镜和已完成内容已保留。", text):
        return text
    capacity = re.fullmatch(
        r"(?:分镜模型能力自动调整(?:未通过，原分镜已保留：|未产生有效修改，已停止重复请求，原分镜已保留：))?"
        r"镜头 (\d{1,5}) 时长 \d{1,5} 秒，绑定 (\d{1,5}) 个人物，"
        r"兼容该时长的模型最多支持 (\d{1,5}) 张参考，"
        r"没有同供应商且单价不增加的兼容模型；请调整单人拍法或选择支持多人参考的模型", text)
    if capacity:
        return (f"镜头 {capacity[1]} 绑定了 {capacity[2]} 个人物参考，当前可用模型最多支持 "
                f"{capacity[3]} 张参考。请减少同镜出镜人物或选择支持更多参考的模型；"
                "原分镜和已完成内容已保留。")
    if re.fullmatch(
        r"镜头 \d{1,5} 绑定了 \d{1,5} 个人物参考，当前可用模型最多支持 \d{1,5} 张参考。"
        r"请减少同镜出镜人物或选择支持更多参考的模型；原分镜和已完成内容已保留。", text):
        return text
    duration = re.match(r"配音实测 (\d{1,5}(?:\.\d{1,3})?) 秒，超过镜头可用的 (\d{1,5}(?:\.\d{1,3})?) 秒", text)
    if duration:
        return f"配音实测 {duration[1]} 秒，超过镜头可用的 {duration[2]} 秒。请缩短旁白或调整镜头时长。"
    if re.fullmatch(r"镜头 \d{1,5}(?:、\d{1,5})* 的旁白仍超时，自动压缩未通过验收。请修改这些镜头的旁白后继续；已完成内容会保留。", text):
        return text
    narration = re.fullmatch(
        r"镜头 (\d{1,5}(?:、\d{1,5})*) 的旁白自动压缩仍未通过验收；已保留修改进度，请修改对应旁白后继续", text)
    if narration:
        return f"镜头 {narration[1]} 的旁白仍超时，自动压缩未通过验收。请修改这些镜头的旁白后继续；已完成内容会保留。"
    for pattern, message in RULES:
        if re.search(pattern, text, re.I):
            return message
    return DEFAULT_MESSAGE


def log_failure(logger, error, *, error_id=None, **context):
    from app.model.call_logging import production_context
    from app.config.logging_config_loader import request_id_var
    identifier = error_id or uuid4().hex
    logger.error("操作失败 %s", json.dumps({
        "error_id": identifier, "request_id": request_id_var.get(),
        **production_context.get(), **context, **exception_details(error)}, ensure_ascii=False))
    return identifier


def public_payload(value, *, error_context=False):
    """投影历史或新数据，不修改存储、恢复状态或模型配置。

    Project historical or new data without changing storage, recovery state or model configuration.
    """
    if isinstance(value, list):
        return [public_payload(item, error_context=error_context) for item in value]
    if not isinstance(value, dict):
        return value
    failure = error_context or value.get("failed") is True or value.get("status") in {"failed", "invalid"} or value.get("kind") in {
        "content_rejected", "submission_unknown"}
    result = {}
    for key, item in value.items():
        if key == "account_signature" or key.endswith("/account_signature"):
            continue
        # 产物历史采用路径增量，不能只过滤普通字典中的 error 字段。
        # Artifact history uses incremental paths; filtering only error fields in ordinary dictionaries is
        # insufficient.
        if "/error/" in key:
            if key.rsplit("/", 1)[-1] in ERROR_PRIVATE_KEYS | PRIVATE_KEYS:
                continue
            if key.endswith("/message") and isinstance(item, str):
                result[key] = public_error(item)
                continue
        if key.endswith("/error"):
            result[key] = public_payload(item, error_context=True) if isinstance(item, dict) else public_error(item)
            continue
        if key in PRIVATE_KEYS:
            continue
        if error_context and key in ERROR_PRIVATE_KEYS:
            continue
        if error_context and key == "message" and isinstance(item, str):
            result[key] = public_error(item if item in SAFE_MESSAGES else
                                       f"HTTP {value.get('http_status', '')} {value.get('code', '')} {item}")
            continue
        if key in {"error", "stream_error"}:
            result[key] = (public_payload(item, error_context=True) if isinstance(item, (dict, list))
                           else public_error(item) if item else item)
        elif key == "background_errors" and isinstance(item, dict):
            result[key] = {name: "服务暂时不可用，请稍后重试。" for name in item}
        elif key == "issues" and isinstance(item, list):
            result[key] = [public_error(issue) if isinstance(issue, str) and DIAGNOSTIC_TEXT.search(issue)
                           else public_payload(issue, error_context=error_context) for issue in item]
        elif key == "response_content" and isinstance(item, str) and (
                failure or value.get("stream_status") == "failed"):
            result[key] = public_error(item)
        elif key in {"message", "reason", "notice", "detail", "revision_note"} and isinstance(item, str) and (
                failure or DIAGNOSTIC_TEXT.search(item)):
            result[key] = public_error(item) if item else item
        elif key == "content" and isinstance(item, dict) and value.get("role") == "assistant":
            result[key] = public_payload(item, error_context=failure or value.get("stream_status") == "failed")
        else:
            result[key] = public_payload(item, error_context=error_context or key in {"audio_issue", "export_issue"})
    if value.get("status") == "failed" and value.get("error") and value.get("id"):
        result["error_id"] = value.get("error_id") or value["id"]
    return result


def public_event(event):
    result = public_payload(event)
    if event.get("type") == "RUN_ERROR":
        result["message"] = public_error(event.get("message", ""))
        result.pop("error", None)
        external = event.get("external") or {}
        identifier = external.get("error_id")
        result["external"] = {"error_id": identifier} if isinstance(identifier, str) and re.fullmatch(
            r"[a-f0-9]{32}", identifier) else {}
    elif event.get("type") == "TOOL_CALL_RESULT":
        if event.get("toolCallStatus") == "Error":
            result["delta"] = public_error(event.get("delta", ""))
        else:
            try:
                result["delta"] = json.dumps(public_payload(json.loads(event.get("delta", ""))), ensure_ascii=False)
            except (ValueError, TypeError):
                if DIAGNOSTIC_TEXT.search(str(event.get("delta", ""))):
                    result["delta"] = DEFAULT_MESSAGE
    return result
