<div align="center">

# ThinkReel

**从一个念头，到一部作品。**

将故事、长文和创意，变成可审核、可恢复的短视频制作流程。

[English](README.md) · [中文](README.zh.md)

[快速开始](#快速开始) · [演示](#演示) · [模型配置](#接入真实模型) · [文档](#文档) · [学习与交流](#学习与交流) · [商业授权](docs/licensing.md)

</div>

ThinkReel 是一个可自行部署的 AI 视频制作工作室。你决定故事方向、人物素材与分镜，Agent 负责衔接剧本、参考图、配音、视频生成和后期合成。它面向短剧、故事解说、微电影与分集内容创作，也为开发者提供制作 API 和 CLI。

公开版本采用 **[AGPL-3.0-only](LICENSE)**，另提供须单独约定的 **[商业授权](docs/licensing.md)**。第三方代码保留原许可证。

## 演示

### 实际成片：三日凌空

「三日凌空（含旁白版）」由 ThinkReel 实际制作：6 个镜头合成为 60 秒竖屏短片，包含中文旁白、原声与中英双语字幕。下方可直接播放完整成片；展示版本压缩至约 9 MB，保留完整内容。

https://github.com/user-attachments/assets/b5f71a68-4e9b-4bc5-a37c-8a46c2b939fe

### 实际成片：雪域晨光

三个镜头，从雪脊近景展开到晨光下的群峰，最后落在山脊上的人影。这部 30 秒竖屏短片由 ThinkReel 实际制作，保留原声和片尾中英双语字幕，可直接播放完整成片。

https://github.com/user-attachments/assets/cf7d88d6-8f2c-4e18-9458-f107603a378c

### 制作流程动画

[![ThinkReel 制作流程动画：分镜环节预览，点击查看完整演示](docs/assets/workflow-preview.gif)](docs/demo/workflow.mp4)

**[下载 120 秒演示视频](docs/demo/workflow.mp4)** · **[交互播放器源码](docs/demo/index.html)** · **[中文字幕](docs/demo/workflow.zh.srt)**

演示串联创意输入、候选剧本、素材确认、分镜、配音、自动质检、逐镜生成、任务恢复与分集交付。它是基于现有能力制作的动画演绎，使用虚构叙事案例；界面与进度是示意，不是一次真实模型调用的录屏，也不代表实际生成质量。GitHub 不直接运行 HTML，交互播放请执行：

```bash
python3 -m http.server 8090 --bind 127.0.0.1 --directory docs/demo
```

打开 <http://127.0.0.1:8090>，可播放、暂停、跳转章节、拖动进度和切换声音。播放器不调用模型或制作 API。素材来源与使用说明见 [演示说明](docs/demo/README.md)。

### 实际工作室截图

以下截图来自当前版本实际运行的中文工作室，展示真实模型项目「三日凌空（含旁白版）」：13 项参考素材已确认，6 个镜头已完成，已合成为一集 60 秒竖屏视频。截图包含实际生成的参考图与成片预览。

**素材审阅**：参考素材独立成区，可展开查看生成图片、视觉锚点与变体。音视频制作开始后默认折叠；截图展开了已确认素材，方便查看实际图片。

![中文工作室实际截图：参考素材审阅与分集状态](docs/assets/studio-references-zh.png)

**分镜审核**：在分镜工作台按集、按镜头检查画面动作、运镜、旁白、声音设计与参考素材，并查看生成前检查、配音实测和素材引用情况。

![中文工作室实际截图：分镜工作台与人工确认](docs/assets/studio-storyboard-zh.png)

**分集交付**：分集制作独占整行，预览已合成的 60 秒视频，下载 MP4 与 SRT 字幕，也可重新合成声音与字幕。

![中文工作室实际截图：真实项目成片预览与下载](docs/assets/studio-delivery-zh.png)

安装依赖并构建前端后，可另行体验无需模型密钥的离线示例（与上述真实项目不同）：

```bash
.venv/bin/python -m scripts.readme_demo --language zh
```

打开 <http://127.0.0.1:18099/?lang=zh>，选择侧栏的「最后一盏灯 · 离线演示」。示例创建独立临时项目，停在第 1 集分镜确认点；审阅并确认后点击「继续制作所选集」，再确认第 2 集分镜并继续，即可预览两集离线成片。按 `Ctrl+C` 退出后清理临时项目。可用 `--port 18098` 更换端口。

工作室顶部可切换 **中文 / English**，立即生效并记住浏览器偏好；新消息的回答使用所选界面语言。制作设置中的**创作语言**独立控制新项目的剧本、旁白和分镜，字幕语言也可单独选择。切换界面不会改写已有故事。字段、示例与离线体验方法见 [语言设置说明](docs/i18n.md)。

## 为什么使用 ThinkReel

| 能力 | 对创作的帮助 |
| --- | --- |
| 故事到分集剧本 | 整理长文、生成三个候选方向，独立审稿并进行有限轮次的自动优化，保留人工选择。 |
| 人物与场景参考 | 提取角色、场景与视觉意象，确认参考图后制作变体，为跨镜头一致性提供依据。 |
| 可审核分镜 | 将剧情拆为动作、运镜、旁白、声音与参考素材安排，确认后再进入视频制作。 |
| 逐镜生成与恢复 | 持久化远程任务编号、已完成素材和进度；中断后查询原任务并复用结果。 |
| 制作预估与模型选择 | 在可用模型和配置报价中选择，按视频时长、参考图与变体、配音和文本制作需求估算费用，支持手动指定模型。 |
| 声音、字幕与成片 | 配音实测与时间轴安排，本地 FFmpeg 合成分集 MP4、SRT，支持字幕烧录、响度归一和背景音乐混音。 |
| 自行部署与扩展 | 默认 SQLite 和本地媒体；可配置 MySQL/RDS、OpenSearch 及 OSS/COS/TOS，提供 API、CLI 和技能扩展。 |

## 制作流程

```mermaid
flowchart LR
    A["故事 / 长文 / 创意"] --> B["三个方向初稿"]
    B --> V["按自然语言修改一个或全部方向"]
    V --> B
    B --> C{"选择一个方向"}
    C --> R["只扩写并验收选中的剧本"]
    R --> D["人物与场景参考"]
    D --> E{"确认素材"}
    E --> F["分镜与声音计划"]
    F --> G{"确认分镜"}
    G --> H["提示词与制作前检查"]
    H --> I["配音与逐镜视频任务"]
    I --> J["FFmpeg 合成"]
    J --> K["分集 MP4 + SRT"]
```

选择初稿、确认素材、确认分镜是三个主要创作确认点。多集项目可先看三个方向的全剧走向与首集样稿，选中后只逐集扩写并验收这一份。自动制作推进到需要确认的位置后等待；审稿建议和技术冲突会保留为可查看的记录。失败恢复先核实已有任务，未知提交需要人工核实或明确允许再次付费。

选稿前，可以在某张卡片点「提出修改」、点「修改全部方向」，或直接在对话里说「把第二个方向改名为‘如果智能进化的答案不是人类，而是它们？’，保留正文」。也可以要求三个方向围绕同一命题重写说明和首集样稿，保留不同切入点。每次修改都保留上一版，完成后再选择，只有选中的方向会扩写成完整剧本。

制作开始后，仍可以直接在左侧对话修改右侧项目。建议说清要改的对象和想保留的内容，例如：

| 环节 | 可以直接在对话中说 |
| --- | --- |
| 参考素材与变体 | 把实验舱的第二张变体重做成冷蓝光，保留金属墙，先出候选。 |
| 分镜与视频提示词 | 只把第 1 集第 3 镜改成低机位，其他镜头不变。 / 只改这镜的视频提示词，先不生成。 |
| 视频片段 | 第 1 集第 3 镜已出片，把这一镜重做成更暗的光线，保留原作品。 |
| 配音、混音与字幕 | 只调慢第 1 集第 3 镜的旁白。 / 给第 1 集混入我上传的音乐，关闭字幕，保留画面。 |

局部编辑按指定镜头或分集执行。重做已生成片段会保留原作品；可能重复计费的重试须先确认。修改共享参考素材可能需要重做依赖分镜，对话会先说明影响。

## 快速开始

### 使用 Docker

需要 Docker Engine 与支持 `up --wait` 的 Docker Compose v2。镜像在本地从源码构建，包含前端、Python 依赖、FFmpeg 和 CJK 字体。

```bash
git clone https://github.com/ThinkReel/thinkreel.git
cd thinkreel
docker compose build
docker compose up -d --wait
```

打开 **<http://127.0.0.1:8080>**。默认是无需密钥的离线预演模式，运行数据保存在命名卷中。首次构建需要下载依赖。部署与恢复说明见 [部署指南](docs/deployment.md)。

### 从源码运行

需要 **Python 3.12–3.13、Node.js 22、npm、uv**，以及具备 `libx264`、AAC、`subtitles/libass` 的 FFmpeg；中文字幕需 CJK 字体。安装 uv 见 [官方安装说明](https://docs.astral.sh/uv/getting-started/installation/)。

```bash
git clone https://github.com/ThinkReel/thinkreel.git
cd thinkreel
cp .env.example .env
bash bin/install.sh
bash bin/frontend.sh build
bash bin/run.sh
```

打开 **<http://127.0.0.1:8000>**，API 文档位于 <http://127.0.0.1:8000/docs>。Python 依赖由 `uv.lock` 锁定，前端使用 `npm ci`。Python 3.13 用户可执行 `PYTHON=python3.13 bash bin/install.sh`。

### 制作第一个项目

在创作对话中发送：

> 请制作一个两集短片，每集 10 秒，每个镜头 5 秒。小镇钟表匠在暴风雨夜修好门口的灯，等待在海上工作的女儿回家。写实电影风格，暖金色灯光与蓝灰色雨夜，保留旁白。

1. 等待剧本候选生成，选择故事方向。
2. 在制作项目中审阅并确认参考素材。
3. 查看分镜、旁白和镜头安排，确认所选集分镜。
4. 点击“继续制作所选集”，完成后预览、下载视频和字幕。

仓库附有同类故事的结构化请求 [examples/brief.json](examples/brief.json)。默认 `MODE=mock` 实际运行 Agent 和制作流程，但使用确定性离线模型：参考图片只生成流程记录，视频是测试画面，配音是静音。它适合体验流程，不展示真实模型的推理或创作质量。

## 接入真实模型

在 `.env` 中设置 `MODE=real`，填写所选供应商密钥；在 `config/studio.yaml` 中确认可用模型 ID、能力和**正数单价**，重启后创建新项目。不能在同一项目中混用 mock 与真实素材。

```bash
# 已创建 .env 的用户直接编辑；首次配置可复制模板。
cp -n .env.example .env
# 编辑 .env 和 config/studio.yaml 后重启：
bash bin/run.sh
```

| 类型 | 已有适配 | 密钥变量示例 |
| --- | --- | --- |
| 文本 | DeepSeek、GLM、Kimi、MiniMax、OpenAI 兼容接口 | `ARK_API_KEY` / `DEEPSEEK_API_KEY` / `ZHIPU_API_KEY` / `KIMI_API_KEY` / `MINIMAX_API_KEY` |
| 图片 | Seedream、GLM-Image、MiniMax Image | `ARK_API_KEY` / `ZHIPU_API_KEY` / `MINIMAX_API_KEY` |
| 视频 | Seedance、MiniMax H3、万相 | `ARK_API_KEY` / `MINIMAX_API_KEY` / `DASHSCOPE_API_KEY` |
| 语音 | MiniMax Speech、Qwen3-TTS、CosyVoice | `MINIMAX_API_KEY` / `DASHSCOPE_API_KEY` |
| 联网检索 | Tavily | `TAVILY_API_KEY` |

模型可用性、规格与价格以你的供应商账号为准。配置报价为 `0` 表示未报价，真实模式拒绝调用；自动选择比较配置单价，不代表实时价格或质量排名。制作预估包含已提交费用及剩余制作费用，随素材、分镜和配音文本更新；素材数量或报价未确定时显示 `≥` 并说明缺项。文本按预计制作及首轮审稿次数、上下文和配置输出额度保守估算；额外修改、优化和重试会增加费用。项目不设置金额上限，已核算与待核算预估仍独立展示，最终以供应商账单为准；聊天文本费用独立记录。

真实适配不等于所有模型组合均已完成付费验证。支持范围、配置示例与能力限制见 [模型说明](docs/models.md) 和 [联网搜索](docs/web-search.md)。

## API 与 CLI 示例

服务运行后，用仓库示例创建项目：

```bash
curl --fail-with-body -sS http://127.0.0.1:8000/api/projects \
  -H 'Content-Type: application/json' \
  --data-binary @examples/brief.json
```

复制响应中的项目 `id`，在 CLI 中提交剧本任务并查看状态：

```bash
.venv/bin/thinkreel-video submit PROJECT_ID --stage script --key script-v1
.venv/bin/thinkreel-video status PROJECT_ID
```

也可直接使用 `.venv/bin/thinkreel-video create --brief examples/brief.json` 创建项目。业务接口使用 **POST**，请求字段采用 `Title`、`Stage`、`EpisodeNumbers` 等大驼峰；提交任务需 `Idempotency-Key`。

启用 `API_TOKEN` 后，curl 增加 `Authorization: Bearer ...` 请求头，CLI 在子命令前增加 `--token ...`；工作室通过连接设置输入凭证。完整确认、制作、恢复和下载接口见 [API 文档](docs/api.md)。

## 架构与运行边界

```mermaid
flowchart TD
    UI["React 工作室 / CLI"] --> API["FastAPI · API / SSE"]
    API --> AG["DeepAgents · LangChain / LangGraph"]
    API --> SVC["制作 Service · 单 Worker"]
    AG --> SVC
    SVC --> P["文本 / 图片 / 视频 / 语音供应商"]
    SVC --> FF["FFmpeg"]
    SVC --> DB["项目、任务、费用与媒体清单"]
    AG --> MEM["会话、记忆与图检查点"]
    DB --> LOCAL["SQLite + 本地媒体（默认）"]
    DB --> CLOUD["MySQL/RDS + OpenSearch + 对象存储（可选）"]
```

当前面向**单实例、单 Uvicorn Worker** 的制作工作室，不是多租户托管平台。默认数据目录是 `data/`，云端部署也须备份数据库、正文、图检查点、工作区与媒体。恢复机制减少重复提交，但无法保证供应商在所有网络故障下绝对只计费一次。

更细的职责、调用链与云存储约束见 [架构说明](docs/architecture.md) 和 [存储说明](docs/storage.md)。

## 文档

以下链接均指向中文说明，相关技术文档也使用中文阅读路径。英文版本可通过顶部语言入口切换。

| 文档 | 内容 |
| --- | --- |
| [语言设置](docs/i18n.md) / [演示说明](docs/demo/README.md) | 界面与创作语言、字幕设置、示例与演示复现 |
| [安装与部署](docs/deployment.md) | 环境、Docker、wheel、启动与恢复 |
| [模型配置](docs/models.md) | 模型目录、规格、报价与语音方案 |
| [制作 API](docs/api.md) | 项目、确认、任务、恢复、媒体和 SSE |
| [制作架构](docs/architecture.md) | Agent、Service、Worker 与制作链路 |
| [创作质量](docs/creative-quality.md) / [交付质量](docs/quality-delivery.md) | 审稿、修订、技术检查与修复 |
| [存储](docs/storage.md) / [数据库字段](docs/database-fields.md) | 本地与云端持久化、备份边界 |
| [脚本](scripts/README.md) / [依赖](docs/dependencies.md) | 开发入口与版本管理 |
| [贡献指南](CONTRIBUTING.md) | 开发检查、贡献许可与 CLA |
| [许可说明](docs/licensing.md) | AGPL、商业授权与第三方边界 |
| [作者声明与侵权线索](docs/ip-protection.md) | SPDX 文件声明、交付追溯与技术检测边界 |
| [作者](AUTHORS.md) | 项目作者署名、联系方式与第三方作者说明 |

## 学习与交流

**拒绝空谈，做有深度的技术分享。**

如果你正在学习 AI Agent、设计 LLM 应用架构，或希望把想法做成能运行的项目，欢迎关注微信公众号「ThinkReel」，加入知识星球，一起讨论原理、架构取舍与实战中的具体问题。

| 微信公众号 · ThinkReel | 知识星球 · AI短剧实验室 |
| :---: | :---: |
| <a href="docs/assets/wechat-official-account.jpg"><img src="docs/assets/wechat-official-account.jpg" alt="微信公众号 ThinkReel 关注二维码" width="200" /></a> | <a href="docs/assets/knowledge-planet-invitation.png"><img src="docs/assets/knowledge-planet-qr.png" alt="知识星球 AI短剧实验室加入二维码" width="200" /></a> |
| 微信扫码关注，阅读 AI Agent 技术分享与实战文章 | 微信扫码加入，领取相关教程并参与问答交流 |

**微信公众号「ThinkReel」：专注 AI Agent 技术分享。** 深度解析 LLM 应用架构，分享 Agent 开发方法与实战经验。围绕上下文与记忆、工具调用、工作流编排、评估与可靠性等工程问题，结合具体项目讲清原理、设计取舍、实现路径和踩坑经验。内容定期更新，重视代码与实际效果，帮助你从理解技术走向动手实践。

**知识星球：带着问题学习，在交流中推进项目。** 加入「AI短剧实验室」可领取相关教程，围绕教程实践、Agent 开发和 AI 视频制作提出问题；星主会解答并参与交流。欢迎带上你的使用场景、尝试过程和遇到的具体问题，一起讨论实现方案与架构取舍，也欢迎分享自己的实践经验。

**加入知识星球「AI短剧实验室」，可领取《短视频 Agent 实战：从一句创意到完整成片》完整教程资料。** 包含课程概要与目录、12 章带 ThinkReel 水印的独立 PDF，以及配套代码实验与记录模板。课程从剧本、角色、分镜与多模态制作，延伸到 Agent 工具开发、任务恢复和工作室交付。

下方为当前教材的概要与完整课程目录，点击图片可查看清晰原图；扫码加入入口见上方知识星球二维码。

| 课程概要 | 十二章课程目录 |
| :---: | :---: |
| <a href="docs/assets/course-overview.png"><img src="docs/assets/course-overview.png" alt="ThinkReel 短视频 Agent 实战教程概要：学习目标、适合人群与实践路径" width="360" /></a> | <a href="docs/assets/course-contents.png"><img src="docs/assets/course-contents.png" alt="ThinkReel 短视频 Agent 实战教程十二章完整目录、交付物与篇幅" width="360" /></a> |

商业授权、项目合作与其他商业化需求，也欢迎在知识星球中与星主沟通。

项目缺陷与功能建议欢迎提交 [GitHub Issue](https://github.com/ThinkReel/thinkreel/issues)，代码与文档改进欢迎提交 PR。

## 开源与商业授权

自有代码公开版本按 **AGPL-3.0-only** 提供。你可以学习、修改、商业使用和收费分发；分发受覆盖的作品须履行对应源码及同许可义务，运行修改版网络服务须按第 13 条向交互用户提供对应源码获取机会。

需要闭源集成或不履行适用 AGPL 义务的部署、分发方案，可在[知识星球「AI短剧实验室」](#学习与交流)中与星主沟通，或通过 [GitHub Issue](https://github.com/ThinkReel/thinkreel/issues) 联系维护者商议独立商业授权，具体范围以有效订单为准。项目合作与其他商业化需求也可通过上述渠道交流。普通生成视频不自动继承代码许可证，仍须遵守模型、素材和第三方内容的权利要求。

AGPL 允许商业使用、合法 fork 与转售；它保护源码开放义务，**不全面禁止竞争或转售**。已合规授予的公开许可不能被之后的商业条款追溯撤销。项目名称和标识不因代码许可自动授予商标权。

完整条款见 [LICENSE](LICENSE)、[独立商业 EULA](LICENSE.commercial.md)、[第三方声明](THIRD_PARTY_NOTICES.md) 和 [许可说明](docs/licensing.md)。欢迎通过 Issue 和 PR 参与；代码与文档贡献合并前需明确接受 CLA，条款解读见 [CLA 中文说明](CLA.zh.md)，贡献者保留版权。
