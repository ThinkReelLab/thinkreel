# 制作 API

所有业务接口使用 **POST**。除 `/health` 外均以 `/api` 开头，请求字段使用大驼峰；兼容旧 snake_case 输入，返回值与 SSE 保持原格式。首页、Swagger 和 OpenAPI 文档入口使用框架 GET。每个接口有 `summary`/`description`，请求参数有字段说明，可在 `/docs` 查看。

配置 `API_TOKEN` 后携带 `Authorization: Bearer TOKEN`。提交任务和后处理必须携带 `Idempotency-Key`；换一个键才是新的提交意图，不能在改变内容后复用旧键。

视频任务失败时，快照中对应镜头的 `remote.error` 保留供应商 `code/message`，
任务 `error` 返回集号、镜头编号及可读原因。例如 MiniMax `1008 / insufficient balance`
提示供应商账户余额不足；项目预算不会为供应商账户充值。
旧任务可能只有 `failed`，可用 `PYTHONPATH=. .venv/bin/python scripts/inspect_video_failure.py TASK_ID`
只读查询已有 MiniMax 任务；该命令不重新提交视频、不修改项目。

`POST /health` 无需鉴权。Worker 完成成功的队列检查后返回 200，正文包含 `status: "ok"`、`worker: "single"`、`worker_ready: true`。启动尚未就绪、调度检测到存储异常正在退避重试、或 Worker 已停止时返回 503、`status: "unavailable"`、`worker_ready: false`；`error` 仅返回异常类型，不包含连接串或凭证。存储恢复后的成功检查会自动恢复 200。

```bash
curl -sS http://127.0.0.1:8000/api/projects \
  -H 'Content-Type: application/json' \
  --data-binary @examples/brief.json
```

将返回的项目 `id` 用于后续接口：

```bash
curl -sS http://127.0.0.1:8000/api/projects/PROJECT_ID/jobs \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: script-v1' \
  -d '{"Stage":"script","EpisodeNumbers":[]}'
```

| 方法与路径 | 内容 |
| --- | --- |
| `POST /models` | 可选模型、报价、密钥是否配置及视频规格，不返回密钥 |
| `POST /projects` | 创建项目，结构参考 `examples/brief.json` |
| `POST /projects/list`、`POST /projects/{id}` | 制作项目列表与完整快照 |
| `POST /projects/{id}/clone` | 将制作要求复制为新项目 |
| `POST /projects/{id}/next` | 返回下一可执行阶段，或等待用户确认的原因 |
| `POST /projects/{id}/budget` | 已弃用；`{"BudgetCny":200}` 仅更新旧兼容字段，不限制制作费用 |
| `POST /projects/{id}/scripts` | 导入 `ScriptCandidate` 并选中 |
| `POST /projects/{id}/scripts/select` | `{"CandidateId":"候选ID"}` |
| `POST /projects/{id}/scripts/revise` | 按要求修订候选，返回后台任务；需 `Idempotency-Key` |
| `POST /projects/{id}/assets/{asset_id}/reference` | `{"Url":"公开可访问的HTTPS图片URL"}` |
| `POST /projects/{id}/assets/{asset_id}/decision` | `{"Approved":true,"Feedback":""}` |
| `POST /projects/{id}/episodes/{number}/storyboard` | `{"Shots":[...]}`；修改后需重新确认 |
| `POST /projects/{id}/episodes/{number}/decision` | 确认/拒绝当前集分镜 |
| `POST /projects/{id}/episodes/{number}/shots/{shot_id}/narration` | `{"Narration":"缩短后的旁白"}`，保留视频，清除该镜头配音和该集成片 |
| `POST /projects/{id}/jobs` | `{"Stage":"video","EpisodeNumbers":[1,2]}` |

会话快照新增 `production_estimate`：`total_cny` 为已提交费用加剩余制作预估，
`committed_cny` 为已提交费用，`remaining_cny` 和 `remaining_by_kind` 为待提交制作预估及
`image/video/speech/text` 分项。`partial=true` 表示 `unknown` 中的素材数量或模型报价未确定；
界面显示 `≥`，其余显示 `≈`。`assumptions` 记录 `narration`（按时长估算旁白字数）和
`text`（按预计生成、首轮审稿次数和配置输出额度保守估算）。
项目没有金额上限；历史 `BudgetCny` 字段不再拦截提交，也不用于制作预估。

估价链路：制作要求与实际素材/分镜 → 统一模型目录选择与报价 → 已提交费用 + 尚未提交的
图片、视频、配音、文本工作 → 会话快照 `production_estimate` → 项目制作预估展示。
离线验证可运行 `.venv/bin/python -m scripts.verify_production_estimate`，无需调用供应商。

批量确认参考素材使用 `POST /api/sessions/{id}/actions`：

```json
{"Action":"assets_confirm","AssetIds":["character-1","scene-1"],"RequestId":"approve-references-v1"}
```

`AssetIds` 必须为 1–100 个不重复的当前项目素材 ID，整批参考图片必须已生成或导入。
校验全部通过后一次保存；未就绪或不存在的素材会使整批失败，不部分确认。
已确认素材会跳过，不重复修改分镜；相同 `RequestId` 支持重放。
项目有运行任务或已进入音视频制作时不可确认。
界面“批量确认”自动提交全部已生成且待确认的素材，未生成项保持待确认。
制作页底部在参考素材待确认时保留明确入口：列出尚未确认的素材，可点击“查看待确认素材”定位首项，或“确认剩余参考素材”提交上述批量确认操作。确认全部素材后恢复“继续制作所选集”；确认素材本身不提交付费制作任务。
离线接口与数据库验证：`.venv/bin/python -m scripts.verify_batch_asset_confirmation`。
| `POST /projects/{id}/jobs/list`、`POST /jobs/{job_id}` | 任务状态、事件、错误及后处理结果 |
| `POST /jobs/{job_id}/cancel` | 在镜头/阶段边界取消本地任务 |
| `POST /jobs/{job_id}/retry` | `{"AllowPaidRetry":false}`，默认仅复用已知断点 |
| `POST /projects/{id}/recover-video` | 补录未知提交的远程任务 ID |
| `POST /projects/{id}/episodes/{number}/shots/{shot_id}/check` | `{"TaskId":null}` 查询原任务；未知提交可填任务编号，成功后保存原片段，不提交新视频 |
| `POST /projects/{id}/episodes/{number}/shots/{shot_id}/retry` | `{"AllowPaidRetry":true}` 且带 `Idempotency-Key`，先查原任务，仅确认失败后重新生成当前镜头 |
| `POST /projects/{id}/episodes/{number}/shots/{shot_id}/generate` | 带 `Idempotency-Key`，单镜头排队生成；已有任务复用，已完成片段保留 |
| `POST /projects/{id}/postprocess` | 音视频后处理任务，返回 202 |
| `POST /files` | multipart `File` 上传素材，返回文件 ID |
| `POST /files/{filename}` | 下载素材、成片或字幕二进制 |
| `POST /files/{filename}/resolve` | 鉴权后签发预览 URL、过期时间与 MIME，本地缺失时恢复 |
| `POST /projects/{id}/artifacts` | 返回初始产物快照与不可变增量历史 |
| `POST /projects/{id}/notes` | `{"Kind":"quality","Content":"质检正文"}`；类型为 strategy/prompt_review/quality/publishing/analytics |
| `POST /projects/{id}/notes/list` | 返回项目策划、质检及发布复盘正文 |

