---
name: audio-subtitles
description: 规划配音、混音和字幕，在用户要求音视频音频提取、响度处理、字幕时间轴或声音优化时使用。
---

# 音频与字幕

使用用户上传素材的 filename；禁止猜测本地路径或访问工作区之外的文件。
通过 postprocess_media 调用 extract_audio、normalize_audio、mix_audio、subtitles。
mix_audio 必须提供已上传的 audio_file；字幕必须有 start、end、text，结束时间晚于开始时间。
需要语音合成时先确认台词、声音与目标集数，再 submit_production(stage="voice")。
字幕烧录前确认用户意图；返回实际产物地址及运行状态。

## 声音与字幕流程

已有视频添加或修改整集旁白时，先 inspect_project 获取各镜头 ID 与时长。
按镜头写入 update_episode_narration(episode_number, shots=[{shot_id, narration}, ...], subtitles="bilingual")。
保存后提交 submit_production(stage="edit", episode_numbers=[目标集], reexport=true)，后台生成缺失配音并合成。
保留当前项目、素材、镜头顺序和已生成片段；禁止为旁白字幕修改调用 create_project、revise_script 或 script/auto。
strategy 笔记不是实际镜头旁白；只有写入 narration 才能配音与生成对应字幕。区分文本已保存、任务已提交、导出已完成。
自然语言更换配音时，先 inspect_narration_voices，再 configure_narration_voice 配置音色、speed、pitch、vol。
每次重新查询目录，不沿用历史对话中的音色数量。按 voice_names/voice_ids 选择符合要求的声线；
不喜欢音色时优先换声线，不能只降低音调；可切换返回目录中已配置的语音模型。
支持指令的模型可传 instructions，其他模型不得虚构此能力。低沉可尝试降调、放慢，不保证获得沙哑质感。
用户明确重新配音时 regenerate=true；保留原旁白文字，随后 submit_production(stage="edit", reexport=true)。
用户无需提供内部音色编号。即使前文建议“在新版本配音”，仅改声音仍不得新建项目。
默认保留原镜头的音乐与环境声；修改配音不代表删除原音。用户明确去掉原音时才配置
preserve_original_audio=False，恢复时设 True，再提交 edit reexport；仅改混音无需重生成配音。
用户要切回历史项目时先 list_session_projects，再 switch_session_project，不要另建项目。

先区分原生视频声音与后期旁白，避免重复人声；沿用用户选择的声线，不虚构声音克隆授权。
按镜头时长控制旁白，每秒三汉字上限包含停顿，检查数字、专名、情绪和多角色归属。
字幕按意群断行，Start/End 使用秒，避免时间倒置、重叠、跨镜或重要画面遮挡；
后处理工具按给定时间轴处理；制作导出可调用本地 ASR 识别实际音轨及词时间戳，不承诺强制口型对齐。
明确单声道/立体声、采样率、目标响度与平台规格；未测量时不声称 LUFS 达标。
先听人声可懂度，再降低背景音乐和环境声。mix_audio 的 volume 是线性音量，不能写成 dB。
normalize_audio 使用 loudnorm；mix_audio 需要有音轨的视频和已上传背景音，短音乐可能循环。
SRT 与烧录字幕分别交付；烧录需要带字幕滤镜及中文字体的 FFmpeg，确认所需能力实际可用。
字幕字号和位置由媒体处理层按实际视频尺寸计算，不能沿用默认字幕画布或要求模型猜测像素。
成片 `subtitle_layout` 记录画幅、字号、安全边距和排版版本；中文、英文、双语共用自动换行与两行分页。
用户报告字号过大、字幕超出画面或裁切时，先 inspect_project 确认目标集与原成片。
调用 submit_production(stage="edit", episode_numbers=[目标集数], reexport=true) 复用片段和有效配音，
成功后更新成片；不对已烧录的成片再叠加一层字幕，也不重新生成视频。用户已要求修复时直接提交。
返回新成片、字幕与后台运行状态；缺少实际截图时仅说明已应用尺寸规则，不能声称已观看复检。
音乐来源、音效授权和声线使用权由用户提供证据；无证据标记待验，不能推定已授权。
音频降噪、自动 ducking、变声和精准强制对齐不在当前后处理工具内，只提供方案。
新原生对白使用 speech_plan；原片对白与剧本不符、ASR 错词和 TTS 质量问题必须分别判断。
重新合成不会替换原生视频对白；禁止用剧本文字伪造实际音轨字幕。
声音字幕问题局部优化，不阻断其他镜头和集数。15% 内配音超时可本地调速，更大超时通过 optimize
最多两轮修订旁白，保留原文与音频。原生对白不自动改写，优先局部 recheck_native_dialogue 或人工试听校准。
预览 quality_status=review 仍可播放，但须说明未解决的 quality_issues；本镜不可靠字幕可暂不显示。
export_issue 仅暂缓对应集，未知付费提交结果不可自动重试。下载已成功的语音结果只做 GET 恢复。
可选择 minimax-speech、minimax-speech-hd、qwen3-tts-flash、cosyvoice-v3-flash；先检查模型配置，
不声称未试听模型已优于现有模型，不把 TTS 更换当作原生视频对白的修复。
保存 quality 笔记中的试听问题、时间点及复核状态，不宣称未试听的音轨已经通过。
