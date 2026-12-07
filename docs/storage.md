# 存储配置与数据组织

存储实现统一位于 `app/storage/`：`Database` 提供 SQL 查询与事务，
`Migrator` 管理数据库迁移，`Repository` 组合实体读写与正文存储。
`app/config/storage_config.py` 中的 `StorageConfig` 校验连接、缓存、媒体和检查点设置；
YAML 中继续使用 `persistence` 配置键，它是配置分组，不是另一套代码目录。

`CONFIG` 指向 `config/studio.yaml`，统一管理模型、连接和媒体。本版本采用新的 SQL **1.0.0 基线**，
支持 SQLite 与 **MySQL 8.0.16+**，不转换旧数据。初始化仅校验当前模型定义的表，
其他表保留且不参与校验；旧数据不会自动进入新表。
迁移历史或当前表的字段/索引不匹配时仍会报错，不会删除原数据。
ThinkReel 的业务表和迁移历史表统一使用 `thinkreel_` 前缀；OpenSearch 默认前缀为
`thinkreel`，对象存储默认前缀为 `thinkreel/media`。改名前的数据库不自动改表或重签校验和，
请为 ThinkReel 配置新的空库或 `DATA_DIR`；原媒体对象与 Docker 卷也不会自动搬迁。
SQLite/RDS 二选一、SQL 中各类 JSON 的用途、OpenSearch 候选检索与原件恢复链，
见 [存储组织关系与检索流程](storage-architecture.md)；SQL 字段注释与分组见 [SQL 目录说明](../sql/README.md)。

## 配置分组与启用条件

| 区段 | 内容 | 启用条件 |
| --- | --- | --- |
| `config_store` | 模型目录来源与文档 ID | 默认 yaml，可改 database |
| `models` / `default_models` | 各模型的 API 地址、密钥变量名、模型标识、能力、价格及默认选择 | 按账号可用模型与报价调整 |
| `persistence.metadata` | sqlite / rds | 决定全部业务 SQL 真源 |
| `persistence.content` | sqlite / opensearch | 云端必须 opensearch，作为正文存储并生成检索投影 |
| `persistence.cache` / `redis` | 可选 Redis 适配及连接 | 当前实体读取直接查 SQL，不依赖缓存 |
| `persistence.rds` | MySQL 连接池、超时、账号变量 | metadata=rds 或数据库模型目录 |
| `persistence.opensearch` | 地址、认证变量、索引前缀 | content=opensearch |
| `persistence.inline_content_bytes` | 本地 JSON UTF-8 正文分流阈值 | 默认 262144 字节，云端不内联正文 |
| `persistence.checkpoint_path` | LangGraph SQLite | 默认 DATA_DIR/checkpoints.sqlite3 |
| `persistence.media_path` | 持久媒体目录 | 默认 DATA_DIR/media |
| `persistence.media` | local / oss / cos / tos | provider 非 local 时填写云连接 |

本地默认 `metadata: sqlite / content: sqlite / media.provider: local`，只依赖 SQLite/本地文件。
云端 `metadata: rds` 必须同时配置 `content: opensearch` 和 `media.provider: oss/cos/tos`，
缺少任一配置会被拒绝。Redis 为可选缓存。修改配置后重启。
图检查点仍为 SQLite，当前应用支持一个 Worker 进程；SQL 租约保护数据库任务领取。

```yaml
persistence:
  metadata: rds
  content: opensearch
  cache: local
  inline_content_bytes: 262144
  rds:
    driver: "${RDS_DRIVER:-mysql+pymysql}"
    host: "${RDS_HOST}"
    port: "${RDS_PORT:-3306}"
    username: "${RDS_USERNAME}"
    password_env: RDS_PASSWORD
    database: "${RDS_DATABASE}"
    charset: utf8mb4
    pool_size: 20
    connect_timeout: 30
    create_schema: false
  opensearch:
    host: "${OPENSEARCH_HOST}"
    port: "${OPENSEARCH_PORT:-9200}"
    scheme: "${OPENSEARCH_SCHEME:-https}"
    username: "${OPENSEARCH_USER}"
    password_env: OPENSEARCH_PASSWORD
    index_prefix: thinkreel
  media_path: /your/persistent/thinkreel/media
  media:
    provider: tos
    bucket: your-thinkreel-bucket
    endpoint: https://tos-cn-beijing.volces.com
    region: cn-beijing
    access_key_env: OBJECT_ACCESS_KEY
    secret_key_env: OBJECT_SECRET_KEY
```