分镜中的 `narration_timing` 返回保守语速与停顿估算、风险及局部修订原文；
`voice.seconds`/`voice.duration_status` 返回实际音频时长及是否超时。
估算超限允许保存和审阅；实测超时会暂停自动导出，缩短对应旁白后继续制作即可只重配该镜。
保存相同旁白不清除产物，提交结果待核实的配音须先核实才能修改。

`stage` 可选：`auto`、`script`、`discover`、`references`、`variants`、`storyboard`、`prompts`、`video`、`voice`、`edit`、`optimize`。`auto` 自动推进到下一个人工确认点或完成成片。`script`、`discover`、`references`、`variants` 属于全剧，不能限定分集；省略 `episode_numbers` 时处理所有已选剧本分集。`postprocess` 使用专门接口。
`auto`、`video` 和 `optimize` 可使用 `RepairRejectedReferences:true` 允许为已定位的被拒参考图生成替代图；
省略该字段仍可自动复用已验证的替代图，不为换图发起付费模型调用。

已保存的视频可按当前模型重做：片段面板提供“按当前模型重做片段”，分集卡片提供
“按当前模型重做本集”。重做创建独立的视频新版本并切换到该版本，继承已确认剧本、
分镜、参考素材和有效配音，只重新生成目标片段，完成后自动合成该集声音与字幕。
原作品及其账本保留，可用“会话项目”切回；新版本账本只记录新增费用。
单片段所在集仍有未完成镜头时，先保存新版片段，其他镜头完成后再合成。

```bash
curl -X POST "$BASE/api/sessions/$SESSION/actions" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"Action":"video_remake","TargetId":"已保存镜头ID","EpisodeNumbers":[1],"VideoModelId":"seedance-pro","VideoResolution":"720p","VideoAmbientAudio":true,"AllowPaidRetry":true,"RequestId":"remake-clip-v1"}'
```

`TargetId` 和 `VideoShotIds` 均为空时重做 `EpisodeNumbers` 内各集的全部片段；所有目标片段须已保存，
未完成片段继续使用生成或失败重试。先通过 `/sessions/{id}/models` 保存模型选择，
重做参数必须与当前会话选择一致。原项目必须没有排队/运行中的任务或未核实请求；
新模型须支持原画幅、镜头时长、参考与声音方案。重做会产生视频生成及必要的检查费用，
仅重新合成声音与字幕仍使用 `Action=export`，不会重新生成视频。

要在同一集批量改拍法，从「视频片段」点击「批量修改拍法」，选择至少两个已保存的片段，
填写共用拍法，也可以为某一镜补充要求。API 使用同一个 `video_remake` 操作：

```bash
curl -X POST "$BASE/api/sessions/$SESSION/actions" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"Action":"video_remake","EpisodeNumbers":[1],"VideoShotIds":["shot-1","shot-3"],"Feedback":"压缩时间，清楚呈现连续变化。","VideoShotNotes":{"shot-3":"结尾留两秒展示终态。"},"VideoModelId":"seedance-pro","VideoResolution":"720p","AllowPaidRetry":true,"RequestId":"revise-shots-1-3"}'
```

`VideoShotIds` 只接受指定集内的已保存镜头，不能与 `TargetId` 同用。系统为选中镜头
生成候选，保留原片用于逐镜对比。所有候选保存后，可用 `Action=video_revision_adopt`、
`TargetId` 为这批候选的生成任务 ID 来一起采用。其余片段齐备时，采用会触发本集合成。

重做面板可在提交前选择环境声音。`VideoAmbientAudio` 省略时继承原项目，
显式 `true` 要求模型支持原生音轨，显式 `false` 关闭环境声音需求；
原生对白开启时仍会生成对白音轨。该选项只作用于新版本，原项目与旧视频不变。
后期配音与环境声音独立；环境声音包括分镜指定的场景声与动作音效，
背景音乐需使用真实音频素材添加后期音轨。已有无声视频不能靠切换设置或重新播放补出声音。

已完成镜头的分集可使用 `POST /api/projects/{id}/episodes/{number}/editing` 编辑成片，
需 `Idempotency-Key`。UI 入口在成片播放器下方的「编辑声音与字幕」。
该接口返回 202 后台任务；通过 `POST /api/jobs/{id}` 查询状态，成功后 `output` 为新成片。
处理失败时任务为 failed，旧成片及已保存的编辑方案保留。

```json
{
  "SourceAudio": "existing",
  "SourceVolume": 1,
  "Tracks": [{
    "File": "已上传音频的文件名.wav", "Name": "环境音",
    "Volume": 0.2, "Start": 2, "End": 10, "Offset": 0,
    "Loop": true, "Fade": 0.3
  }],
  "Subtitles": "custom",
  "Bilingual": true,
  "Cues": [{
    "Start": 2, "End": 5,
    "Text": "有东西在上升\nSomething is rising."
  }]
}
```

音频先通过 `POST /api/files` 的 `File` multipart 字段上传（MP3/WAV/M4A）。
`SourceAudio=existing` 沿用镜头当前声音方案及已有配音；`original` 仅取原视频片段音轨；
`mute` 静音基础音轨，但仍播放新添加的音轨。音量为线性倍率（1=100%），最大 2。
每条音轨的 `Start/End` 是本集时间轴，`Offset` 是音频素材内的起点；短音频默认播放一次，
勾选 `Loop` 才循环。`Fade` 为每端淡入淡出秒数。最多 16 条音轨。
字幕的时间区间须按顺序、不得重叠或超出实际片段总时长；`Subtitles=none`
删除后期字幕，`custom` 使用手写或 SRT 导入的时间轴。双语字幕共享时间区间，正文首行中文、
后续英文，系统不会在该入口自动翻译或创作字幕。

