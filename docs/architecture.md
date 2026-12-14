# 制作链路与职责

## 目录职责

| 目录 | 职责 |
| --- | --- |
| `app/agent/` | 产品侧对话运行时与制作工具编排 |
| `app/engine/` | 可复用的 Agent 执行框架，装配模型、工具、中间件、技能与检查点 |
| `app/protocol/` | 对外 SSE 事件的数据结构与序列化协议 |
| `app/context/` | 会话、消息历史、长期记忆及模型上下文管理 |
| `app/storage/` | SQL、缓存、搜索和对象存储适配，以及 Repository 事务组合 |

业务校验与制作规则位于 `app/server/service/`；`context` 通过存储接口读写数据，
`protocol` 定义传输事件，事件生产与订阅由运行时和服务层负责。

### Agent 引擎命名

Agent 执行框架统一由 `app/engine/` 提供，调用方通过其中的运行包装、工厂和中间件装配。

`app/engine/` 按职责组织，子包采用单数名词，模块名不重复包名：

| 模块或子包 | 职责 |
| --- | --- |
| `config.py`、`schema.py` | `AgentConfig`、`SkillConfig`、`SubagentConfig` 配置，以及 `Message`、`MessageState` 消息结构 |
| `factory.py`、`runtime.py` | `AgentFactory` 装配执行图；`AgentRuntime` 包装事件流与资源释放 |
| `entry.py`、`builder.py` | 前者通过 `llm`、`checkpointer`、`backend` 注入依赖；后者接受模型、沙箱等便捷配置参数 |
| `offline.py`、`usage.py`、`cache.py` | `OfflineModel` 离线模型、`UsageTracker` 用量跟踪、`AgentCache` 缓存 |
| `skill/`、`subagent/`、`tool/` | 技能加载与内置素材、子代理注册、工具定义与执行 |
| `middleware/` | 按作用命名模块，如 `artifact`、`budget`、`compaction`、`permission` |
| `sandbox/` | `local`、`daytona`、`e2b`、`volc` 实现；`volcengine/` 封装供应商客户端和凭证 |
| `utility/` | 引擎共用的配置合并、消息分块及日志工具 |

调用链为 `ChatRuntime → AgentRuntime → AgentFactory → 执行图`。内置技能源位于
`app/engine/skill/library/`，装配时仍暂存到工作区的 `skills/dir_0/`，
供执行图和工具读取。

协议类按事件含义命名，模块名说明类别：

| 模块 | 主要类型与职责 |
| --- | --- |
| `app/protocol/event.py` | `Event` 公共字段；`EventType`、`MessageRole`、`MessageStatus`、`StepStatus` 枚举 |
| `app/protocol/lifecycle.py` | `RunStarted`、`RunFinished`、`RunError`、`StepStarted`、`StepFinished` |
| `app/protocol/text.py` | `TextStart`、`TextContent`、`TextEnd`，传输文本消息 |
| `app/protocol/reasoning.py` | `ReasoningStart`、`ReasoningContent`、`ReasoningEnd`，传输推理消息 |
| `app/protocol/intervention.py` | `InterventionStart`、`InterventionContent`、`InterventionEnd`，传输人工介入消息 |
| `app/protocol/tool.py` | `ToolStart`、`ToolArguments`、`ToolResult`、`ToolEnd` |
| `app/protocol/artifact.py` | `Artifact` 产物数据；`ArtifactStart`、`ArtifactContent`、`ArtifactEnd` 传输事件 |
| `app/protocol/custom.py` | `Custom` 扩展事件 |
| `app/protocol/serialization.py` | 生成事件 JSON、串联事件序列与合并文本增量 |

Python 类型名不作为传输标识。客户端按 `type` 字段识别 `RUN_STARTED`、
`TEXT_MESSAGE_CONTENT`、`HIL_MESSAGE_START` 等事件；字段、枚举取值及持久事件格式保持一致。

公开错误由 `app/utils/public_errors.py` 统一映射为用户文案；HTTP 异常处理器、
Worker 和聊天运行时负责记录诊断及问题编号。`PublicRoute` 在 JSON 编码后的响应边界
投影项目、任务及历史产物，不缓冲文件或 SSE；SSE 则在事件发送和重放边界执行投影。
工具错误中间件在异常进入下一次模型调用前处理原始错误。存储层保留制作状态，
页面只展示可执行提示，诊断模型、接口和错误码通过服务端日志排查。

```mermaid
flowchart TD
    A[用户长文与制作要求] --> B[逐块长文整理与三个方向初稿]
    Q[最新内容策略 / 人物设定 / 风格与伏笔计划] --> B
    Q --> D
    Q --> H
    B --> C{选择一个方向}
    C --> BD[只扩写选中的剧本]
    BD --> R[独立审稿 / 最多三轮修订后复审]
    R -->|未通过可续修或换稿| C
    R -->|验收通过| D[角色 / 场景 / 隐喻 / 主题素材]
    A -->|导入完整剧本| D
    D --> RP[有原文锚点的结构化单帧计划]
    RP --> RC[本地校验 / 按模型容量编译]
    RC -->|明确冲突，最多修订一次| RP
    RC -->|通过| E[生成关键参考图]
    E -->|供应商审核拒绝| ER[保存素材失败原因 / 保留并发成功图片]
    ER --> EA[自动适配原创图片表达 / 最多两轮]
    EA --> E
    EA -->|仍不通过| EM[调整该素材描述 / 或导入参考图片]
    EM --> E
    E --> F{逐项确认素材}
    F --> H[分集分镜与节奏]
    H --> S[独立分镜审稿 / 最多两轮自动优化]
    S --> G[仅生成分镜绑定且尚缺的参考角度]
    G --> I{确认分镜}
    I --> J[执行提示词与模型请求]
    J --> M[先配音 / 实测 / 轻微超时本地调速]
    M --> V[整批生成前检查 / 人物参考覆盖 / 字幕时间轴]
    V --> T[自动优化待生成镜头提示词]
    T --> W{技术冲突是否解决}
    W -->|通过| K[分镜任务提交 / 持久化 task_id]
    W -->|未通过| X[保留素材与报告 / 调整后再检查]
    T --> U[保存优化记录与剩余建议]
    K --> L[轮询 / 下载 / 保存镜头]
    L --> N[FFmpeg 画幅归一 / 配音 / 硬切]
    M --> N
    N --> O[分集 MP4 与 SRT]
    O --> P[字幕 / 音频提取 / 响度 / 背景音乐混音]
```

## 参考图的结构化契约

素材描述解释“为何需要这个素材”，图片计划解释“当前这一帧画什么”。
两者通过 `app/domain/frame.py` 中的 `Frame` 连接：具体主体、地点、单一状态、
构图、光源、风格、不可丢失特征与原文证据分别保存。主体和地点各有原文锚点，
锚点必须同时出现在对应来源与当前画面字段中；依据来自同项目素材、当前项目或已选剧本，
场景可以引用本项目的人物、道具原文，素材名称中的时间标签不必作为地点锚点，
其他项目的题材与示例不进入这个契约。

`reference_prompt_service.py` 负责批量规划、来源校验和任务断点；领域编译器负责按
当前模型字符上限拼装提示词。编译器不添加剧情主体或场所，不按字符切掉句尾：
主体、地点、当前状态、`must_keep` 以及变体约束必须完整保留，容量不足时先有界修订计划；
可选构图、光线和风格修饰按完整字段取舍，省略项写入检查记录。原文明确要求的尺度、
空间关系和美术特征应写入 `must_keep`，不能仅依赖可选修饰。

关键参考图与变体复用同一计划，人物、场景、主题、隐喻采用各自取景语义。
图片审核拒绝和视频输入图拒绝后的修复也返回同一 `Frame`，经同一编译器后再生成。
两条修复链路与初始规划共用本地引用规范化：引文完整存在于另一来源时只改来源；
长锚点与改写字段失配时，仅可替换为同时存在于原文和该字段的项目实体名称，
地点候选来自场景素材。不会改动画面正文，也不会用年龄、脸型等属性充当替代名称；
虚构证据和真正的画面冲突仍须通过校验。变更写入 `metadata_repairs`，
已收到且曾因这类元数据错误终止的响应可直接复用，无需再请求文本模型。
图片服务在费用预留之前核对最终提示词与记录的契约，防止后续追加指令改变实际请求。
旧付费响应仍可恢复为旧表达，明确记录为 `legacy_expression/pending`，不冒充已校验新契约。