`.env` 填写 RDS_HOST、RDS_PORT、RDS_USERNAME、RDS_PASSWORD、RDS_DATABASE；
云端填写 OPENSEARCH_HOST、OPENSEARCH_PORT、OPENSEARCH_USER、OPENSEARCH_PASSWORD，
以及 OBJECT_ACCESS_KEY、OBJECT_SECRET_KEY；安装 `object-storage` 扩展。
host 不包含协议与端口。普通 MySQL 使用 `mysql+pymysql`；内部 PSM 需要相应内部驱动。
密码字段只保存环境变量名，拆分连接无需手工 URL 编码。

`${NAME}` 未设置或为空时解析为空字符串；`${NAME:-默认值}` 使用默认值。
占位符占据完整 YAML 字段，建议加引号；值不重新解析为 YAML。
模型 base_url/key_env/model、连接与日志路径均支持占位符；key_env 解析后保存密钥变量名。
`DATABASE_URL`、`REDIS_URL`、`CONFIG_DATABASE_URL`、完整 `OPENSEARCH_URL` 的已有配置入口仍可用；
非空 URL 优先。配置语法兼容与旧数据库转换是不同事项。

Redis ACL 用户、端口、db、TLS 均按实例填写，默认 db=0；只需密码时 username 留空。
启用 `cache: redis` 会创建适配器，实体读取目前仍直接查 SQL，避免旧版逐条校验缓存造成额外往返。

## 实体、正文与事务

SQLite 与 MySQL 使用同一字段模型 `app/storage/database/schema.py`：

所有业务表使用两类标识：数据库 `id` 为自增主键（MySQL `BIGINT AUTO_INCREMENT`，
SQLite `INTEGER PRIMARY KEY AUTOINCREMENT`）；业务标识为非空字符串并建立唯一约束。
会话、消息、记忆分别使用 `session_id`、`message_id`、`memory_id`，
消息的 `session_id` 外键引用会话的业务标识，正文 `blob_id` 外键引用原件的业务标识。
API/领域对象中的 `id` 仍表示业务标识，由 Database 映射；CAS、分页游标和搜索投影
均使用稳定业务标识，自增主键由数据库分配，更新时不写入。
聊天回合、事件、用量和模型配置各自使用独立业务标识，不再使用通用文档表。
迁移历史表继续使用 `(app_name, profile, version)` 联合主键。

| SQL 表 | 契约与主要索引 |
| --- | --- |
| `thinkreel_sessions` | user_id、更新时间与 ID 排序；next_message_index 原子计数 |
| `thinkreel_messages` | session_id 外键；(session_id,message_index) 唯一；云端 content_id/index，本地 inline/blob_id |
| `thinkreel_memories` | user_id、created_at、memory_id 分页；类型/重要度与正文；来源会话可空 |
| `thinkreel_projects` | 设定、预算、预留额与修订；云端原文引用，本地 source/source_blob_id |
| `thinkreel_project_components` | 按项目独立存候选、素材、集、镜头；仅改动组件写入 |
| `thinkreel_generation_operations` | 每次尝试的状态、模型、provider task ID、active 标记与恢复 JSON |
| `thinkreel_project_ledger` | 追加账本；金额使用整数 micro-CNY，1 元=1000000 |
| `thinkreel_jobs` | 请求唯一键；状态/next_attempt_at、lease_until 领取索引 |
| `thinkreel_media_files` | 文件清单、原 bucket/region、SHA256、大小、归档租约与退避 |
| `thinkreel_artifacts` / `thinkreel_production_notes` | 项目修订历史增量/笔记；大正文引用 |
| `thinkreel_blobs` | 不可变原件位置、对象键、SHA256、字节数、MIME、schema_version |
| `thinkreel_index_outbox` | 每个实体修订的不可变搜索任务、租约、尝试、错误与完成时间 |
| `thinkreel_chat_turns` | 回合请求/状态；message_id 唯一映射回答流；session_id 外键 |
| `thinkreel_chat_events` | turn_id 外键；(turn_id,event_index) 唯一；类型普通列，事件 JSON |
| `thinkreel_chat_usage` | session_id 外键及索引；模型、预留金额、状态及 token 用量 |
| `thinkreel_model_configs` | models/default_models/persistence 分区配置；旧 endpoints 列保留但不再读取 |
| `thinkreel_schema_migrations` | app/profile/version/checksum 执行记录 |