本入口只做本地 FFmpeg 混音与字幕烧录，不调用文本、配音或视频生成模型。
字幕与新增音轨始终从原镜头重建，避免在旧成片上重复混音或覆盖已烧录字幕。
视频模型本身已生成在画面里的文字无法通过删除后期字幕移除。
成功后保存 `episodes[].postproduction` 和 `output`，
旧版本追加到 `episodes[].output_history`，编辑面板中可选择预览和下载；
再次点击「重新合成声音与字幕」沿用已保存的后期方案。

编辑面板还提供「按要求自动生成」，先生成可试听、可修改的草稿，再通过上面的本地编辑接口合成。
`POST /api/projects/{id}/episodes/{number}/editing/generate` 携带 `Idempotency-Key`，请求示例：

```json
{
  "Requirements": "根据画面编写简短中文旁白，保留停顿，生成中英双语字幕",
  "Target": "both",
  "TextModel": "deepseek",
  "SpeechModel": "minimax-speech",
  "VoiceId": "Chinese (Mandarin)_Reliable_Executive",
  "Bilingual": true
}
```

模型 ID 与音色须以 `POST /api/models` 返回的实际配置为准，示例值不能直接当作账户可用配置。
`Target` 为 `voice`、`subtitles` 或 `both`；仅字幕模式不需要 `SpeechModel/VoiceId`。
接口返回后台任务，通过 `POST /api/jobs/{id}` 查询，成功后 `output` 包含 `tracks/cues/target/bilingual/plan`。
生成使用所选文本与配音模型并记录费用；字幕依据已有画面描述与用户要求创作，不代表识别了原声。
当前未接入音乐或环境音生成模型，这两类音轨仍通过上传添加。
配音按实测时长处理：轻微超时最多调速 15%，明显超时自动压缩一次并重新配音；
仍超时或修订无进展时保留原稿并停止，禁止截断朗读或反复请求。
草稿与原成片隔离，生成配音替换编辑器中的音轨，生成字幕替换时间轴，试听确认后才保存。
保存时可携带 `GenerationJobId`，用于重新打开面板时区分已保存方案与尚未合成的草稿。
相同要求、模型与音色的任务复用已有结果；结果未知的请求不会自动重新提交付费生成。

重复 `RequestId` 不创建第二个版本或任务；版本、任务和会话切换同事务保存。
项目 `video_remake` 返回来源项目、目标镜头、分集与初始任务 ID；重启后从保存的断点续跑，
已有远程任务继续查原模型，结果未知时保留请求并停止重复付费。

剧本/分镜生成后进行独立文本审稿并最多自动优化两轮，保存可用版本继续，不因剩余编辑意见令任务失败。`quality` 笔记记录 `scope/passed/mock/issues`，每条含 `severity/location/evidence/fix`；优化完成记录额外含 `optimization="completed"`、`rounds`、`revision_note`。`passed=false` 表示仍有编辑建议，不代表制作失败。新增视频及已确认失败的重试在提交前自动优化待生成镜头的提示词，保留已确认剧情、旁白、镜头及原任务查询逻辑。相同调用复用文本缓存，已完成的视频前优化按内容指纹复用，额外文本费用记录到账本并更新制作预估。结构不匹配的修订保留上一版可用内容，供应商异常仍按实际故障处理。可通过项目 `notes` 查询记录；已进入制作的整体结构调整请复制新项目。文本通过不代表成片质量或投放效果通过。

项目响应新增 `script_draft`，默认 `{}`；首稿返回及每轮可用修订后更新为
`{job_id, episode_number, round, candidates}`，其中 `candidates` 仅含当前集三个方案，
`round=0` 为首稿，`1/2` 为已应用的修订轮次。正式 `candidates` 仍只追加审稿完成的分集。
草稿可读但不能选择，选择接口仍校验任务已结束及完整连续集数；当集定稿后清空草稿，
失败或取消后保留待复核内容。通过 `job_id` 对应任务状态区分审稿中、等待续跑与待复核。
不同项目默认 2 路执行，环境变量 `MAX_INFLIGHT_PROJECTS=1..4` 可配置；同一项目任务由 SQL 互斥领取，
提交、取消、幂等与付费重试接口保持现有语义。

候选卡片支持“提出修改”，可勾选集数并填写自然语言要求。修订只改指定候选；
整份新版完成并保存前保留原候选，失败或取消时可继续阅读原稿。
修订中的 `script_draft` 另有 `operation="revise"`、`candidate_id`、`feedback`、
`completed`（已完成分集断点）。项目 `script_revisions` 保存修改要求及 `previous/revised` 完整版本，
界面可展开版本对照；完成后仍须用户选择。已选定或已提交视频的项目请创建新项目版本后修改。

```bash
curl -X POST "$BASE/api/projects/$PROJECT/scripts/revise" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: revise-script-v1' \
  -d '{"CandidateId":"候选ID","Feedback":"减少唱词，增加人物互动，结尾呼应开场","EpisodeNumbers":[1]}'
```

省略 `EpisodeNumbers` 或传 `[]` 调整全部集数。聊天动作也可用
`{"Action":"script","TargetId":"候选ID","Approved":false,"Feedback":"具体修改要求","EpisodeNumbers":[1],"RequestId":"revise-v1"}`。
对话 Agent 使用 `revise_script` 工具；任务复用剧本推理配置、预算预留与未知 POST 保护。

新的审稿结果额外含 `assessments`，各条为 `dimension`（`audience_appeal/watchability/craft`）、`level`（`strong/needs_improvement`）、`evidence` 和 `fix`。任一维度为 `needs_improvement` 即触发自动优化，即使 `issues=[]`；优化完成笔记另存 `initial_issues` 与 `changes`（实际修订字段）。任务进度提示原因、优化方向和实际改动，未产生修改会如实说明。旧版仅含 `issues` 的缓存仍可解析；视频前优化指纹包含新版评价标准，避免误复用旧标准结果。评价不使用虚构的真实评分或流量预测。

