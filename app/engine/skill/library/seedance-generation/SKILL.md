---
name: seedance-generation
description: 采用字节 Seedance 成熟技能的参考素材与异步任务工作流，按分集制作视频。
---

# Seedance 视频生成

上游：byted-seedance-video-generate（Apache-2.0）。本适配复用其输入模式和异步任务流程，
通过 ThinkReel 制作工具执行；上游来源与许可证见 SOURCES.md。不要直接执行付费脚本。

1. inspect_project 核实剧本、已确认素材及分镜。未确认时展示具体待确认项。
2. 首帧模式使用已批准的合成场景或角色图，保持人物比例、光线和空间。
   参考图模式最多使用四张图，不把它们当作四个连续镜头。首尾帧和视频/音频引用是上游能力，
   当前制作工具仅接入首帧或参考图，不能声称已经支持全部模式。
3. 每段提示词写清主体外观、一个连续动作、运镜、起始和结束状态，避免要求字幕或多镜头剪辑。
4. submit_production(stage="prompts", episode_numbers=[...]) 保存可检查的请求。
   再 submit_production(stage="video", episode_numbers=[...]) 按用户要求提交已确认分集。
5. inspect_project 区分排队、处理中、成功和失败；远端 task_id 留在镜头 remote 中。
   尚未完成的任务继续查询原 task_id，不重新创建；不自动重试付费 POST。
6. 成功后检查片段时长、参考主体和镜头连续性，再推进配音、剪辑。

模型能力、分辨率和时长以服务模型目录为准。费用由项目预算控制。