每批计划的原任务、素材指纹与修订轮次保存在素材准备信息中，已收到响应继续本地解析；
格式错误、锚点失配、明确多时刻表达或容量不足最多触发一次集中修订。
结果未知的 POST 不进入自动修订。只续跑批次中的一项也先恢复原批次，避免以新输入重发；
恢复计划不会自动生成本次未选中的图片。每批最多四项，并受模型输出额度约束；
输出清单按素材 ID 明确列出，不按剧本镜头数量推断。合格计划逐项保存，仅修订未通过项。
若集中修订后仍漏项，可将已收到的批次拆成单项任务，每项最多一次修订；
旧终止批次保留原响应、复用合格计划，并按同样的单项方式恢复，单项仍不通过则停止重复请求。

生成状态和质量状态分别保存：

| 状态 | 证明的范围 |
| --- | --- |
| `checks.status=validated / scope=text_contract` | 已检查原文锚点、明确单帧冲突及编译容量；不证明实际画面符合 |
| 图片 `submitting/generated/ready` | 请求未知、收到 URL、文件就绪等制作状态 |
| `visual_review` | 已配置视觉模型时检查真实图片；能力不足或结果不确定保持 `pending` |
| 素材 `approved` | 用户确认使用该图片 |

这套结构减少提示词注入和信息丢失的入口，但不会保证模型每次都忠实执行所有空间关系，
也不会把静止参考图当成视频运动或最终观感的验收。真实画面仍通过视觉审阅与用户确认判断。
修改代码不会自动重做已确认、已进入分镜或结果未知的旧素材。

下面的例子只运行领域校验和编译，不调用付费模型：

```python
from app.domain.frame import Frame, compile_frame, frame_issues

source = "母舰悬停在城市楼顶上方，冷白装甲缝隙光清晰可见。"
frame = Frame(
    asset_id="ship", subject="悬停的母舰", setting="城市楼顶上方",
    state="母舰已悬停，楼顶管道清晰可见",
    subject_anchor={"source": "project", "quote": "母舰"},
    setting_anchor={"source": "project", "quote": "城市楼顶"},
    must_keep=["母舰与楼顶之间保留可见间隙", "母舰占画面上三分之二"],
    lighting="冷白装甲缝隙光",
    evidence=[{"source": "project", "quote": "冷白装甲缝隙光"}],
)
assert not frame_issues(frame, {"project": source})
prompt, omitted = compile_frame(frame, 1000, variation="低机位仰视")
assert len(prompt) <= 1000
print(prompt)
```

本地集成回归：`.venv/bin/python -m scripts.verify_frame_contract`。
覆盖跨题材、原文锚点、格式与语义有界修订、批次续跑、未知请求保护、变体复用、
请求契约一致性和全部已配置图片模型字符限制；验证脚本按仓库规则仅在本地维护。

## 剧本与场景创作

### 结构化响应恢复

`TextProvider → validate_text_output → recovery` 是所有制作文本任务共用的本地校验链路。
严格解析失败时，系统根据当前任务的 JSON Schema 做一次确定性恢复：补齐完整容器的
闭合符号、移除尾逗号、转义字符串内的实际控制字符，并把误嵌套的同级列表元素归回
Schema 声明的父列表。恢复保留字段值与正文，不依赖某个剧本类或具体项目编号。
只有父子结构能够明确区分且原 Schema 全部校验通过时才继续；分集数量、镜头时长、
人物引用等业务检查仍照常执行。

`finish_reason=length`、不完整字符串、缺字段、未知字段或歧义结构不会被补写或丢弃。
无法恢复的响应与用量保存为 `invalid`，继续制作时仍使用同一校验链路重新解析缓存，
不隐式重发付费 POST；结果未知的 `submitting` 请求仍须核实。恢复成功不会再次预留费用，
日志仅记录 Schema 名称与恢复结果；失败日志提供 JSON 行列或结构字段位置。

`production_stages.py` 在剧本、素材挖掘、分镜阶段读取最新 `strategy` 笔记，
由 `production.py` 注入模板。按创建时间及 ID 排序选择最新一份，正文最多传入 8000 字符，
超长时携带 `truncated` 标记；更新策略应保存包含已有决策的完整版本。无笔记的旧项目照常生成。
Service 负责取数，通用存储层只执行查询。笔记和模板变化参与原有提示词缓存键及预算估算。

三个方向初稿在关键行动、人物情感或信息揭示上形成差异，先展示全剧走向与首集样稿。
初稿 Schema 明确每个候选只含一集且集号为 1。模型误输出额外分集时，
仅在三个候选都含唯一第 1 集、其余结构完整且编号不重复时，本地取出各自首集；
缺失、重复、未知字段或截断响应仍拒绝，不猜测集号或补写正文。
被规范化的完整原响应通过独立文本结果记录归档，当前缓存记录原响应键；
初稿请求无论是否使用专用文本配置都保存剧本断点，旧请求可从操作记录恢复。
新增范围提示兼容原任务指纹，继续制作复用已收到响应，不重发未知 POST、不重复计费。
`Project.script_options` 保存用于选择的初稿，`script_choice` 保存当前选择；后台只扩写该方向，
并用现有独立审稿与逐轮优化验收。在所有集通过前，`selected_script` 为空，不建立可进入下游的分集。
`Project.script_draft` 保存当前任务、集号、轮数和待复审内容，`candidates` 保留所选方向已通过的集。
切换方向时，当前稿的已审阅集与断点单独归档，切回时可继续；未知请求仍须核实或显式允许付费重试。
旧项目与导入剧本按原入口处理。新状态存入现有 `project_components`，无需新增 SQL 列。

参考图与变体经 `image_with_recovery → image → Provider.image` 生成。
`image_error.py` 按供应商明确的 HTTP 状态与完整错误码分类，支持
`OutputImageSensitiveContentDetected.PolicyViolation` 等同族后缀；不把这类拒绝误当作未知 POST。
旧记录中的已知拒绝码与供应商请求编号可在续跑时自动核实。
`image_recovery_service.py` 保持素材身份、剧情用途及用户指定场景类型，
通过缓存的 `ImagePromptRepair` 文本结果改用原创、无商标的画面表达，最多新增两次图片请求。
原提示词、拒绝原因和每轮结果保存在素材的 `auto_repair`，无需修改原素材说明与锚点。
新请求发送前保存适配轮次和提示词；中断后复用文本结果，已得到 URL 则只恢复下载。
成功后继续原制作任务，等待新素材确认；达到上限仅提示该素材需处理，保留其他成功结果。
文本修复与图片归档共用项目状态锁，费用计入原预算，网络超时仍保留 `submitting` 并阻止再次 POST。
默认参考图提示词也前置限制运动类型、商标与版权图案，以减少表达冲突。
离线复现与 API/Worker/SQL 恢复验证：

```bash
.venv/bin/python -m scripts.verify_image_auto_recovery
.venv/bin/python -m scripts.verify_image_recovery
```