所有实体已移除通用 JSON `extra`，未知集合/字段拒绝读写。固定字段使用普通列，
文本使用 TEXT；可变请求、事件、附件、模型映射和结构化正文保留 JSON。
完整字段、类型、可空性、默认值和约束见 [SQL 实际字段字典](database-fields.md)。
笔记使用 TEXT；云端正文列为空，保存 OpenSearch ID/索引名，本地超过60 KiB规范 JSON 后外置。
时间统一为带微秒的 UTC ISO-8601 字符串，排序和游标在两个后端一致。

主要字段的类型选择如下；具体长度、精度及约束以字段字典为准：

| 字段类别 | 类型与用途 |
| --- | --- |
| 数据库主键 | MySQL BIGINT / SQLite INTEGER，自增；对外仍使用字符串业务标识 |
| 业务标识、目录与对象位置 | 有界 VARCHAR；关联字段与目标标识保持一致，供应商任务编号不假定为 UUID |
| SHA256 | VARCHAR(64)，完整保存十六进制摘要 |
| 项目原文、制作要求、本地笔记与错误 | TEXT；大正文按既定阈值外置，云端保存正文引用 |
| 项目账本金额 | BIGINT micro-CNY；1 元为 1000000，避免浮点金额误差 |
| 聊天预留、计费数量与记忆重要度 | 分别使用 DECIMAL(20,10)、DECIMAL(20,6)、DECIMAL(8,6) |
| 消息序号、修订号与文件大小 | BIGINT，支持长期累计 |
| 创建、重试与租约时间 | VARCHAR(40)，固定微秒精度的 UTC ISO-8601，用于跨后端一致排序 |
| 可变请求、事件、模型映射与恢复状态 | JSON；关系、过滤与金额仍使用普通列 |

历史预算字段只用于兼容，制作费用不是金额上限。
`VARCHAR(n)` 的长度按字符计，MySQL TEXT 容量按字节计；SQLite 不强制声明的 VARCHAR 长度，
因此 SQLite 验证不能替代 MySQL 容量与实际部署联调。

```mermaid
flowchart TD
    API[API / ChatRuntime / ProductionService] --> UseCases[SessionManager / MemoryManager / ProjectStorageService]
    UseCases --> Content[ContentService / BlobService]
    Content --> Bodies[云端：OpenSearch 不可变正文]
    Content --> Originals[本地：磁盘不可变正文]
    UseCases --> Repos[Repository / ProductionStore]
    Repos --> SQL[同一 SQL 事务：实体 / 修订 / 账本 / outbox]
    SQL --> IndexWorker[独立后台索引调度]
    IndexWorker --> Search[OpenSearch 可重建检索投影]
    SQL --> MediaWorker[独立媒体归档调度]
    MediaWorker --> Objects[OSS COS TOS 媒体文件]
```

普通消息读取由一次会话校验和一次消息页查询完成；记忆页直接按用户过滤、LIMIT/游标查询。
`get_many` 每批最多 200 个 ID。搜索只返回候选 ID，再批量从 SQL 校验租户并加载正文；
检索投影不可用时按该用户最近记录评分；云端恢复正文仍需 OpenSearch。
搜索投影可能延迟，写入后立即读取走 SQL 元数据和正文实时 mget。