视频生成先执行质量检查：后期配音先生成并实测，轻微超时可在 15% 范围内本地调速，
原音频保存在 `voice.original_audio`；字幕 cue 与实测配音共用同一时间轴。
`episode.preflight` 返回 `status`（`checking/passed/blocked`）、本次 `shot_ids` 和时间；
`shot.preflight` 返回 `issues/warnings/remedies/reference_asset_ids/audio_seconds/cue` 与内容指纹。
`passed` 表示文本、音频时长和实际人物参考覆盖通过，不代表实际画面或口型已验证。
无报告的旧项目会在下次生成前检查，原任务查询不受影响。

视频供应商明确拒绝参考图时，`shot.remote.submission_state="rejected"`，不要求补录不存在的任务编号。
`remote.error.references` 按实际提交顺序定位全部被拒图片，包含 `key/asset_id/variant_index/name`；
`variant_index` 从 0 开始。被拒图片的内容指纹保存在项目中，重启或清除旧任务后仍生效。
同模型使用这些原图时，在付费审稿、配音和提交前拦截；已提交的其他任务仍可查询。
在“处理失败镜头”面板选择被拒图片并导入替换图，替换仅用于此镜头，不改变共享素材或已完成产物：

```bash
curl -X POST "$BASE/api/projects/$PROJECT/episodes/1/shots/$SHOT/reference" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"Url":"https://example.com/replacement.png","ReferenceKey":"char_linzhao:variant:0"}'
```

`ReferenceKey` 使用响应中的真实 `key`。省略时选择尚未替换的第一张被拒图；
多张图片同时被拒时需逐张替换。导入不调用模型，重新生成仍需付费授权。
本地检查通过不能保证供应商审核通过；新图片再次被拒时保存新的原因和定位。
方舟真人隐私类拒绝的自动优化可使用同账号的 Seedream 5.0 Flash 或 Pro 文生图，
不要求必须配置 Pro。使用 `ep-*` 接入点时，`display_version` 必须对应接入点的真实底层版本；
`GET /models` 的 `version/portrait_text_to_image` 用于展示版本与可用能力，
实际请求仍使用配置的接入点 ID。原图来源、账号与版本检查仍须通过。

声音方案将对白与环境声分开：`brief.native_audio` 控制原生对白，
`brief.voiceover` 控制后期旁白，`brief.delivery.ambient_audio` 控制环境声（默认 `true`，
保存在既有 JSON 配置中）。支持音频的 Seedance 模型在原生对白或环境声开启时提交
`generate_audio=true`；后期旁白和无旁白模式都可生成环境声，且系统声音合同禁止新增对白。
不支持音频的模型保持原请求格式，界面提示环境声需后期添加。声音价格、制作预估及费用预留
按实际音频生成开关计算。可通过会话模型设置接口保存环境声开关：

```bash
curl -X POST "$BASE/api/sessions/$SESSION/models" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"Model":"deepseek","ModelOverrides":{"video":"seedance-pro"},"Delivery":{"subtitles":"none","ambient_audio":true}}'
```

改变环境声设置仅使待提交请求重新准备；已提交任务、片段与费用记录保留。
新下载片段检查实际音轨并返回 `clip.has_audio`；供应商返回无音轨时保存原片及
`audio_warning`，不自动付费重做。无旁白合成默认保留实际原声，明确设置镜头
`audio_source="silence"` 时保持静音。普通导出在环境声开启时会检测实际混音，
仅在没有明确要求静音、持续至少 4 秒的近静区间补通用底声并复测，结果记录在
`output.ambient_repair`。已有无音轨原片不会被修改；需要具体环境音效或音乐时可添加后期音轨。
策略笔记中的 BGM 与混音要求属于文字设计，保存笔记不生成音乐，
也不保证模型输出满足精确响度、频率和跨镜头音乐编排。

任一目标集有明显配音超时、参考容量不足/不可用，或两轮优化后仍有技术冲突时，
常规批量生成跳过问题镜头，通过检查的镜头继续；可选择 `Action=optimize` 或 `Stage=optimize`
局部压缩台词、重新配音及复审后继续。原台词、原音频及已完成片段保留，单镜重试仍先核实原任务。
审稿 issue 支持 `category=editorial/timing/identity/execution/continuity`，
默认 `editorial` 兼容旧缓存；生成前 `blocker` 或技术类 `major` 阻断，剩余审美建议继续保存。
`continuity` 为跨镜头动作、空间或道具连续性冲突，属于技术类。
`cut` 允许省略中间动作、改变景别或画面可读性；跨切镜的连续性阻断须提供
`cut_conflict={earlier_shot_id,later_shot_id,earlier_quote,later_quote}`，
两段引文须分别来自当前前镜 `end_state` 和后镜 `start_state`，证明同一事件的状态冲突。
仅要求补拍中间过程或让远景保持近景清晰度的旧建议不再阻断。`continue` 仍严格检查动作、
状态与参考的一致性。建议要求修改已提交镜头时，系统生成可修改端的边界修复要求，
原建议保存在 `original_requested_fixes`，并以 `fixed_boundary_contract` 供独立复查。
新分镜完成设计后，以及旧分镜确认或提示词准备完成时，统一执行生成前技术检查与自动修复：
检查动作衔接、人物参考容量、声音方案及配音时间窗；同轮合并处理可修复问题，
通过后才交付分镜或继续提交视频。配音可在此阶段提前准备并复用，尚未提交任何视频任务。
确认按钮只改变授权状态，不改变内容；相同内容在确认、存档恢复后复用已通过的检查，
模型、素材、台词或画面发生真实变化时重新检查。
修订响应的 `direction_ids` 若与镜头不匹配，共用链路按服务端各方向的
`editable_shot_ids` 修正关联元数据，保留原始响应与正文；完整候选仍须通过结构、参考、
声音与衔接校验，各优化方向仍由独立审稿逐项复查。已保存的同类失败补丁可本地恢复，
不再次购买修订请求；已提交镜头、成片、配音及费用记录保留。
缺少必要内容、无有效修改或供应商结果未知时仍保留断点并停止重复付费请求，
不会以猜测补写内容换取通过。
停止重复修订的范围保存在 `stalled_scope`，其他镜头完成不会重置这些镜头的失败次数。
生成前修复报错时停止新增视频提交，继续查询并保存已接受任务的结果；
未知付费文本结果始终保留核实门禁。镜头面板展示本镜头的技术冲突或参考图拒绝原因，
避免将整集修订失败误显示为所有镜头的故障。
已知分类兼容首尾空白及大小写，未知分类仍报错并保存响应；提示词分类扩展后仍能复用旧缓存，
格式失败的已保存结果先本地解析，未知 POST 不会自动重发。
原生声音在生成前只能预估时长，实际对白与口型须生成后复核；导出字幕必须提供镜头内时间轴
`clip.subtitle_cues=[{"start":0.25,"end":2.0,"text":"已校准的对白"}]`，缺少时会报错。
后期配音字幕按真实音轨首尾声音边界显示，属于句段级对齐，不是逐字识别。
分镜新增 `start_state/end_state` 和 `continuity`（默认 `cut`；`continue` 表示同机位动作延续）。
首帧模型提交连续动作镜头时使用上一镜实际尾帧，前镜未完成则等待。成片元数据新增 `timeline`、
`audio_source`、`subtitle_granularity`；原分镜时长与已有文件保持不变。