`script_revision_service.py` 管理用户主动修订：请求记录指定候选、修改要求、集数与原稿快照，
同时固定提交时的项目约束和内容策略，避免续跑期间笔记变化改变原请求身份。
修订使用现有 SCRIPT 阶段任务和项目租约；执行入口在常规“候选已完整”提前返回之前分流。
逐集结果经相同独立审稿流程后写入 `script_draft.completed`，续跑复用已完成集数与文本缓存。
只有整份修订完成才在一次项目事务中替换目标候选并追加 `script_revisions` 前后版本，
其他候选不变，仍需用户选择。执行前核对原稿快照，防止旧任务覆盖新稿。
新增状态使用独立组件 JSON，存储层不承担修订业务校验，无需数据库迁移。
优势是可按具体要求局部迭代并比较结果，失败时保留完整原稿；文本费用仍计入项目预算。
离线 API/Worker/恢复验证：`.venv/bin/python -m scripts.verify_script_revision`。
用户改稿的候选 `id/title/rationale` 由原稿快照固定，单候选、单集且集号正确时，
`normalize_script_revision` 本地还原固定信息，保留模型生成的分集内容，不增加付费请求。
分集数量或集号不匹配时，`ensure_script_revision` 使用已收到的响应最多纠正两轮，
每轮沿用文本缓存、预算与未知 POST 保护；不能确认归属时不会直接修改集号。
独立审稿通过 `prepare_revision` 在身份比较与草稿保存前应用相同约束；
越界的审稿结果保留上一版有效用户修改，记录延后优化原因，不使有效改稿失败。
通用首集创作说明优化例外仅适用于初次生成候选。自动恢复集成验证：
`.venv/bin/python -m scripts.verify_script_revision_recovery`。
初次独立评价包含吸引力、观赏性与创作质量三维 `assessments`；任一维度弱即产生可执行优化意见，
不要求先出现格式或结构错误。按同类型优秀作品的创作机制判断，保留文本依据与事实边界。
进度说明原因与优化方向，完成后以实际字段差异列出修改，不将建议或模型判断当成已证实的效果。
后台 `ScriptResult` 生成与实质修订使用剧本专属模型配置；默认 DeepSeek 启用 thinking，
输出上限为 393,216 token。剧本审稿/复审通过 `app/model/text_tasks.py` 的局部上下文使用独立普通模式，
共享聊天规格仍为 disabled / 8,192 token；分镜使用独立输出额度，DeepSeek 为 32,768 token。
局部上下文自动恢复，避免并行项目串用。
`generation_service.py` 使用有效配置计算预算和缓存指纹；未知结果的旧 POST 仍按输入断点阻止重发。
推理请求等待上限为 600 秒，不自动重试；只解析最终正文，思考正文不进入作品和日志。
剧本审稿后的自动优化使用 `production/script_patch.md` 与 `prompts.ScriptRevision`，
按候选 id、集号仅返回有变化的字段；改动正文时返回该集完整正文，不使用易错的行号替换。
服务合并到原稿并严格校验，未知或重复候选/集号、越界修改均保留上一版；
首集创作方向例外和用户修订范围沿用原约束。完整原稿及创作要求仍提供给模型，
初次独立审稿与每轮有效修改后的完整复审仍保留，质量门槛不变。
审稿使用 `script_review`、`script_recheck` 与 `script_review_recovery` 独立任务配置：
普通模式，基础输出额度分别为 12,288、8,192、16,384 token，按方向数量扩展且遵守模型上限。
实质创作与修订保留原深度思考配置；共享模型规格不会被修改。
首审按题材完整找问题；复审逐项核对修改与回归，并通读全稿验收，不重复展开审美总评。
新版剧本审稿模板仅通过精确已知指令块映射到旧提示词，保留请求、稿件、范围及方向证据；
原模型与端点相同的完整响应可复用，未知/已收到/无效响应优先按原请求恢复，不因配置变更重发。
没有实际改动时停止后续优化与复审并保存未解决意见，不把空补丁当作问题已解决。
升级前的完整修订缓存优先复用，已提交但结果未核实及无效响应仍按旧输入本地恢复或停止，
不得因切换输出结构重新付费。审稿反馈精简重复说明，旧提示词缓存通过精确兼容变体复用；
`audience_appeal/watchability/craft` 用作问题分类时在本地归一到 `editorial`，
保留严重度、证据与改法，未知分类仍拒绝，技术分类不降级。
这些措施减少冗余生成和无效轮次；真实耗时与质量仍取决于模型和内容，离线验证不代表实测加速比例。
可运行 `.venv/bin/python -m scripts.verify_script_review_profiles` 验证实际 HTTP 配置、
完整复审、截断恢复、并发隔离及新旧缓存的防重复计费保护；
`.venv/bin/python -m scripts.verify_script_acceptance` 验证修订、无进展停止与逐条销项。
选题与场次明确具体受众处境、观看收益、首镜前三秒事件和结尾可见兑现，
优先复用角色、场景与道具，让预算集中在开场、核心证据与高潮反应。
首集 `rationale` 保存精简的创作方向、稳定人物设定、全剧走向与伏笔回收计划；
后续每集传入该方向、首集完整剧本和最近三集完整剧本，增强人物、道具与因果延续。
它是有界上下文，不是全剧记忆检索；很长的系列仍应将重要远期伏笔写入策略与方向。
当集 `synopsis` 保留人物关系、道具变化与未回收伏笔，`script` 按时间段写可拍场次。

短剧进一步借鉴优秀美剧的角色弧线、欲望与缺陷、关系博弈和选择后果，
结合热门短剧的快速入戏、情绪兑现与追看动力。先设计持续冲突机制与终局选择，
再让每集推进任务、改变策略/关系/代价、完成局部兑现并留下具体问题；
下一集及时处理上集悬念，已揭晓的信息保留在当集摘要中。
例如“乘客找回饭盒”完成本集任务，随后她发现盒中多了一张写给司机的旧纸条，
才引出新问题；下一集应推进纸条的意义与双方关系，不能反复延迟打开纸条。
这个例子是虚构结构示意，实际生成必须遵守原文和用户授权的改编边界。
编剧自审与质检同步检查主角主动性、对手合理性、重复误会、无代价胜利、
只有动作截断的尾钩和没有后果的反转；单条短视频仍完成自身故事。

选择候选后，其 `rationale` 作为 `creative_direction` 传入场景、分镜和执行提示词。
场景资产记录叙事用途、布局、光色与固定特征；分镜携带场景描述及最近十二镜的动作、
机位、声音和素材变体，避免分批生成丢失视听衔接。固定时长下通过动作密度、停顿和景别变化
表达节奏，剪辑仍采用现有硬切能力。执行提示词保留节奏功能与原生声音模式的给定对白。

优势是让“电影感”和“吸引力”转成可检查的创作要求：人物选择推动因果，
线索提前出现并回收，开场承诺在结尾得到可见结果，场景与摄影服务故事。
风格建议基于题材与用户输入；没有近期平台样本时不宣称实时趋势，也不保证播放表现。
`creative_quality_service.py` 独立维护审稿与自动优化，复用 `GenerationOperations.text` 的缓存与预算，
每条问题保存具体位置、证据、建议及严重度。新增视频前按 20 镜头自动优化待生成提示词，
附已确认脚本、全集节拍与相邻镜头用于连续性判断；保留已确认剧情、旁白与镜头安排。
只为发生修改的待生成提示词重建请求，保留模型及参考图，已提交镜头不受影响。
完成后的内容指纹保存为质量笔记，续跑直接复用。已有任务查询与下载不进行新优化。
失败重试先查询原任务，确认失败后优化提示词，再同事务重置断点；运行中和已成功任务继续复用。
额外文本调用计入预算，缓存避免同一内容重复计费。已完成项目不会自动重写；
剧本、素材和分镜仍通过现有确认流程。文本审核与 mock 通过不能证明成片或投放效果。

生成前的结构修复先调用共用的 `repair_narration_timing`：仅处理未提交镜头的后期旁白，
按 `duration - narration_start` 计算可用窗口，用已有配音实测语速与保守估算共同限定
发音单位和停顿预算，压缩目标留出 20% 余量。验收预测优先使用指纹匹配的
已有音频实测语速，并额外计入新文本停顿、保留 5% 余量；不能再用每秒 3 单位
的保守创作目标否决同音色已能说完的内容。没有有效实测或配音配置变化时仍采用
保守估算，最终放行必须通过实际配音测量。收到仍超长的完整修订时，将单位数、时长、
超限内容反馈给下一次修订；每个失败输入最多两次尝试，断点续跑不重置同一输入的次数。
修复次数按输入指纹和压缩策略版本保存：新版策略可处理旧版已耗尽的明确失败，
同版同输入不会反复付费。新版将当前旁白、画面承担的信息和邻镜上下文分开，
提取一至两个核心消息，避免把动作描述逐句改写为仍超长的旁白。
旧断点的完整回执优先本地验收，复用存档不占用新增文本修订次数，未知请求仍阻止提交。
两次仍未通过时，保存明确的逐镜原因并在新增画面审稿之前停止；
界面显示“请先修改超长旁白”，不再让重复点击成为无进展的任务。
只有合格原文才进入重新配音，实测仍超时则使用新语速继续剩余尝试。
保留最初旁白和音频；原生对白、已生成视频及结果未知的提交不在此链路中重写。