追加消息先准备正文，在 SQL 事务内锁定会话、校验消息 ID、分配序号、更新计数、写正文引用和 outbox。
同 ID 同内容重试幂等，不同内容报 Conflict；不扫描历史求最大序号。
SQLite 写事务使用 BEGIN IMMEDIATE，复合读取使用显式快照；MySQL 使用事务与行锁。

项目写入先准备正文，再以项目 revision CAS 同步保存预算、组件引用、恢复状态、账本与产物引用。
预留金额必须等于账本合计。`submitting` 与供应商 task ID 在付费调用边界同步落 SQL，
预算和付费恢复状态仍由 SQL 管理；云端包含正文的项目保存需要 OpenSearch 可用。
显式重试归档旧 attempt；不确定提交不能静默清空后重新付费。

## 正文分流与可靠原件

云端消息、记忆、项目原文、组件、文本结果、产物、笔记全部保存 OpenSearch；
SQL 保存 `content_id/content_index`，组件/产物/result_payload 使用相同引用 envelope。
每次写入创建独立正文 ID，保存规范 JSON 和 SHA256；读取按原索引名每批最多200条 mget，
校验完整性，缺失或损坏直接报错。修改默认 index_prefix 不改变既有引用。

本地短正文直接 inline，超出阈值存储 `blob_id`。项目原文超过16 KiB、笔记超过60 KiB强制外置。
正文分流在 ContentService/ProjectStorageService，通用 SQL 层不处理正文或业务校验。

```mermaid
sequenceDiagram
    participant App as Repository / Service
    participant Blob as OpenSearch正文 / 本地原件
    participant SQL as SQL元数据
    participant Search as 后台检索
    App->>Blob: 云端创建独立正文；本地超限写原件
    Blob->>Blob: 规范JSON / SHA256；本地fsync和原子发布
    Blob-->>App: 稳定引用和登记记录
    App->>SQL: 正文引用 + 元数据 + revision + outbox 同事务
    SQL-->>App: 提交成功，交互返回
    Search->>SQL: 有界领取不可变任务
    Search->>Blob: 云端mget；本地最多4路读取并校验
    Search->>Search: OpenSearch bulk / external_gte
    Search->>SQL: 完成或退避；业务 revision 不变
```

正文必须先可靠写入，再提交引用；远程写入在 SQL 写锁外执行。
OpenSearch 写失败时不提交元数据；SQL 失败或 CAS 冲突只留下孤立正文，旧引用仍有效。
正文及旧版本不会自动回收，SQL 是业务可见性的依据；搜索结果必须回 SQL 校验存在性和租户。
本地原件在 `media_path/blobs/<sha前两位>/<sha>`，云对象键保存在登记表。
SQL 失败可留下未登记原件；系统不会自动删除。读取缺失云副本时按登记的原配置恢复，
核对 SHA256/大小后原子发布，更改默认 bucket 不改变既有引用。

原件盘点为显式只读操作，包括项目、恢复状态、产物历史、失败 outbox 中的引用：

```bash
PYTHONPATH=. .venv/bin/python scripts/audit_blobs.py --data-dir /your/persistent/thinkreel
```

输出未登记文件、未引用登记、缺失登记/本地副本及容量；缺失云工作副本不等于原件丢失。
该命令全量扫描，适合维护时使用，不在请求路径运行。未引用登记仅为回收候选，
还必须考虑并发写入、备份和保留窗口；云端孤立对象需要另做桶清单对账。
该盘点只覆盖 blobs，不包含 OpenSearch 孤立正文；云端正文需单独进行引用对账。

内部删除入口为 `await repository.delete("memories", id, expected_revision)`、
`store.delete("production_notes", id, expected_revision)`，以及项目/产物删除。
先在 SQL 同事务删除元数据并登记 delete outbox，然后清理 OpenSearch 正文和版本投影。
失败保留退避任务，业务立即不可见；项目删除会移除其组件、操作、账本、任务、产物和笔记元数据。
当前未新增 HTTP 删除路由。离线验证可直接运行：

```bash
PYTHONPATH=. .venv/bin/python scripts/verify_cloud_content.py
```

## 后台任务与索引

