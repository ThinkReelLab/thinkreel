# 脚本用途与维护

公开 README 的离线示例工作室可运行 `.venv/bin/python -m scripts.readme_demo`，
打开 <http://127.0.0.1:18099>。使用临时本地数据和 `MODE=mock`，不调用付费模型；
退出后清理临时项目。此工具只用于演示，不是部署入口。

此目录包含开发验证、维护工具和离线预览，不是应用运行时模块。应用代码不导入
`scripts`，安装包也只收录 `app`。脚本多，主要因为各次功能开发和故障修复的
集成回归检查都保存在这里；不能仅凭名称相近或没有被其他模块导入就删除。

## 分类

Git 提交范围：测试文件、`verify*` 验证脚本及其辅助模块、`bin/verify.sh`、
离线预览和临时产物按 `.gitignore` 规则只保留在本地。下文的回归命令需要本地
验证文件；新克隆的仓库如需执行这些检查，须另行提供验证文件。数据库迁移、
配置导入、依赖维护和源码交付工具仍纳入 Git，供安装与维护使用。

| 分类 | 文件 | 用途 |
| --- | --- | --- |
| 集成与协议验证 | `verify.py`、`verify_*.py`（下述编排入口除外）、`verify_*.mjs` | 覆盖聊天、制作、恢复、SQL、存储、供应商协议和前端状态；不少检查使用真实 SQL、Worker 或 FFmpeg |
| 制作回归编排 | `verify_speech_plan_regression.py` | 运行已登记的制作检查、lint 和前端检查，支持 `--only`、`--start-from`，保留完整日志 |
| 数据库与配置维护 | `generate_schema.py`、`migrate_database.py`、`import_studio_config.py` | 生成及核对 SQL/字段字典、迁移数据库、导入模型目录；`migrate_database.py` 仍被 `bin/sql.sh` 调用 |
| 依赖维护 | `check_dependencies.py`、`audit_dependencies.py` | 前者检查已安装扩展和接口，后者盘点直接依赖并可查询 PyPI 发布版本 |
| 商业源码交付 | `source_delivery.py` | 为买家生成带标识的源码副本和私有台账，或离线比对疑似源码；入口 `bin/deliver_source.sh` |
| 源码声明 | `source_notices.py` | 检查或补齐文件级作者与 SPDX 声明；入口 `bin/source_notices.sh`，上游和 SQL 基线等使用旁置文件 |
| 只读诊断 | `audit_blobs.py`、`inspect_audio_models.py`、`inspect_video_failure.py` | 原件盘点、配音配置诊断、查询已有视频任务；视频任务查询会访问供应商 |
| 成片修复 | `repair_subtitle_export.py` | 复用已有素材重新导出字幕成片，备份项目并保留旧成片 |
| 离线预览 | `preview_genre_prompt.py`、`preview_shot_progress.py` | 查看类型提示词或启动镜头进度预演 |
| 验证辅助模块 | `cloud_fakes.py`、`verification_logs.py` | 多个检查共用的云协议替身和日志目录工具，不是独立命令 |

`verify_optional_sdks.py` 检查已安装 Daytona、E2B、火山沙箱 SDK 的文件上传、
下载、执行结果截断及资源释放协议，使用替身，不创建云资源。它与
`check_dependencies.py` 的依赖安装检查覆盖不同内容。

## 常用入口

从项目根目录运行：

```bash
# 基础集成与前端回归；依赖安装要求见主 README
bash bin/verify.sh

# 单项离线回归
.venv/bin/python -m scripts.verify_script_revision_recovery

# 选择已登记的制作回归，完整日志写入 data/logs/verification
.venv/bin/python -m scripts.verify_speech_plan_regression \
  --only verify_speech_plan --only verify_production_preflight

# 核对数据库基线、中英文字段字典及英文 SQL 注释说明
.venv/bin/python -m scripts.generate_schema --check
```

`bin/verify.sh` 和制作回归编排都只运行各自登记的检查，并未覆盖目录内全部脚本。
以下检查目前没有接入这两个入口，仍可单独运行：

| 脚本 | 独立覆盖内容 |
| --- | --- |
| `verify_chat_cost_policy.py` | 历史累计文本费用不阻断聊天、使用量保留及旧错误展示兼容 |
| `verify_chat_steps.py` | DeepAgents 回合步数限制、循环工具退出、流与历史一致性 |
| `verify_creation_progress.py` | 非整除时长对齐、重复创建保护、错误事件与下一回合恢复 |
| `verify_ideation.py` | 无项目选题、并行笔记与记忆读取、会话隔离 |
| `verify_storyboard_speech_repair.py` | 分镜声音自动修复与确认、幂等及失败保留 |
| `verify_script_closure.py` | 审稿同源去重、当前引用、补证范围、销项冲突、历史版本循环与退步恢复；可在数据库副本回放雪景任务已付费响应，不调用模型 |
| `verify_script_current_evidence.py` | 当前稿引文、待复核意见隔离、候选修订范围及回滚后真实问题保留 |
| `verify_script_selection_flow.py` | 三稿选一、验收前门禁、换稿后续修、已收响应复用及会话接口到后台任务 |
| `verify_wan_video.py` | 万相请求参数、价格、任务状态和未知提交/下载恢复 |
| `verify_frame_contract.py` | 跨题材画面锚点、单帧契约、有界修订、变体复用、批次恢复、未知请求与单素材重置授权、图片请求一致性及模型字符限制 |

执行前查看文件顶部说明与参数。容器验证会重启指定容器，MySQL 验证需要显式
提供测试实例，SDK 检查需要对应可选依赖，浏览器检查需要 Playwright 和 Chrome。

`verify_project_switch.py` 已接入 `bin/verify.sh`，覆盖同会话换题材、单槽位旧任务
中断与新任务启动、结果与费用保留、重复创建和停止范围。

## 清理原则

验证产物统一放在 `data/`，不在项目根目录创建随机目录或日志：

| 目录 | 内容 | 清理方式 |
| --- | --- | --- |
| `data/tmp/verification/` | 隔离验证数据库、媒体和预演数据 | 脚本正常退出自动删除；中断残留需在预演停止后删除 |
| `data/tmp/ruff/` | Ruff 缓存 | 可以删除，后续检查自动重建 |
| `data/logs/verification/` | 完整验证日志、截图；旧根目录产物归档在 `legacy-root/` | 排查结束后可按运行目录删除 |
| `data/debug/` | 本地调试输入、缓存模型响应和历史证据 | 部分回归会读取这些材料，删除前检查引用 |

新脚本使用 `scripts.verification_logs.temporary_directory()`，保留
`TemporaryDirectory` 上下文自动清理行为。`VERIFY_TMP_DIR` 可覆盖临时目录，
`VERIFY_LOG_DIR` 可覆盖日志目录；相对路径均基于项目根目录解析，无需修改 `.env`。

```python
from scripts.verification_logs import temporary_directory

with temporary_directory(prefix="preview-") as data:
    # 将隔离数据库和验证媒体写入 data。
    print(data)
```

- `__pycache__/` 和 `*.pyc` 是可再生缓存，可以删除；运行 Python 后可能再次生成。
- 删除源脚本前，需要确认检查已由其他用例覆盖，或对应功能已经移除，并同步更新
  `bin` 入口、脚本间导入和文档命令。
- 新增回归应复用已有辅助模块；只有前置环境、执行成本和检查范围相近时才合并。
  不把需要云实例、浏览器或额外 SDK 的检查无条件加入基础回归。

本次盘点没有确认可删除的源脚本；未接入编排的检查也仍覆盖当前功能。