画面修复把同一根因的具体建议与证据合并，保留诸如“2.4–4.5 秒照亮证据”的精确要求，
并以声音窗口、完整旁白和素材容量作为优先硬约束。每次请求仅携带问题镜头、
必要邻镜及相关素材的完整细节，同时保留确认剧本、来源与全集剧情节拍；
合并补丁时仍校验整集及冻结边界。已有检查在指纹一致时复用，无效或无改动补丁不重复审稿。
有效修改后仍进行独立审稿和逐项方向复查，遗漏、重复检查或仅声称解决均不能放行。
这减少无关上下文与无效往返，并不保证真实模型每次一轮通过，最终成片仍需质量复核。

文本请求成功接收完整正文后，`TextProvider` 先通过请求上下文中的回执写入器持久化原文、
用量和结束原因，再做 Schema 校验。中断时留存的 `received` 状态在续跑中本地解析，
费用结算保持幂等，不重发 POST。分镜优化的待应用回执只有在整集输入指纹仍一致时才复用，
随后仍校验整集补丁并独立复查；输入已变化的旧回执保留存档。
已完成 HTTP 响应却缺少正文的情况记为格式失败并保存原响应，不误记为未知提交。

读取超时且未收到完整正文时，无法据 HTTP 200 响应头判断是否已生成或计费。
此时保留 `submitting`、请求提交时间、Schema 与有限故障诊断，不自动重发付费 POST。
所有选中集在第一笔新审稿或配音调用前统一检查旧分镜优化请求，
仅阻断原修复涉及的待制作镜头，未知范围则保守阻断；查询已有视频任务不受此检查影响。
界面明确显示“分镜优化的文本请求未收到完整结果”，避免将其误认为视频生成失败。
这可防止重复审稿与本地中断后的重复付费，但不能消除网络故障，也不能补造未收到的正文。

可运行示例（在 mock 模式下验证链路，real 模式会按原有预算规则调用模型）：

```python
import asyncio
from app.config.settings import Settings
from app.domain import Brief, Stage, Submit
from app.storage.local_store import Storage
from app.server.service.production_service import ProductionService

async def main():
    settings = Settings(mode="mock", data_dir="./data/creative-demo")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    service = ProductionService(Storage(settings.data_dir / "studio.sqlite3"), settings)
    project = service.create(Brief(
        title="雨夜最后一班车",
        source="司机发现末班车上留下一个旧饭盒，乘客折返取回，说这是父亲每天为她准备的晚饭。",
        requirements="温暖微电影，用饭盒细节埋伏笔，开头提出疑问，结尾以动作兑现情感",
        style="生活纪实，冷色雨夜与暖色饭盒细节，克制表演",
        episode_seconds=60, shot_seconds=5,
    ))
    service.save_note(project.id, "strategy",
        "受众：城市通勤者；开场：空车里响起饭盒碰撞声；"
        "人物目标：乘客找回饭盒，司机寻找失主；"
        "结尾回收饭盒线索，不增加灾难反转；"
        "主要场景为停靠的车厢，门口距离表现迟疑，冷暖光支持情感。")
    job = service.submit(project.id, Submit(stage=Stage.SCRIPT), "creative-demo")
    await service.execute(job)
    print(service.project(project.id).candidates[0].model_dump_json())

asyncio.run(main())
```

离线验证：`PYTHONPATH=. .venv/bin/python scripts/verify_creative_pipeline.py`。
自动优化验证：`.venv/bin/python -m scripts.verify_creative_quality`，覆盖独立审稿、两轮修订、
剩余建议不阻断、缓存复用、已确认剧情保留、提示词请求同步与身份保护。
mock 剧本仍为流程样例，创作品质须通过真实模型输出与人工审阅评估。

| 模块 | 职责 |
| --- | --- |
| `app/domain/values.py`、`entities.py`、`commands.py`、`chat_commands.py` | 公共值类型、项目实体和应用命令，无 HTTP 依赖 |
| `app/config/settings.py`、`studio_loader.py` | 读取统一 YAML/数据库配置，装配模型目录和持久化参数 |
| `app/prompt/**/*.md`、`production.py` | Markdown 模板和参数渲染，使用 `{request}` 占位符 |
| `app/model/spec.py`、`catalog.py`、`runtime.py`、`providers/` | 能力规格、目录选择/校验、图模型连接参数、供应商协议 |
| `app/server/service/production_service.py`、`production_stages.py`、`generation_service.py` | 制作入口、阶段编排和可恢复模型调用，负责门禁、事务、断点和费用 |
| `app/server/service/file_service.py`、`media_service.py` | 文件登记、归档/恢复编排、签名与业务访问 |
| `app/server/service/content_service.py`、`project_storage_service.py` | 正文存取策略、项目组件拆装和账本业务规则，由 Repository/ProductionStore 组合调用 |
| `app/storage/local_store.py` | 通用 SQLite JSON 文档、事务和版本校验，不含制作业务 |
| `app/server/worker.py` | 单进程队列、重启恢复、远程查询与媒体待同步归档 |
| `app/media/processor.py` | FFmpeg、字幕及音视频处理，依赖注入媒体访问能力 |
| `app/storage/object_storage.py` | OSS/COS/TOS SDK、对象上传/下载/签名适配 |
| `app/server/service/conversation_service.py`、`stream_processor.py` | 会话恢复视图、持久事件生产与独立订阅 |
| `app/server/bootstrap.py` | 应用装配及生命周期 |
| `app/server/request/`、`routes/`、`controllers.py`、`middleware.py` | DTO、分资源路由、装配、认证、错误映射和日志 |
| `app/agent/production_tools.py` | 当前会话制作工具；图与 SSE 编排在 ChatRuntime |
| `app/storage/repository.py`、`production_store.py` | 可配置 SQL/RDS、OpenSearch、Redis 组合；SQL 真源、制作 outbox 和故障恢复 |
| `app/agent/chat_runtime.py` | 会话流事件、模型切换与检查点，用户可见身份始终为 ThinkReel |
| `frontend/src/`、`app/static/` | React JS 组件与 API/SSE 状态管理；Vite 构建产物随 wheel 发布 |
| `app/cli/` | POST API 命令行客户端 |

`app/server` 统一容纳 HTTP 接口、共享业务服务、后台任务和生命周期装配。
路由、Agent 和 Worker 调用 `app/server/service` 中的服务，服务负责制作用例、文件管理、
会话恢复与事件流编排，可使用 domain、model、persistence 和 media。
服务层不依赖 FastAPI、Starlette、请求 DTO、路由或启动入口；Agent 只引用 server 下的 service，
不会因复用业务服务而装配 HTTP 应用。每个业务服务仅在 `app/server/service` 保留一份实现。
Repository/ProductionStore 组合调用正文与项目存储服务，底层数据库和对象存储客户端保持独立。
domain 不依赖基础设施或 FastAPI；通用 Storage/Database 只提供查询、事务、CAS 和索引原语，
业务状态规范与校验由 Service/Manager 负责。对象存储 SDK 位于 persistence，文件清单和归档策略位于 server/service。
异步制作阶段、生成结果保存和任务检查点通过 `app.server.service.async_io` 在线程执行同步 SQL/SDK，
取消时等待在途 I/O 退出，保持付费前 submitting 落盘与停机锁的先后顺序。
`app/server/worker.py` 直接实现 Worker；`app/media/registry.py`、`app/media/object_store.py` 只作旧路径兼容导出；
无调用的 `flow` 与旧 model_config 已删除。model 不再只有 providers，domain 仍承载共享的领域对象和命令。

`app.server.bootstrap:create_app --factory` 是正式启动入口；导入模块不创建目录或连接数据库。
`app.server.api:app` 通过延迟兼容保留旧部署方式。生命周期即使启动失败也回收 Worker 和聊天资源。
`scripts/verify_architecture.py` 自动检查依赖方向、导入无 I/O、服务装配与大驼峰/snake_case 请求。