## 聊天与会话

聊天请求 DTO 位于 `app/server/request/chat_request.py`，支持原工程的 `Message`/`RequestId`/`Model`/`ModelOverrides` 与对应 snake_case 写法。
`Resolution`、`ShotSeconds`、`Ratio`、`ImageSize`（图片档位）、`VoiceId`、`NativeAudio`、`Voiceover`
保存为创建项目的选项；已有项目规格固定，修改时返回冲突提示。未创建项目可只配置文本模型聊天；
`Delivery={"subtitles":"zh"}` 支持 `zh/en/bilingual/none`，字幕交付选项可在既有项目中修改，
仅清除集级导出；`Action=export` 可保留原片段重新合成声音与字幕。字幕配置随对话消息保存。
创建制作项目时会检查图片/视频/所需配音模型的实际密钥、价格和能力。原生声音与后期配音互斥。

用户在同一会话选定另一制作题材时，助手调用 `create_project(switch_project=True)` 创建独立新项目，
创建参数校验通过后自动取消旧项目排队及运行任务，再切换会话、保存新策略并提交剧本。
当前会话关联和 `STATE_SNAPSHOT` 更新为新项目；旧项目的结果、请求状态、费用及任务历史保留，
可从 `/projects/list` 查询。返回 `previous_jobs` 包含停止请求与当前状态；运行任务收尾后释放槽位。
助手也可调用 `cancel_production` 停止当前会话项目，不影响其他项目。相同完整需求重复创建返回 `existing`，
不同需求未带切换参数时返回 `switch_required`，助手依据用户已明确的换题材要求继续，不中断整轮。
`submit_production(stage="script"/"auto")` 比较最新完整策略与原剧本任务提交时的策略。
策略改变则自动创建新版本、复制最新策略、取消旧任务并更新会话；返回 `switched`、`previous_project_id` 和
`previous_jobs`。相同策略已有完整剧本时，`script` 返回 `status="already_complete"`、`submitted=false`，
不会提交空任务。后台剧本使用任务提交时的策略；空跑历史不改变比较基线。
制作工具完成后立即发送 `STATE_SNAPSHOT`，客户端按会话关联及项目、任务 revision 丢弃延迟旧状态。

```json
{
  "Message": "根据上传长文制作两集短片，每集60秒",
  "RequestId": "story-h3-v1",
  "Model": "deepseek",
  "ModelOverrides": {"image": "seedream-4.5", "video": "minimax-h3"},
  "Resolution": "768P",
  "ShotSeconds": 15,
  "Skill": "video-production",
  "Attachments": []
}
```

H3 使用 768P/2K，H3 Max 使用 480p/768P；实际 HTTP 请求将 480p 转成供应商要求的 480P。
结构化项目示例见 `examples/brief.h3.json`。`POST /api/models` 返回模型的画幅、时长、分辨率、
图片档位及映射、参考图上限、音色和语音参数；客户端按目录限制选择。
`ModelOverrides` 中的 text/image/video/speech 是能力枚举，保持原值。
选择优先级、增加规格与完整请求见 [模型配置参考](models.md)。

| 方法与路径（均有 `/api` 前缀） | 内容 |
| --- | --- |
| `POST /skills` | 工厂可加载的八项短视频技能 |
| `POST /sessions` | `{"Name":"新对话","Model":"auto"}` |
| `POST /sessions/list` | 会话历史与所选模型 |
| `POST /sessions/{id}` | 会话、Conversation 消息、关联项目、制作任务和下一步 |
| `POST /sessions/{id}/update` | `{"Name":"新名称"}` 或 `{"Pinned":true}`，也可同时提交；返回更新后的会话，正在响应时返回 409 |
| `POST /sessions/{id}/models` | `{"Model":"deepseek","ModelOverrides":{"video":"seedance-pro"},"Resolution":"720p"}`；同步保存会话和当前项目模型，可选 `VoiceId`；保留已提交媒体，不调用供应商，正在响应或项目执行中时返回 409 |
| `POST /sessions/{id}/delete` | 删除会话及历史消息、回答事件和用量记录，返回 `{"id":"会话ID","deleted":true}`；正在响应返回 409，不存在返回 404 |
| `POST /sessions/{id}/chat` | 消息与模型选择，返回 SSE |
| `POST /sessions/{id}/chat/resume` | `{"MessageId":"回答消息ID","FromIndex":3}`，仅续接该回答；兼容 RequestId |
| `POST /sessions/{id}/chat/status` | `{"MessageId":"回答消息ID"}`，返回 message_id、status、total_results、next_index |
| `POST /sessions/{id}/actions` | 确认剧本/素材/分镜，或继续所选集；返回 `action_notice`，单独保存操作记录 |

最近对话按置顶、今天、昨天、7 天内、30 天内和更早分组。右侧「更多」菜单提供重命名、
置顶/取消置顶、分享、多选和删除；菜单可用方向键选择、Esc 关闭。名称和置顶状态保存到服务端，
分享提供对话内容预览、复制和 Markdown 导出。多选可全选后批量删除；部分失败时保留未删除项供重试。
删除前需确认，删除当前对话会回到新创作页面。
关联制作项目、媒体文件和用户偏好保留。删除运行中的对话不会中断模型或制作任务，
需等待回答完成后重试。可运行 `.venv/bin/python -m scripts.verify_session_delete` 验证删除与重启行为。
交互验证可运行 `.venv/bin/python -m scripts.verify_session_sidebar`，脚本会启动一次性离线环境，
检查菜单键盘操作、重命名/置顶、延迟快照返回、分享、小屏定位和批量失败重试；需安装
`e2e` 可选依赖和 Google Chrome（`bash bin/install.sh --extra e2e`）。

