---
name: video-production
description: 编排短视频全流程，在用户要求从灵感或长文制作分集视频、配音及成片时使用。
---

# 短视频制作流程

1. 从用户原文提取主题、角色动机、冲突、目标受众与限制。不足以确定时长、预算时先询问；用户委托自由创作时给出明确默认值。
2. 调用 create_project 保存原文与要求，再调用 submit_production(stage="script") 生成剧本候选。
   用户已有项目并明确选定另一题材时，create_project(switch_project=True) 在同一会话切换新项目，
   自动停止旧项目排队和运行任务，保留旧结果与费用，无需等待旧剧本完成或再次询问是否停止。
   不得只保存新策略后在旧项目提交新剧本。switch_required 是可继续提示，不是制作失败；
   用户已授权换题材时补上切换参数继续；后续“继续”沿用此前换方向授权，不回到旧项目提交。
   existing 表示相同需求已存在，按现有进度继续，不重复提交。
3. 任务在后台执行。用 inspect_project 查看状态，向用户展示候选，使用 confirm_production(action="script", target_id=候选ID) 选择用户确认的剧本。
   用户要求调整某个方案时，先查看候选 ID，再调用 revise_script(candidate_id=候选ID, feedback=具体修改要求, episode_numbers=[指定集数])；不指定集数则调整全部集。保留上一版及其他方案，提交后结束本轮，等待用户审阅新版并选择。不要用 submit_production(stage="script") 代替修订。
4. submit_production(stage="auto") 依次挖掘角色、场景、视觉隐喻和主题，生成关键参考图。此时停下等待用户确认。
5. 用户逐一确认参考图后再继续，生成全量变体及分镜；每集分镜也必须确认。
6. 生成包含镜头时长、动作、相机、声音、角色锚点和参考图的可执行提示词。
7. 按用户选择的集数调用 submit_production(stage="auto", episode_numbers=[...])，完成分段视频、配音及剪辑。
8. 返回实际任务状态和下载地址。失败说明原因，绝不宣称排队任务已完成，不自行跳过确认或付费重试。
9. 用户明确要求停止当前制作时调用 cancel_production。已经发出的生成请求可能仍产生费用，
   结果与待核实请求留在旧项目，不自动重发。

文本、图片、视频、语音模型由会话选择或成本路由配置决定；费用为保守预算估计。

## 策划与优化的交接

创作前读取 content-strategy，确定内容类型、平台、目标受众与交付承诺，保存 strategy 笔记。
已有剧本或实拍素材可从对应环节进入，不强制重写全部输入。
参考图与分镜使用 storyboard；提示词与生成失败优化使用 prompt-optimization，
Seedance 异步请求使用 seedance-generation；声音与字幕使用 audio-subtitles。
交付前使用 quality-review；标题、封面、发布时间方案和数据复盘使用 publishing-analytics。
每次交接读取 read_production_notes，保留设定、事实边界和用户确认，不能因批次切换重置故事。
切换题材后保存新策略，旧题材的剧本、笔记、确认和预算账本不迁移到新项目。
对用户修订，区分旁白微调、分镜整体修改、素材身份变化；整体结构进入视频制作后须新建版本。
只重做失败或受影响部分，先查原 task_id 和状态，不能用“优化”名义静默重复计费。
返回剧本/图片/视频/语音/字幕的实际文件引用与待验项目，不用模型描述替代观看结果。