制作进度由后台 `jobs.events` 的真实检查点与项目已保存产物驱动。阶段开始记录明确的 `stage`，
后续检查点延续该阶段，日志仅保留最近 200 条时仍能识别当前子阶段。
旧任务兼容“开始 stage”记录；自动任务显示当前子阶段，不把本轮完成当作成片完成。
界面每三秒读取会话快照，聊天流期间只更新制作快照，保留正在流式输出的回答。
制作区独立于聊天消息，宽屏对话在左、制作在右，1180px 及以下通过工作区按钮切换；组件保持挂载，保留素材位置和输入草稿。
宽屏对话默认占可用宽度的 45%，可拖动分隔线或用左右方向键调整；双击/回车恢复默认。
对话与制作区分别保留至少 360px / 440px，同浏览器会话记住用户选择的比例，窗口变小时自动限制实际宽度。
聊天回复只滚动对话区，查看历史时出现新回复提示；窄屏查看制作区时，新回复只提示，不切换工作区。
制作区顶部可展开当前步骤、任务等待时间、最近步骤时间和最近记录，制作区底部保留简要状态。
模型、技能与制作参数通过输入框的设置按钮展开浮层，浮层内部滚动，上传与发送按钮保持可见。
制作区的分镜工作台按集和镜头展示画面动作、运镜、对白/旁白、声音与引用素材；
底部「查看分镜」可定位工作台，选择镜头后定位详情，支持前后切换。
分镜首稿通过 `Episode.storyboard_draft` 独立保存，每轮可用修订在复审前更新，
因此首稿返回后无需等待自动审稿结束即可查看。草稿不计入正式镜头完成数，
不参与分镜确认或视频提交；审稿完成后写入 `shots` 并清除草稿，
审稿失败保留待复核草稿，素材变更或替换分镜清除失效草稿。模型首稿尚未返回时显示等待状态。
可运行 `PYTHONPATH=. .venv/bin/python scripts/verify_storyboard_preview.py` 离线验证保存、复审、定稿与失效清理。
分镜内容与视频片段状态分开展示：「分镜已生成」不代表视频已生成。
视频面板在提交前检查分镜确认、参考素材/变体和视频提示词；未满足时提供返回相应准备步骤的入口，
分镜确认仍须用户显式操作。仅已提交视频任务或已保存片段出现在视频任务历史入口。
剧本、参考图、变体、分镜、提示词、视频、配音和导出按实际完成数量统计，
分集阶段只统计本次所选集。百分比仅表示当前阶段的完成项比例，没有模型内部进度或预计剩余时间。
未知总量的素材梳理/后处理只显示步骤；单次模型调用等待时不推进百分比。
视频有 task_id 后等待生成，结果返回后等待下载，保存 clip 后才计入完成。
结果区展示逐镜头清单，按 `remote.status` 区分生成中、下载中、提交待核实和失败；
只有 `clip.file` / `clip.filename` 已保存时才开放播放和下载。底部状态条的“查看镜头”
可展开同一清单，每三秒随快照更新；不追加聊天、不自动切换正在播放的镜头。
预览沿用鉴权文件解析与过期地址刷新，单镜片段明确标注尚未合并后期配音、字幕和剪辑。
任务结束或失败后仍保留已完成片段入口。镜头选择键包含集号，避免多集镜头编号重复。
逐镜头预览可运行 `PYTHONPATH=. .venv/bin/python scripts/preview_shot_progress.py`，
在 `http://127.0.0.1:18083` 打开“镜头逐步预览”会话，观察本地测试片逐项完成和清单更新；
全部数据位于 `data/tmp/verification/.shot-preview-*` 独立临时目录，不调用真实模型。
任务历史按 `updated_at`（缺失时按 `created_at`）从早到晚展示，默认折叠旧任务，
最新结束结果单独放在记录区底部并显示时间。新任务执行期间只展示当前进度，
旧失败属于历史记录；当前失败在制作区底部持续提示，错误摘要与折叠详情分开。
MiniMax 轮询保留 `task.error` 的有限 `code/message` 字段；终止时写入镜头的 `remote.error`，
任务错误包含集号、镜头编号与原因，余额不足提示指向供应商账户充值。
失败日志记录错误码、经过过滤的供应商错误消息、中文原因，以及项目、制作任务、集号、
镜头编号和供应商任务 ID。轮询返回 `failed/cancelled/expired` 时输出 ERROR 级“模型失败”，
不会再将远端失败记录成普通 INFO 返回；缺少原因时明确写“供应商未提供具体失败原因”。
`diagnostic_context` 使用 ContextVar 将制作任务与镜头身份传入供应商调用，
并在退出时恢复，避免并行调用之间串用上下文。HTTP/业务错误记录状态码、有限的
`error.code/message` 或 `base_resp.status_code/status_msg` 和供应商请求 ID；
超时与连接失败使用明确的类型说明，不记录原网络异常中的地址。
Worker 的“制作任务失败”同时记录原因和异常位置（文件、行号、函数），不再只有 `ValueError`。
日志不写完整请求/响应、提示词、密钥或签名地址；错误消息经过过滤并限制为 800 字。
不自动重新提交失败的付费任务。
离线验证：`PYTHONPATH=. .venv/bin/python scripts/verify_video_failure.py`；
`scripts/preview_shot_progress.py --fail` 在 `http://127.0.0.1:18084` 预演失败提示和历史记录折叠。
日志验证：`PYTHONPATH=. .venv/bin/python scripts/verify_model_logging.py`。排查时可执行：

```bash
rg '模型失败|模型镜头失败|制作任务失败' data/logs/app.log
```

余额不足的失败日志示例（ID 使用占位符）：

```text
ERROR 模型失败 {"job_id":"JOB_ID","project_id":"PROJECT_ID","stage":"video","episode_number":1,"shot_id":"ep1_sh08","shot_order":8,"provider":"minimax-video","model":"MiniMax-H3","call_id":"CALL_ID","task_id":"TASK_ID","status":"failed","error_code":"1008","error_message":"insufficient balance","reason":"供应商账户余额不足"}
```
图片分别显示等待模型返回和等待下载的实际张数，保存为 ready 后才计入完成。
验证：`npm --prefix frontend run check` 和
`PYTHONPATH=. .venv/bin/python scripts/verify_production_progress.py`。
浏览器验证可运行该脚本的 `--serve` 模式，在 `http://127.0.0.1:18080` 使用独立 mock 项目，
点击“继续制作所选集”观察变体逐项完成及分镜确认停点，不产生模型费用。

## 原工程复用链路

```mermaid
flowchart LR
    UI[Chat / 模型和技能选择] --> API[原服务入口兼容 app.server.api]
    API --> Chat[ChatRuntime]
    Chat --> SM[SessionManager / Conversation / SessionUtils]
    Chat --> MM[MemoryManager / 长期偏好]
    Chat --> DM[AgentCache / AgentRuntime]
    DM --> AF[原 AgentFactory]
    AF --> LC[LangChain 文本模型]
    AF --> SK[原技能加载机制 / SKILL.md]
    AF --> SA[原子代理注册机制 / task]
    AF --> LG[LangGraph / AsyncSqliteSaver]
    LG --> TOOLS[制作工具]
    TOOLS --> PS[ProductionService]
    PS --> Worker[持久化 Worker / 模型协议 / FFmpeg]
    Worker --> Cards[结果卡片 / 人工确认]
    API --> Logs[原日志配置 / RequestIdFilter / 日轮转]
```

| 原工程模块 | 当前实际复用方式 |
| --- | --- |
| `app/engine/config.py`、`factory.py` | 保留配置、技能装配、工具、中间件、沙箱、子代理与租户扩展；注入文本模型及异步检查点 |
| `app/engine/runtime.py`、`cache.py` | 运行包装和会话/模型缓存；替换旧 wheel、Redis 与 OAuth 耦合 |
| `app/engine/skill/loader.py`、`skill/library/` | 保留技能加载机制，九项短视频技能覆盖策划到发布复盘；工厂将技能暂存到会话工作区 |
| `app/engine/subagent/registry.py` | 保留动态注册与发现；默认专家改为编剧、视觉导演、后期 |
| `app/engine/middleware/`、`sandbox/`、`checkpoint/` | 默认受限文件系统；Daytona/E2B/Volc 使用独立扩展；检查点支持 memory/sqlite/custom，旧 LanceDB 明确不支持当前协议 |
| `app/context/session_memory_state.py` | 沿用消息结构、原始工具轮次、精简/转换助手函数；当前运行调用其记忆检索接口 |
| `app/context/session_manager.py`、`memory_manager.py` | 异步接口、消息 ID 与记忆语义；SQL 实体/正文引用与批量分页 |
| `app/storage/database/schema.py`、`repository.py` | SQLite/MySQL 统一实体契约与事务、索引 outbox；本版本使用新库基线 |
| `app/protocol/` | 沿用 RUN、TEXT_MESSAGE、TOOL_CALL、STATE_SNAPSHOT SSE 协议；修正文本事件角色校验 |
| `app/config/`、`app/utils/` | 复用 YAML、请求 ID 日志、轮转、日期、文本、序列化、重试等基础工具 |
| `run.py`、`app/server/api.py`、`bin/` | 保留入口与脚本用途，改为本地项目配置及安全的安装/打包流程 |