生成任务使用 SQL token/60 秒租约，每 10 秒续租。领取失败可重试；
领取已提交但回包丢失时等待租约过期，依靠恢复状态防止再次付费。
最终状态保存失败只重试保存，不重新执行业务。失去租约会取消新业务操作。
停机等待已有 I/O 完成后释放进程锁。

索引每批最多领取 100 条、每次网络分组 20 条、轮次预算 5 秒；
预算限制后续发送，不能打断已发出的网络调用。未发送任务释放租约，不消耗失败次数。
租约 60 秒；指数退避上限 300 秒，12 次失败进入 failed。
bulk 使用 `external_gte`、实体 revision+1，refresh=false；旧版本覆盖冲突视为已被更新替代。
完成后清空 payload，保留诊断记录。
每个网络分组在同一 SQL 事务批量确认成功/失败，未发送任务也批量释放租约。

`IndexOutbox.stats()` 返回数量与最老时间；`replay_failed()` 显式恢复失败任务；
`prune_completed()` 显式清理默认七天前的完成记录，不自动删除 pending/failed。
索引与媒体后台错误出现在 `/health.background_errors`；
云端启动还检查必需的 OpenSearch 正文服务，正文不可用时无法正常读写。
索引积压没有自动容量硬限制，应监测最老时间、状态数量、SQL/磁盘容量。
删除投影使用版本号；旧 upsert 任务先检查 SQL 存在性。正文删除幂等，失败走同一重试队列。

媒体每轮查询 25 个到期记录，每分钟调度，上传失败按 next_attempt_at 退避；
只重试归档，不重新调用生成模型。归档失败保留磁盘，当前不自动淘汰工作副本。

## SQL 初始化与版本升级

```text
sql/init.json
sql/mysql/create_database.sql   # 手动建库示例，不参与自动清单
sql/mysql/1.0.0.sql
sql/sqlite/1.0.0.sql
examples/sql/session_memory.mysql.sql
examples/sql/session_memory.sqlite.sql
```

`init.json` 是唯一自动执行清单。1.0.0 是完整初始基线，与应用 2.0.0 版本独立。
表和索引由同一 schema 生成，按原件、会话/记忆、制作恢复、任务/媒体、历史/笔记、
检索队列、聊天/配置分组。MySQL 初始索引放在 CREATE TABLE 内，表和字段有原生 COMMENT；
SQLite 独立 CREATE INDEX IF NOT EXISTS，字段说明使用行注释。
`examples/sql` 只供人工查询，不参与启动，没有 `sql/local` 或 `sql/queries`。

```bash
# 新本地目录；status 不创建文件，upgrade 创建基线
bash bin/sql.sh status --data-dir /your/new/thinkreel
bash bin/sql.sh upgrade --data-dir /your/new/thinkreel

# 使用本地 YAML/.env 的 RDS 连接
bash bin/sql.sh status --backend rds
bash bin/sql.sh upgrade --backend rds

# 开发修改 schema 后生成；提交前核对两种方言
PYTHONPATH=. .venv/bin/python scripts/generate_schema.py
PYTHONPATH=. .venv/bin/python scripts/generate_schema.py --check
```

本地 `Storage` 启动自动执行清单。RDS 的 `create_schema: true` 启动时先确保数据库，
再加迁移锁、校验历史和现有结构、执行基线；false 时需先用 CLI 初始化。
普通 MySQL 创建缺失库由 ensure_database 动态生成 CREATE DATABASE 并安全引用配置库名；
`sql/mysql/create_database.sql` 提供同等手动示例，不在清单中，不由启动执行。
两者需要建库权限；受管/PSM 环境先由平台创建目标库。status 为只读，不代替建库或升级。

SQLite DDL 和历史记录同事务，失败回滚。MySQL DDL 隐式提交；
迁移使用 GET_LOCK 串行化，半完成重试只接受结构相符的已有表/索引，并补齐缺失索引。
已记录文件校验和变化、历史断层、未知版本均拒绝执行。后续结构调整新增版本，
不要修改已经在实际数据库执行的 1.0.0 文件。

会话/消息/记忆初始化全部在该基线。人工示例需替换 local/SESSION_ID，
云端正文只能看到 content_id/content_index，本地外置正文只能看到 blob_id，需通过应用正文服务读取。