列表、轮询和 SSE 返回的会话元数据统一按 `revision` 合并，旧响应不能覆盖刚保存的名称或置顶状态。
同一会话重复删除共享在途请求；切换连接凭证后，旧连接的列表和修改响应不会写入新连接的状态。
服务层只允许修改 `name`、`pinned` 并独立校验。删除与回合注册/运行共用锁，先清理检查点及缓存，
再事务删除历史；清理失败返回 409 并保留会话供重试。客户端断开时等待删除结束后才释放锁。
已完成回合的订阅在记录删除后正常结束；制作项目、媒体和长期偏好仍独立保留。

会话详情的 `activity` 返回确认记录、修改意见与时间，界面默认折叠展示；
按钮操作不追加聊天消息。旧的固定确认消息对只读折叠，真实聊天与原始存档保留。

可运行示例（服务启用令牌时补充 Authorization 头）：

```bash
SESSION_ID=$(curl -sS http://127.0.0.1:8000/api/sessions \
  -H 'Content-Type: application/json' -d '{"Model":"deepseek"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -N "http://127.0.0.1:8000/api/sessions/$SESSION_ID/chat" \
  -H 'Content-Type: application/json' \
  -d '{"Message":"请制作一个雨夜回家的短视频","Model":"deepseek","RequestId":"demo-first"}'
```

聊天请求可传 `model_overrides`（image/video/speech）、`skill`（如 video-production）、`attachments`（上传得到的 filename 列表）。相同 request_id 与相同请求会重放已保存事件，不重复工具调用；同一个 ID 换内容返回 409。文本模型切换使用同一 LangGraph 检查点线程。制作任务执行期间切换制作模型返回冲突，应等任务完成。

SSE 沿用原事件格式：`type`、`threadId`、`runId`、`timestamp`。主要事件是 RUN_STARTED、TOOL_CALL_START、TOOL_CALL_RESULT、TEXT_MESSAGE_CONTENT（delta）、STATE_SNAPSHOT（external 项目状态）、RUN_FINISHED、RUN_ERROR。HTTP 200 后的 Agent 错误由 RUN_ERROR 表达。

事件额外带 `eventIndex`（从 0 开始）；每帧 `id` 为下一条事件的索引。例如收到 `eventIndex: 2` / `id: 3` 后，以 `FromIndex: 3` 续接，避免重复拼接文本。游标不参与消息幂等校验，相同 RequestId 可在运行中或完成后重连，不重复调用模型和工具。原 `/chat` 接口也支持 `FromIndex` 或 `Last-Event-ID` 请求头（请求头优先）；再次提交时其他消息字段必须与首次一致。独立 `/chat/resume` 接口只需请求 ID 和游标，不需要重传附件或模型设置。

```bash
curl -N "http://127.0.0.1:8000/api/sessions/$SESSION_ID/chat/resume" \
  -H 'Content-Type: application/json' \
  -d '{"RequestId":"demo-first","FromIndex":3}'
```

运行中的订阅等待新事件并每 15 秒发送心跳；不同订阅不会争抢事件。请求不存在返回 404；负游标返回 422，超过已保存事件数返回 400；终止回合从末尾游标续接返回空流。事件保存在 SQL，会话数据未删除时可重放，Redis 缓存过期或不可用不影响续接。进程重启后保留已发事件，并为未完成回合追加 RUN_ERROR、标记 interrupted；生产者不会自动重跑。当前采用单个 Agent 服务进程管理运行生命周期，不支持多个独立运行进程共享同一数据目录。

每条回答都有持久 `message_id`，首次发送可传 `MessageId`（1–64 个字母、数字、下划线或连字符），省略时服务器生成；同一 RequestId 不可更换 MessageId。所有 SSE 事件携带同一回答的 `messageId`，最终历史消息沿用该 ID。MessageId 跨会话不能复用；查询或续接仍需匹配其所属 sessionId。RequestId 继续作为发送幂等键，旧接口和旧历史保持兼容。

打开或刷新会话时，`POST /sessions/{id}` 返回历史消息及正在生成的回答，`active_streams` 提供续接信息，例如：

```json
{
  "active_streams": [{
    "message_id": "running-message",
    "user_message_id": "用户消息ID",
    "request_id": "demo-first",
    "status": "running",
    "next_index": 3
  }]
}
```

`messages` 中对应回答的 `content.response_content` 与 `next_index` 来自同一份持久事件快照。先显示这些文本，再按 MessageId + next_index 订阅后续事件；不要把会话详情文本与从 0 重放的文本直接拼接。后台在快照读取之后产生的事件也会补发。当前同一会话只允许一条回答运行，不同会话独立运行。

React 打开或刷新窗口会自动恢复 `active_streams` 中的回答；生成中切换会话只取消旧窗口订阅，后台任务继续执行，切换回来重新读取文本与游标。遇到断线或 45 秒无数据时最多重试 5 次，按 0.5、1、2、4、8 秒退避。4xx 错误直接提示；重试耗尽后可点击会话再次续接。快照已包含终止事件、续接返回空流时，客户端查询消息状态确认完成，避免无意义重试。

动作示例：`{"Action":"script","TargetId":"候选ID","RequestId":"select-v1"}`；素材和分镜分别使用 Action=asset/storyboard，分镜 TargetId 为集数字符串。继续制作使用 `{"Action":"continue","EpisodeNumbers":[1],"RequestId":"continue-e1"}`。

参考图片未通过内容检查时，素材卡片支持“修改或导入参考素材”。修改会直接替换画面描述及视觉锚点，
只重置对应素材的参考图和变体，已成功的其他素材与费用账本保留；相关分镜重新等待生成与确认。
已确认的素材仍保留“提出修改”入口；已开始生成音视频时入口显示限制说明，须创建新项目版本。
例如会话动作 `{"Action":"asset","TargetId":"素材ID","Approved":false,"VisualPrompt":"成年人物，蓝色唐式服装，舞台暖光","Invariants":"蓝色服装、黑色发冠","Feedback":"表情自然","RequestId":"asset-edit-v1"}`。
相同字段也可用于 `POST /projects/{id}/assets/{asset_id}/decision`。