会话消息短正文或原件引用与元数据在同一事务写入，计数与唯一序号由 SQL 锁保护。每个会话一个异步锁，防止模型切换或界面确认与聊天并发；不同会话可独立处理。`app/server/service/stream_processor.py` 分离生产者与订阅：事件与回合 event_count 通过 CAS 同事务提交，再通知独立订阅读取；当前实体直接读取 SQL。订阅取消只结束读取，后台回合继续运行。

`request_id` 在运行中和完成后都指向同一生产者；`FromIndex` / SSE `id` 游标支持只续接未消费事件。React 在网络中断时使用原请求和游标退避重试、去重，不重新追加用户消息。进程崩溃的回合保留部分事件并追加 RUN_ERROR、标记 interrupted，不盲目重放可能已产生制作副作用的工具。运行生命周期由单个 Agent 服务进程管理。

`RUN_ERROR` 只在对应聊天回答中显示，不同时触发顶部通知；顶部通知用于请求、连接及界面操作错误。
即时事件与历史消息使用同一错误文案，不重复添加“处理失败”前缀。
对话步骤达到上限时明确提示查看项目进度，已提交的制作任务保持独立运行。

聊天默认图步骤上限为 1000，可通过 `CHAT_RECURSION_LIMIT` 调整（60–1000，重启生效）。
每次 `astream_events` 调用显式传入此上限，避免流式入口规范化配置时使用默认 25 步，
覆盖工厂中绑定的配置。
图步骤包含模型、工具和中间件节点，不等于模型调用次数。`ChatStepBudgetMiddleware`
在模型调用前检查 `RemainingSteps`，余量不超过 20 时直接结束本轮并返回进度提示，
不会再次调用模型、重新提交或取消后台任务。日志记录调用的 `graph_step` 和主动结束时的余量。
后台任务提交后最多查询一次进度，随后结束本轮；页面独立刷新制作结果，用户确认后再推进下一阶段。

回答 `message_id` 在回合注册时生成并持久保存，由 `chat_turns.message_id` 的唯一约束直接映射回合和事件日志；所有事件与最终历史回答使用同一 ID。事件按 `turn_id/event_index` 唯一序号分页，不再单独保存 `chat_message_streams`。`ConversationService` 将历史与运行中回答合并成窗口恢复视图，部分文本与游标取自同一日志快照。React 打开、刷新和切回会话时按 `active_streams.message_id + next_index` 接上后续事件。窗口的 AbortController 和版本号阻止旧订阅污染新会话。本版本不转换旧回合结构。

```mermaid
sequenceDiagram
    participant UI as React
    participant API as ChatRuntime
    participant SP as StreamProcessor
    participant SQL as Repository / SQL
    UI->>API: POST chat (RequestId)
    API->>API: 启动一次 Agent
    API->>SP: append(event)
    SP->>SQL: CAS 保存事件与 eventIndex
    SP-->>UI: data + id（下一条索引）
    Note over UI,SP: 网络断开，Agent 继续保存事件
    UI->>API: 相同 RequestId + FromIndex
    API->>SP: 订阅已有回合
    SP->>SQL: 读取游标后的事件
    SP-->>UI: 补发后续事件，继续等待新事件
```

事件日志随回合持久保存，无独立的 300 秒续接期限。`chat_events` 按回合 ID 和 12 位索引追加，
`chat_turns` 只保存有界状态及 event_count；SSE 每页读取 128 条，终止回合也会读完剩余页。
窗口已完成回答直接读取消息正文，运行中回答取同一事件快照的文本和游标。
使用新空库基线，不自动迁移旧回合 events 数组。
查询按用户/会话字段或主键前缀收敛，云端正文在元数据提交前写入，检索 outbox 分页恢复。
窗口全历史列表仍可能耗时；当前没有聊天历史保留/归档策略或分布式任务调度。
运行中断、游标范围、双订阅与 Redis 故障见 `scripts/verify_stream.py`；
300 条事件分页及固定大小回合见 `scripts/verify_capabilities_events.py`。

消息级窗口恢复验证运行 `.venv/bin/python scripts/verify_message_resume.py`；真实 HTTP 断流与完成边界验证运行 `node scripts/verify_stream_client.mjs`。前者的 `--serve` 模式在 8011 端口提供分阶段演示任务，用于浏览器验证刷新和来回切换，不调用模型服务。

SQLite 与 RDS 共用 SQLAlchemy 实体表：会话、消息、偏好、项目、组件、操作尝试、费用账本、产物历史与笔记等。云端 RDS 管理元数据与引用，OpenSearch 保存不可变正文，对象存储保存媒体；三者必须同时配置。本地短正文存 SQLite，超限正文存本地文件。正文先写、元数据后写；删除先移除元数据、再由 outbox 清理正文和投影。后台 bulk 使用外部版本，搜索命中回 SQL 校验。Redis 为可选适配；SQLite 图检查点与媒体目录分别配置，完整契约见 [存储说明](storage.md)。

```mermaid
flowchart LR
    API[server 控制器] --> Runtime[ChatRuntime / DeepAgents]
    Runtime --> Tools[production_tools]
    Runtime --> Managers[SessionManager / MemoryManager]
    Managers --> Repo[Repository / SQL 事务及 CAS]
    Repo --> Local[本地 SQLite]
    Repo --> RDS[RDS / 统一实体表]
    Repo --> Blobs[ContentService / 云端正文或本地原件]
    Blobs --> Bodies[OpenSearch 不可变正文]
    Repo --> Outbox[SQL outbox / 后台版本 bulk]
    Outbox --> OS[OpenSearch 检索投影]
    Runtime --> Checkpoints[可配置 SQLite 图检查点]
    Tools --> Service[ProductionService / Worker]
    Service --> Store[ProductionStore / 事务及修订]
    Store --> RDS
    Store --> Local
    Store --> Blobs
    Store --> Outbox
    Service --> Factory[ProviderFactory]
    Factory --> Models[Seedance / MiniMax H3 / Seedream / GLM / 文本 / 语音]
```

确认按钮直接调用会话动作 API，保存操作记录及结果。自然语言确认工具要求最近的用户消息有明确确认/修改意图；具体目标仍需 Agent 正确解析，关键素材推荐使用带目标 ID 的按钮。制作服务自身校验依赖与确认状态。

按钮确认使用 `PRODUCTION_ACTION` 事件单独保存目标、结果、反馈和时间，不再添加用户/助手聊天对。
动作响应的 `action_notice` 用于短暂反馈；卡片按钮显示保存状态，汇总显示实际已确认数量，
操作记录默认折叠，展开可查看名称与修改意见。连续确认只更新同一提示，不堆叠通知或自动滚动。
旧“界面操作 + 固定回复”消息对在读取时折叠为记录，SQL 原文保留；
真实聊天回合的用户消息及无法可靠识别的消息仍正常展示。
相同 RequestId 返回已存结果，不重复确认；失败操作不能返回成功提示。
验证：`PYTHONPATH=. .venv/bin/python scripts/verify_confirmation_interaction.py`；
该脚本 `--serve` 模式在 18082 端口提供独立 mock 浏览器验证环境。

项目根、组件、操作尝试、追加账本和任务分别存储，低频扩展字段使用 JSON。项目 `revision` CAS 保护整组修改；同一项目串行处理制作状态，项目执行期间禁止并发人工修改。文件放在素材目录，数据库保存相对路径、校验信息和供应商来源。