## 数据库模型目录

默认复用业务 RDS，配置连接引导仍在 YAML/.env，避免加载自身形成循环依赖。

```bash
PYTHONPATH=. .venv/bin/python scripts/import_studio_config.py --config config/studio.yaml --create-schema
```

默认写 models/default_models，每个模型内含 base_url/key_env；旧 endpoints 列写空对象，
可加 `--include-persistence`。命令用 revision CAS 更新
`thinkreel_model_configs/config_id=active`；已有表可省略 --create-schema。改 `config_store.source: database` 后重启。
连接失败明确报错，SQL status/upgrade 只读本地引导配置。
保存的是占位符和密钥变量名，不是解析后的密码。
旧目录需先将端点配置内联到每个模型、删除 endpoint_id/endpoint_id_env，再重新导入；
详见 [模型配置迁移](models.md)，无需修改 SQL 基线或已有表结构。

GLM `image_size` 为显式固定尺寸，优先于 `sizes_by_ratio`；默认映射为
9:16→960x1728、16:9→1728x960、1:1→1280x1280，缺少画幅在付费请求前拒绝。
Seedream 的 size_profiles、参考图限制和请求 ImageSize 见 [模型配置](models.md)。

## 云存储配置与历史媒体访问

安装 `bash bin/install.sh --extra object-storage`，设置 OBJECT_ACCESS_KEY、
OBJECT_SECRET_KEY，临时凭证可加 OBJECT_SESSION_TOKEN。非 local 配置需要 bucket：

| provider | endpoint | region |
| --- | --- | --- |
| oss | https://oss-cn-hangzhou.aliyuncs.com | 可空 |
| cos | 通常留空由 SDK 解析 | 如 ap-shanghai |
| tos | https://tos-cn-beijing.volces.com | cn-beijing |

更换媒体配置后，原记录继续用原 provider/bucket/endpoint/region 等位置列恢复，相关凭证变量需可用。
原件服务的云写入有下载校验；媒体归档采用已有 SDK 上传确认，恢复时校验 SHA256/大小。
这两条路径不应混淆。真实桶/凭证仍需部署环境联调。

```mermaid
sequenceDiagram
    participant UI as React
    participant API as POST files/filename/resolve
    participant SQL as media_files
    participant Cloud as OSS / COS / TOS
    UI->>API: Bearer Token + 持久 filename
    API->>SQL: 原位置列 / SHA256 / bytes
    opt 缺失工作副本且已归档
        API->>Cloud: 下载原对象键
        API->>API: 校验并原子恢复
    end
    API-->>UI: 一小时签名 URL / MIME / expires_at
    UI->>API: GET/HEAD /media，支持 Range
```

下载为 POST；播放签名只授权指定文件。服务重启/签名过期后重新解析。
异步剪辑和文本附件通过 path_async 在线程恢复，字幕归档也在线程执行。
创建新文件只分配校验过的路径。临时供应商 URL、签名 URL、浏览器 Blob URL 不作为原件身份。
上传只登记 media_files，没有项目修订，不写项目 artifacts。

## 聊天事件与备份

chat_events 使用 `turn_id:000000000000` 业务键，追加事件与 chat_turns.event_count 同事务；
分页按 turn_id/event_index 查询。回答 MessageId 在注册时写入 chat_turns 的唯一 message_id 列，
不再单独保存 chat_message_streams。不转换旧 events 数组。
启动只查 running 回合，保留部分事件并标记 interrupted，不静默重放不确定工具副作用。

备份应停止服务，同时覆盖 SQL、检查点、媒体/原件、会话工作区；云端还必须备份 OpenSearch 正文索引，
RDS 无法重建丢失正文。SQLite 不能只复制一个正在写的主文件。
本地原件登记包含绝对位置，恢复到新挂载点须保证原路径可用或受控更新位置映射，
不能只改默认 media_path。云归档不是 SQL/检查点备份，删除原件前必须包含备份保留期。
本版本不提供旧库反向转换；旧环境回退应使用原代码与原备份。