已确认的 Seedream HTTP 400 `OutputImageSensitiveContentDetected` 保存为 `reference.status=failed`，
内部记录 `error.kind=content_rejected`、供应商错误码、请求 ID 及 purpose；继续制作不会自动重提。
超时、连接错误及未识别错误仍为 `submitting`，带 `error.kind=submission_unknown`。
旧版只有 `submitting` 的记录同样须核实原请求，显式传 `AllowPaidRetry:true` 才能重置。
保存修改本身不调用生成模型；继续制作会预留新的生成费用，原预留费用不假定退款。

导入会话动作：`{"Action":"asset_import","TargetId":"素材ID","ReferenceUrl":"https://example.com/reference.png","RequestId":"asset-import-v1"}`。
只下载归档图片，等待用户预览确认；不调用生成模型。结果未知的原请求也须核实并传
`AllowPaidRetry:true` 才能替换断点。直接导入接口 `/assets/{asset_id}/reference` 支持相同标志。
已提交视频的项目禁止修改和导入素材，须复制新项目。

### 用户错误与诊断日志

HTTP 400/409/422/500 返回安全文案及 `error_id`，例如
`{"detail":"操作未完成，请稍后重试；已完成的内容会保留。","error_id":"32位问题编号"}`。
参数校验不回显输入值、请求正文或内部校验上下文。HTTP 状态仍保留，供客户端判断认证、
冲突与重试；响应 `X-Request-Id` 可关联请求日志。

项目、任务、会话及产物历史 JSON 均执行公开数据投影，移除错误码、供应商请求 ID、
堆栈、原始工具消息及文本生成缓存；历史存档只读处理，不影响恢复断点。
SSE 的错误、工具失败、状态快照及重放也执行相同处理。工具异常先转换为安全反馈，
避免下一次模型调用引用原始接口报错。页面只显示用户提示和问题编号，取消原始错误详情。

日志位于 `DATA_DIR/logs/app.log`（默认 `data/logs/app.log`）。按 `error_id` 查询对应失败；
后台制作任务的问题编号采用任务 ID，可关联 `job_id/project_id/stage`。
模型调用日志含 `provider/model/model_id/api_host/api_path`；失败日志含供应商错误码、
请求 ID、HTTP 状态、异常类型和代码位置。凭证、签名 URL、提示词和完整供应商响应不进入日志。
业务提示采用明确文案映射，未知异常统一提示；配音实测秒数等必要业务信息可经过限定格式返回。

`POST /files` 额外支持 TXT/MD，用于长文附件；返回 file、filename、原 name、对象键及校验信息。配置对象存储后自动归档；文本附件供 Agent 读取，音视频附件用于后处理，图片和音视频不会自动被文本模型理解。

## 自定义剧本示例

```json
{
  "Title": "自己的剧本",
  "Rationale": "聚焦灯光和回家的视觉线索",
  "Episodes": [
    {
      "Number": 1,
      "Title": "归航",
      "Synopsis": "钟表匠修好灯，女儿循灯回家",
      "Script": "场景一：雨夜，老人拆开钟，取出齿轮。场景二：清晨，灯下出现女儿。",
      "Hook": "灯灭了，海上的人还能找到家吗？",
      "Cliffhanger": ""
    }
  ]
}
```

剧本集数必须与项目一致。如项目有两集，需要按 1、2 连续提供两集。可以通过 `model_overrides` 显式选择模型：

```json
{"text":"deepseek","image":"glm-image","video":"seedance-fast","speech":"minimax-speech-hd"}
```

分镜的 `asset_ids` 引用已确认素材，可用 `asset_variants: {"素材ID":0}` 选择其变体，索引从 0 开始；不提供则使用关键参考。首帧模式会使用第一个有效引用图，因此应把主要场景或角色放在第一项。

## 恢复未知视频提交

```json
{
  "EpisodeNumber": 1,
  "ShotId": "镜头ID",
  "TaskId": "供应商后台任务ID"
}
```

仅可补录处于 `submitting` 的镜头，任务编号录入位于高级选项。历史任务记录和底部镜头栏都有「处理历史镜头」入口；每条视频任务记录也可点击「处理这次任务的镜头」。面板内可选择所有镜头：点击「查看最新进度」由系统查询已有任务，待生成镜头点击「生成此镜头」，已有任务可「检查并重试此镜头」，成功片段直接预览。面板不提示账户余额。

后台任务不锁住镜头操作。有后台任务时，`check` 返回 `job` 与排队提示，由同一 Worker 查询一次并保存最新状态；仍在生成时不会持续占用查询任务。`generate` 始终排队，仅限定目标镜头，执行时已有片段或供应商任务直接复用。

`retry` 需要勾选仅原任务确认失败后可能再次计费的授权，始终只保存队列任务及 `previous_remote`。Worker 执行时查询原任务：运行中终止本次重试并提示继续等待；成功下载原片段；确认 `failed/cancelled/expired` 后才同事务清除镜头断点并写入开始重试事件。查询失败、状态不明、任务编号缺失或镜头已换任务时不会重新提交。重试已开始后，排队恢复只查询新任务，不重复清除或提交。界面通过任务事件的 `retry_outcome` 与 `message` 展示 `running/completed/regenerating/regenerated/unconfirmed/changed` 结果，关闭后重新打开也可查看。排队不修改正在使用的项目快照，幂等键重放返回同一任务，相同待处理操作复用队列任务。已完成片段、其他镜头、配音及费用账本保留。

生成前检查发现跨镜问题时，自动优化可联合修改相关的未提交邻镜，并保存原分镜；单镜操作仍只提交所选镜头的视频。已完成、运行中、结果未知及其他失败任务保持原状，修复范围内仍有阻塞问题时不清除原任务断点。审稿以实际 `speech_plan/narration` 判断人声，静默计划下的历史画外引语不视为实际对白。修复后的画面、起止状态、参考与声音方案通过检查后自动继续；文本请求结果未知时仍先恢复已有结果，避免重复付费。可离线运行 `.venv/bin/python -m scripts.verify_boundary_optimization` 验证跨镜修复与提交范围。

```bash
# 查看最新进度；提交未知时可将 null 替换为已有任务编号。
curl -X POST "http://127.0.0.1:8000/api/projects/$PROJECT_ID/episodes/1/shots/$SHOT_ID/check" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"TaskId":null}'

# 生成尚未提交的单个镜头。
curl -X POST "http://127.0.0.1:8000/api/projects/$PROJECT_ID/episodes/1/shots/$SHOT_ID/generate" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Idempotency-Key: shot-generate-001'

# 明确接受再次计费后，仅重新生成该镜头。网络重放须复用同一幂等键。
curl -X POST "http://127.0.0.1:8000/api/projects/$PROJECT_ID/episodes/1/shots/$SHOT_ID/retry" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: shot-retry-001' -d '{"AllowPaidRetry":true}'
```