Worker 按 `MAX_INFLIGHT_PROJECTS` 启动有界执行槽，默认 2，范围 1–4；设为 1 恢复全局串行。
SQL 领取先锁项目行，再复核有效租约并领取任务：SQLite 使用 `BEGIN IMMEDIATE`，
MySQL 使用项目行 `FOR UPDATE SKIP LOCKED` 和任务锁定读，跳过已执行项目，优先恢复该项目过期任务。
本地执行槽还排除正在执行业务或重试最终状态保存的项目，避免租约到期后本进程自行重入。
每个执行槽独立续租、回队与保存终态；停机等待所有槽及同步存档退出后释放数据目录锁。
任一执行槽出现 SQL 故障时 health 仍报告未就绪；索引与媒体归档继续独立运行。
项目并发上限属于当前 Worker，图片和视频上限仍按项目任务计，供应商请求总量会随项目并发增加。
不会削减审稿轮次、思考配置或输出额度，也不会自动重发未核实的付费请求。

```bash
# 写入 .env 后重启服务；不同项目同时运行，同一项目串行。
MAX_INFLIGHT_PROJECTS=2
# 离线验证草稿、修订、失败续跑、并发上限、项目互斥、租约恢复及停机取消。
.venv/bin/python -m scripts.verify_speech_plan_regression --only verify_script_preview_concurrency --only verify_runtime_fixes --only frontend-check
```

并发验证使用真实 SQLite、独立 SQL 连接与 Worker，不调用付费模型；本轮未连接真实 MySQL 实例。

参考图和变体按 `MAX_INFLIGHT_IMAGES` 有界并行，默认 3 路，允许 1–8，设为 1 恢复串行。
每个工作协程覆盖模型请求与下载；共享异步锁串行保存预算、提交标记、产物修订与任务检查点。
先存档 `submitting` 再发请求；已完成图片直接复用，结果已返回的图片续跑只下载，
未核实的提交不会隐式重提。任一请求失败后停止取新图片，等待已发请求完成归档再报告错误；
任务取消时等待子任务及同步存档收尾。参考图仍须完成并经用户确认后才进入变体阶段。
36 张、每张约 15 秒时，3 路并发理想约 3 分钟；实际受供应商限流、下载和存档影响。
离线验证：`PYTHONPATH=. .venv/bin/python scripts/verify_image_concurrency.py`。

`projects` 为根设定，领域对象由组件/操作/账本组装；`jobs` 为 SQL 租约队列。
`artifacts` 初始快照与后续增量和项目更新同事务，
`production_notes` 保存策略/评审/质检/发布/分析。历史增量包含 `base_revision`、`project_revision`，
`content.changes` 是由 `/` 分隔的字段及数组索引路径，`content.removed` 是移除路径。
generation_operations 保存付费恢复状态和文本结果引用；云端文本结果正文存 OpenSearch。
账本只追加 project_ledger，不在产物修订中重复复制。
媒体 MP4/图片/WAV/SRT 不写入 Redis 或 OpenSearch，磁盘保留工作副本；云端必须归档到 OSS/COS/TOS。
SQL `media_files` 保存文件名、对象键、原 provider/bucket、大小、MIME、SHA256、归档待同步状态。
供应商临时 URL 只作为来源，历史访问按文件清单恢复和校验；参考图在实际提交模型时重新签名。
云端正文读写需要 OpenSearch 可用；Redis 和异步检索投影故障不改变 SQL 的元数据职责。
SQL 不可用时停止元数据写入，不自动切换到本地数据库。

HTTP 层仅绑定请求 DTO、调用服务和返回 JSON/SSE/文件。请求模型继承 `ApiRequest`，
复用领域约束并生成大驼峰参数与说明；域对象、供应商 JSON 与 SSE 保持原协议。
所有业务接口 POST，页面上传、轮询和媒体地址解析使用相同鉴权路径。
限时签名 GET/HEAD 专供原生播放器，支持 Range；签名不写入历史记录，页面可重新解析。

## 付费调用与故障边界

```mermaid
sequenceDiagram
    participant W as Worker
    participant S as ProductionService
    participant DB as SQL / SQLite或RDS
    participant V as 模型服务
    W->>S: 执行镜头
    S->>DB: 预留费用 + submitting 标记
    S->>V: POST 视频生成
    V-->>S: task_id
    S->>DB: 保存 submitted + task_id
    S->>V: GET 任务状态
    V-->>S: succeeded + video_url
    S->>DB: 保存 URL
    S->>S: 下载视频
    S->>DB: 保存镜头文件
```

POST 返回之前崩溃：保留 `submitting`，不自动重提；用户从供应商后台补录任务 ID，或核实后显式允许再次付费。

拿到 URL 后下载失败：保留原 task_id，重试重新查询该任务获取当前视频地址，不重新生成。
已归档参考图在变体/视频请求前重新签名；图片供应商的临时结果过期且尚未下载归档时，仍需人工提供可用来源。
长文摘要与文本结果按输入内容摘要缓存，但失败的格式校验不会自动生成第二次付费请求。

Worker 每 0.5 秒检查活动任务的取消标记，及时中断等待中的模型请求；同步存档收尾后才释放租约和制作槽位。
页面的阶段提示与底部任务栏提供“停止制作”，直接调用 `POST /api/jobs/{id}/cancel`，
不经过聊天模型或项目制作锁，也不受聊天忙碌状态影响。排队任务立即取消，运行任务先显示“正在停止制作”，
由 Worker 收尾后更新最终状态；取消与进度保存发生版本冲突时最多重新读取并写入三次，重复取消不改写任务。
聊天订阅停止仍只断开回答，不等于取消制作。前端合并取消结果时校验当前会话与请求版本，
过期轮询不能清除已确认的取消标记，切换会话后也不会被旧请求覆盖。
明确切换题材会先取消旧项目未结束的任务，再关联新项目并提交新剧本；旧结果、请求状态和账本保留。
已经开始的供应商请求可能继续执行并计费，已收到的结果会先保存；当前没有调用供应商远程取消 API。
停机取消 FFmpeg 子进程，本地任务下次启动继续。

同一数据目录使用文件锁限制一个 Worker，适用于 macOS/Linux。扩展到多机时还需数据库任务领取、租约及账号限流；直接增加 Uvicorn Worker 不受支持。

Worker 对同步、队列读取、任务领取及结果保存设置调度异常边界，检测到存储异常后按 1–30 秒退避重试。
领取保存结果不确定时保留任务 ID 并重新读取；业务执行完成后保留结果，仅重试最终状态保存，避免再次执行已完成的付费请求。
仍未知的供应商提交继续使用原有 submitting/task_id 恢复规则。停机取消时等待当前线程 I/O 退出后才释放目录锁。
`POST /health` 根据 Worker 存活和最近调度就绪状态返回 200/503，存储恢复后自动恢复就绪。

## 模型适配边界

统一目录声明 `aspect_ratios`、`durations`、`resolutions`、图片 `size_profiles`、`max_reference_images`、
`reference_mode`、`native_audio`、`voice_ids` 和语音参数，API/前端/服务共用。
默认 I2V 使用 `first_frame`，可为实际支持参考图的模型配置 `reference_images`。
执行请求保存选中的模型 ID，续跑发现模型名变更时拒绝继续。
视频提示词输入、输出统一使用 `shot_id`；模型可回显 `duration`，但必须与已确认分镜一致，
由服务核对后仍使用原分镜时长。其他未知字段继续拒绝，模板给出明确的最小 JSON 输出示例。
文本结构校验失败或截断时，将原始响应及用量保存为 invalid，正文仍通过通用内容引用存储，
错误信息只列结构和字段路径。修复兼容规则后可本地重解析同一缓存，不追加预算或再发 POST；
旧版本未保存返回的 submitting 调用仍需人工核实，不能当作已获得结果。
完整文本响应在解析前保存为 `received`，恢复时只做本地解析和幂等结算。
项目内存版本号只在存储事务成功后前进，回执存档单次失败不会导致补存版本冲突。
自动优化中发现旧文本请求待核实时，会在新增审稿、配音和视频请求之前停止；
制作页展示「文本制作恢复」，普通继续按钮不再创建必然失败的任务。
完整补丁在原分镜未改变时直接复用；缺少完整正文的请求必须明确接受可能再次计费，
恢复只归档指定请求并与本集续跑任务同事务入库，其他请求、产物和费用记录保持不变。
聊天工具 `recover_production_text` 使用相同链路。通用任务重试须提供明确的
`TextInputKeys`，不再批量清除项目所有未确认的文本、图片、配音和视频状态。
每集当前仅有一个自动优化记录，有未确认请求时不能用其他镜头的优化覆盖该记录；
旁白修订则记录集数和镜头范围，不阻止范围明确的其他镜头。历史请求若无法确定范围，
保留阻塞保护，不能猜测归属后自动重发。
暂停提示属于可选展示字段，读取历史暂停记录和生成预检提示时共用默认消息：
缺失、空白或非字符串消息不会中断制作；已有有效说明保持不变。
后端修复须重启 `run.py` 所在进程才能生效，仅刷新网页不会替换 PyCharm 进程中已加载的代码。
分镜按模型输出额度分批生成，每批最多 8 镜；DeepSeek 的分镜创作与结构修复使用独立
`storyboard_max_tokens: 32768`，通用聊天额度不变。截断响应只提取已完整闭合且明确填写
台词、起止状态等字段的连续镜头，仍经过结构、衔接、参考能力、声音和创意校验后才能落库。
参考能力修复允许清理明确未出镜的冗余人物绑定；已出镜人物、匿名多人及归属不明的参考
不能仅删除绑定。明确的“画外传来某人的声音”不视为人物出镜，其他动作描述仍须绑定。
修复结果如改动受保护字段或仍不合格，会携带具体镜头与字段反馈，
在两轮上限内纠正；已制作镜头、原生台词和范围外镜头保持不变，通过后才替换原稿。
升级后还会查找同模型、同镜头标识及受保护内容一致的完整缓存调整稿，
重新通过当前结构、衔接和参考能力检查后复用；不因提示词或校验规则更新重复付费。
生成结果中的旁白估算节拍如未完整拼接原文，会使用现有节拍编排器在候选副本上
按完整旁白及原有时间窗本地重建，不额外请求模型；原生对白与实际音频时间窗仍严格校验。
未完成的末镜保留在原始响应中，不补写、不送入视频生成；后续批次承接已完成镜头。
续跑优先识别旧版 20 镜批次及未确认请求，复用完整镜头不会再次请求或计费。
若截断发生在首个镜头内，按次减半批次并分别缓存与核算新请求；单镜仍截断则明确停止，
后续续跑继续命中原缓存，不反复付费。费用预估同步使用分镜批次和专用额度。
离线验证：`PYTHONPATH=. .venv/bin/python scripts/verify_storyboard_truncation.py`。
离线验证：`PYTHONPATH=. .venv/bin/python scripts/verify_text_response_recovery.py`。
字段优先级与可运行配置见 [模型配置参考](models.md)，完整容器与依赖矩阵见 [部署指南](deployment.md)。

GLM 图片适配为文生图，Seedream 4/4.5 支持参考图，MiniMax image-01/live 支持人物主体参考；变体阶段按模型/素材类型传入已确认参考图。素材约束与审核用于减少漂移，不等于严格身份保持。MiniMax H3/H3 Max 使用独立 v2 提交与查询接口，将任务状态归一为服务的 status/content.video_url 格式，不发送 Seedance 专属开关。Kimi、DeepSeek、GLM 与 MiniMax 文本均使用兼容的 chat completion JSON 输出接口。

实际剪辑先检查全集视频长度、配音长度及字幕时间，再统一每镜帧数和音频采样数，PCM 中间音轨拼接后只编码一次 AAC。
后期配音模式排除视频原声，原生模式保留原声；切点使用 5ms 音频淡入淡出，全集统一响度。
默认字幕以同源配音句段的实测声音边界为粒度；逐字字幕需要 ASR/强制对齐，原生字幕须提供已校准时间轴。

旁白采用三层时长控制。生成前以每秒约 3 个汉字保守估算，标点不计发音字数，
但为逗号/顿号预留约 0.15 秒、句间/分号约 0.3 秒、省略号约 0.5 秒；
英文按词折算、数字按位估算，情绪/发音差异仍须试听。`shot.narration_timing` 保存估算与风险。
结构有效的整批分镜先存档，然后通过 `prepare_narrations` 提前准备旁白：
明显超时先压缩，再生成配音并实测；估算合格但实测超时的旁白也在同一流程中修订、复测。
分镜阶段和视频生成前门禁共用这条链路，复用已有音频与完整文本响应，
同一输入最多提交两次新文本修订；未知请求先核实，不能自动重复付费。
`narration_timing.preparation_status` 保存准备中、就绪或待审阅状态。
原稿、原配音与其他镜头保留，自动修订仍不能满足要求时继续准备其他镜头，并留下具体调整入口。
字数估算不再阻止分镜保存、确认或单独修改旁白。
配音先保存为 generated，再用 FFmpeg 读取实际音频时长，保存 `voice.seconds`、
`voice.duration_status` 和旁白实测记录，之后才标记 ready。实测失败续跑只测量，不重新合成。
视频生成前，超出镜头时长 0.1 秒以上且可在 15% 调速内容纳时用 FFmpeg `atempo` 本地加速，
保留 `voice.original_audio` 与 `speed_adjustment`，再次实测；不重新合成或改写已确认台词。
视频门禁先运行自动准备，只有自动处理仍未通过的镜头才进入待优化报告；
剪辑再次实测以避免截断台词。界面显示估算/实测与原文，可修改本镜旁白后重配，
保留已有视频及其他配音；需要改变整体镜头安排时仍须创建新版本并审阅。
验证：`PYTHONPATH=. .venv/bin/python scripts/verify_narration_timing.py`。

## 视频生成前门禁

`production_preflight_service.py` 在 Service 层集中检查批量、单镜生成及确认失败后的重试。
整批所选集先检查，任一目标镜头不通过时不提交任何新视频；已有任务查询和下载不受门禁影响。
最终 `GenerationOperations._video` 在费用预留与提交断点存档前再次校验内容指纹并重新签发参考 URL。
断点中的 `submitting` 仍阻止自动重复付费；重试始终先查询原任务，失败后才检查并重置断点。
旧项目报告默认空，首次生成补做检查，旧的已提交任务仍只查询。

优势是把可验证问题放在昂贵步骤之前：先复用或生成配音并实测、统一字幕文本和句段时间区间；
按供应商实际参考容量优先保留人物，多参考模式先传已确认人物主图，再传绑定变体及场景；
人物超过容量或实际使用的图片不可用时明确阻断，避免模型静默截掉人物。
视频提示词加入统一人物固定特征，跨镜文本审稿检查设定、动作负载与对白时长。
最多两轮修订后仍有 `blocker`，或 `timing/identity/execution/continuity` 类 `major` 时停止提交；
仅创作建议保留供参考。审稿未完成也不能放行新视频。
审稿分类规范化在 `CreativeIssue` 完成，通用存储不参与业务修复。连续性分类是有效技术意见，
不因模型使用该分类丢弃整份审稿；其它结构仍严格校验。
`GenerationOperations.text` 仅为此次分类扩展恢复旧提示词的等价缓存键，
相同推理配置的完整或待解析结果可复用，旧未知 POST 在改变额度后仍保留防重复保护。

`episode.preflight` 记录本次目标镜头及批次状态；`shot.preflight` 记录检查状态、
阻断原因、实测配音、字幕 cue、实际参考资产和验证边界，界面可在分镜详情查看。
指纹覆盖确认内容、全局素材、模型、音色配置及音频；复用检查仍重测音频并检查参考可用性。
新配音保存输入指纹，台词或音色改变不能误复用旧音频；历史音频缺少记录时提示试听确认。
旁白修改清除对应集的旧报告。剪辑再次实测，使用同一个 `narration_cue` 构造字幕，
字幕在实际首尾声音附近开始/结束，留出 30ms 余量，不覆盖配音首尾静音或默认延续到镜头结尾。

当前是句段级时间轴，不包含词级强制对齐；实际面容、服装与口型一致性仍需生成后复核。
原生声音只能在生成前估算台词时长，不能预先实测语音，也不声称口型已经验证。
如需逐字或原生对白精确字幕，须接入 ASR/强制对齐。

可运行离线示例：`.venv/bin/python -m scripts.verify_production_preflight`。
使用真实 FFmpeg 与供应商替身，验证整批第二集超时、人物容量不足、参考失效、
未解决身份冲突均为零视频 POST，本地调速保留原音频、检查缓存、单集范围及查询保护。