未知图片/文本/语音提交须核实费用后显式允许再次付费；图片也可直接导入已有结果。

## 字幕与混音

```json
{
  "Operation": "subtitles",
  "InputFile": "上传得到的文件ID.mp4",
  "Cues": [
    {"Start": 0, "End": 2.5, "Text": "灯光照亮了回家的路"},
    {"Start": 3, "End": 5, "Text": "他等到了她"}
  ],
  "Burn": false
}
```

`burn=false` 生成独立 SRT；`true` 使用 FFmpeg 烧录字幕，运行环境需要带字幕滤镜和中文字体的 FFmpeg。内置 FFmpeg 在不同平台的滤镜能力可能不同，失败时会返回明确处理错误。

```json
{
  "Operation": "mix_audio",
  "InputFile": "成片ID.mp4",
  "AudioFile": "音乐ID.mp3",
  "Volume": 0.2
}
```

背景音乐不足时循环，按视频的原音轨长度结束。输入视频需要音轨；本项目导出的无旁白视频也会包含静音轨。`extract_audio` 与 `normalize_audio` 返回 WAV，后者采用 FFmpeg `loudnorm`。

上传支持 MP4/MOV/WAV/MP3/M4A/PNG/JPG/WEBP/SRT/TXT/MD，单文件上限 500MB。文件 ID 为服务生成的相对路径；配置对象存储后，制作参考图可重新签发供应商可访问地址。仅本地模式仍需公共 HTTPS 来源供远端模型读取。

历史预览：POST `/api/files/FILE_ID.mp4/resolve` 返回 `{"file":"...","url":"/media/...?...","expires_at":...,"mime":"video/mp4"}`。
将 url 用于 img/video/audio 的 src；该签名 GET/HEAD 支持 Range，无须把 Bearer 放进 URL。
链接过期或服务重启后重新 POST 解析；客户端历史只保存 file，不保存 Blob 或临时签名作为文件身份。

常见错误：400 为制作依赖或规格校验失败；401 为凭证不匹配；404 为资源不存在；409 为项目有任务运行、幂等键冲突或状态版本冲突；422 为请求结构不合法。后台执行错误保存在任务 `error` 中。

POST 下载和上传的可运行示例：

```bash
curl -sS -X POST http://127.0.0.1:8000/api/projects/PROJECT_ID/artifacts
curl -sS -X POST http://127.0.0.1:8000/api/files -F 'File=@examples/brief.json;filename=brief.txt'
curl -sS -X POST http://127.0.0.1:8000/api/files/FILE_ID.mp4 -o output.mp4
curl -sS http://127.0.0.1:8000/api/projects/PROJECT_ID/notes \
  -H 'Content-Type: application/json' \
  -d '{"Kind":"quality","Content":"结构已验，视觉和听觉待验"}'
```

产物历史的 `content.changes` 采用字段/数组索引路径，`content.removed` 表示删除项；
按 `project_revision` 升序从初始快照应用可回溯制作状态。当前完整状态仍读取项目详情。

视频输入图片被明确拒绝时，镜头 `remote.error.kind` 为 `input_image_rejected`；
`references` 保存被拒绝的素材 ID、变体索引与内容指纹，不包含供应商签名地址。
系统保留原请求，继续查询其他已受理镜头，阻止同一模型再次接收已拒绝图片。
没有返回图片索引时，面板列出待检查输入，不推测具体哪张图片被拒绝。

在镜头处理面板导入满足模型要求的新图，对应接口如下。替换只影响此镜头，
不重置共享素材、分镜、配音或历史视频；导入不调用模型。重新生成仍需明确费用确认。

从失败卡片点击「处理被拒参考图」可直接打开有问题的镜头。即使镜头在预检被拦、尚未提交视频，
也可用面板中的「自动优化并继续」为已定位的参考图创作替代图，无需手动准备图片地址。
需先勾选文本/图片调用与后续视频费用授权；关闭「优化后自动继续制作此镜头」可只生成替换图。
系统仅处理选定镜头，按已保存的图片结果恢复，自动适配最多两轮；
结果未知时停止重复提交。其他已受理或可制作镜头按原流程继续处理。

```bash
curl -sS -X POST http://127.0.0.1:8000/api/projects/PROJECT_ID/episodes/1/shots/SHOT_ID/optimize-reference \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: optimize-shot-v1' \
  -d '{"AllowPaidRetry":true,"ResumeVideo":true}'
```

返回排队任务，进度从任务 `events` 与镜头 `reference_optimization` 查看。
`ResumeVideo:false` 只优化图片；可传 `ReferenceKey` 单独优化某张图，自动继续前须解决全部被拒输入。
`RestoreStyle:true` 显式重新优化已替换的参考图，用于恢复旧优化方案改变的项目风格；
界面对应「按项目风格重新优化」。原替换图保存在优化槽的 `previous_image` 中，不覆盖共享素材。
Seedance 真人信息拒绝采用同账号 Seedream 5.0 原始文生图产物恢复，保持项目视觉风格；
图片模型不满足这一来源要求时在排队前返回提示，不自动换模型或调用付费接口。
原图与生成结果并存，替换只用于当前镜头。当前集片段全部完成时复用配音和字幕重新合成，
保存原成片历史。优化不承诺供应商审核通过，再次拒绝时仍显示原因并提供优化或手动替换入口。

```bash
curl -sS -X POST http://127.0.0.1:8000/api/projects/PROJECT_ID/episodes/1/shots/SHOT_ID/reference \
  -H 'Content-Type: application/json' \
  -d '{"Url":"https://example.org/original-character.png","ReferenceKey":"CHARACTER_ID:variant:1"}'
```

`Url` 也可为 `asset://asset-…`，仅适用于 Seedance 的当前账号可用官方人像资产。
系统按原样传给视频接口，不下载为图片、不伪造资产授权或可用状态；最终由供应商验证。

旧任务丢失拒绝定位信息时，可从本地已保存的供应商诊断恢复。脚本默认只预览，
`--apply` 在项目无运行任务时原子补回错误信息并保存本地原始快照，不提交模型请求：

```bash
python -m scripts.repair_video_rejections PROJECT_ID
python -m scripts.repair_video_rejections PROJECT_ID --apply
```
