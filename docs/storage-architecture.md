# SQLite、RDS、OpenSearch 与对象存储的组织关系

云端必须同时使用 **RDS、OpenSearch、对象存储**：RDS 管理元数据、关联、状态与账本，
OpenSearch 保存文本和结构化正文，对象存储保存图片、视频、音频等文件。
本地只需要 SQLite 和本地文件，无需任何外部服务。
连接配置、初始化命令与备份操作见 [存储配置说明](storage.md)，SQL 分组见 [SQL 目录说明](../sql/README.md)。

## 四类存储如何配合

| 存储 | 保存什么 | 负责什么 | 当前启用方式 |
| --- | --- | --- | --- |
| SQLite | 本地元数据、短正文、原件引用、付费状态、账本、队列 | 本地事务与恢复 | `metadata: sqlite` |
| RDS / MySQL 8.0 | 云端元数据、正文 ID/索引名、状态、账本、队列 | 云数据库事务、分页、并发锁与可见性 | `metadata: rds` |
| OpenSearch | 不可变正文，以及消息、记忆、项目摘要等检索投影 | 云端正文按 ID 批读；全文检索候选 | 云端必须 `content: opensearch` |
| 磁盘 / OSS、COS、TOS | 本地超限 JSON 原件；媒体、字幕、附件与工作副本 | 文件保存与校验恢复 | 云端必须 `media.provider: oss/cos/tos` |

SQLite 和 RDS 是两个业务 SQL 后端选项，应用不会同时双写两份业务库。
选择 RDS 后，LangGraph 检查点仍使用配置的 SQLite 文件；它与业务库不是同一职责。
Redis 适配保留，但当前业务实体直接查 SQL，不在这条存储/检索链中承担真源角色。

```mermaid
flowchart TD
    App[会话 / 记忆 / 制作服务] --> SQL[业务SQL：SQLite 或 RDS]
    App --> Content[ContentService / BlobService]
    Content --> Bodies[云端：OpenSearch 不可变正文]
    Content --> Originals[本地：磁盘不可变正文]
    App --> Media[媒体清单与云归档]
    Media --> Objects[云端：OSS / COS / TOS 文件]
    SQL --> References[blobs原件登记 / media_files媒体清单]
    References --> Originals
    SQL --> Outbox[index_outbox：投影或删除清理任务]
    Outbox --> Worker[后台有界领取 / bulk / 重试]
    Worker --> Search[OpenSearch检索投影]
    Query[记忆检索请求] --> Search
    Search --> IDs[候选记忆ID]
    IDs --> SQL
    SQL --> Content
    Content --> Results[经租户校验的最新正文]
```

`metadata: rds` 配合 `content: sqlite` 或本地媒体 provider 会被配置校验拒绝。
本地 `metadata: sqlite` 可以额外启用 OpenSearch 检索投影；正文仍由本地 SQLite/文件保存。

## 为什么 SQL 还保留 JSON

关系、过滤、排序、唯一性和金额放普通列；JSON 保留结构多变且通常不参与索引查询的部分。
把这些字段拆成大量列或迁入 OpenSearch，并不会自动改善事务或恢复性能。

| JSON 字段 | 实际内容 | 大正文如何处理 |
| --- | --- | --- |
| messages/memories.`content_inline` | 本地短字符串或结构化正文；云端为空 | 本地超限改为 `blob_id`；云端保存 `content_id/content_index` |
| sessions/projects.`model_overrides` | 按生成类别映射模型代码 | 小型模型映射留 SQL |
| components/artifacts.`payload` | 正文 envelope | 本地 `inline/blob_id`；云端 `content_id/content_index` |
| generation_operations.`state` | 请求、submitting 状态、任务信息；文本结果为 result_payload envelope | 云端文本结果保存 OpenSearch；本地按阈值分流；其余状态超限拒绝 |
| index_outbox.`payload` | 每个修订的不可变投影或引用 envelope | 复用正文引用，完成后清空 |
| messages.`attachments` | 消息附件列表 | 仅保存附件元信息 |
| jobs.`payload/episode_numbers/events/output` | 任务请求、目标集、进度事件、后处理产物元信息 | 业务控制大小，不适用统一分流 |
| chat_turns.`request` / chat_events.`event` / chat_usage.`usage` | 聊天请求、单个协议事件、供应商 token 用量 | 事件逐条追加，回合不保存整段事件数组 |
| model_configs.`models/default_models/persistence` | 含 API 地址和密钥变量名的模型目录、默认模型及可选存储配置 | 可变映射留 SQL；不存明文凭证；旧 endpoints 列保留但不再读取 |

`thinkreel_documents` 与所有实体的 `extra` 均已移除，回答流映射合并到 chat_turns.message_id。
项目标题、参数、预算、账本、媒体位置使用普通列。项目原文 source 使用 TEXT；
笔记 content_text 使用 TEXT；云端原文和笔记这两个正文列为空，使用 OpenSearch 引用。
本地超限分别引用 source_blob_id/blob_id；笔记通过 content_format 区分文本和序列化 JSON。
完整字段及约束见 [实际字段字典](database-fields.md)。业务转换在 Service/Repository，
通用数据库层仅接受已声明集合及字段。

本地默认正文阈值为 **256 KiB**，项目原文上限16 KiB，笔记上限60 KiB；
依据规范 JSON UTF-8 字节数判断。云端所有正文保存 OpenSearch，不使用内联阈值。
JSON 类型自身不限制成“小 JSON”，注释也不是容量约束；
目前模型配置、请求、单事件等仍需由各业务控制大小，不能声称所有 JSON 都已自动外置。
若工作负载希望更多正文进入原件服务，可降低阈值，例如：

```yaml
persistence:
  inline_content_bytes: 16384  # 新写入正文超过16 KiB时外置
```

这样会缩小 SQL 热行，但增加原件登记、磁盘或云读取开销；不自动转换已有正文。

云端正文与检索投影分别保存：`thinkreel-contents` 的 `_source` 保存规范 JSON 和 SHA256，
业务 SQL 保存不可变正文 ID 和原索引名；`thinkreel-memories` 等索引保存可重建的检索投影。
请求、预算、付费状态和供应商任务 ID 仍同步提交到 SQL。正文不会覆盖同 ID 的旧版本，
因此并发保存的 SQL CAS 失败不影响已提交内容。

## 写入流程

云端写入先确认 OpenSearch 正文，再提交 SQL 元数据：

```mermaid
sequenceDiagram
    participant UseCase as Repository / Service
    participant Blob as OpenSearch正文
    participant SQL as RDS元数据
    participant Worker as 索引Worker
    participant OS as OpenSearch
    UseCase->>Blob: 规范JSON、SHA256，每次创建独立正文ID
    Blob-->>UseCase: 写入确认、正文ID和索引名
    UseCase->>SQL: 同事务写元数据、正文引用、revision、outbox
    SQL-->>UseCase: 提交成功
    Note over UseCase,SQL: 正文失败则不提交SQL；SQL失败仅留下孤立正文
    Worker->>SQL: 领取到期outbox任务并设置租约
    Worker->>Blob: mget恢复正文并校验
    Worker->>OS: bulk，external_gte版本=业务revision+1
    OS-->>Worker: 每项成功或失败
    Worker->>SQL: 批量完成/退避；成功清空payload
```

正文写入发生在 SQL 写锁之外。SQL 失败或 CAS 冲突可留下不可见的孤立正文，
旧修订的正文也保留，不自动回收。检索结果必须回 SQL 验证存在性和租户；
不能把 OpenSearch 搜索命中直接当作业务实体返回。
本地短正文存 SQLite，大正文先可靠写本地文件，再登记引用；本地原件支持
[只读盘点](storage.md#正文分流与可靠原件)，该盘点不包含 OpenSearch 孤立正文。
项目保存把根设定、改动组件、操作状态、追加账本、产物与 outbox 组合为同一 SQL 事务，
付费预留/submitting 仍以 SQL 为准；云端保存包含正文的项目修订需要 OpenSearch 可用。

删除由 `Repository.delete()` 和 `ProductionStore.delete()` 提供内部入口。
先在 SQL 同事务删除元数据并登记 delete outbox，再删除正文和检索投影；
远程清理失败保留退避任务，业务立即不可见。项目删除同时移除组件、操作、账本、任务、产物和笔记元数据。
旧投影任务会检查 SQL 存在性，删除投影使用版本号；即使残留投影暂时被召回，也会被 SQL 校验过滤。
正文保留与备份周期、孤立正文回收另行管理；当前未新增 HTTP 删除路由。

媒体流程不同：先保存 media_files 和本地文件，再上传云归档。
上传失败保留 archive_pending，后台只重试归档；生成模型不会因此被再次调用。
媒体归档采用 SDK 上传确认，缺失恢复时校验；大 JSON 原件的上传还额外下载校验。

## 读取与检索流程

**按 ID、会话消息页、用户记忆页读取**先查 SQL。云端按原 `content_index/content_id`
每批最多200条 mget，校验规范 JSON 的 SHA256 后返回；缺失或损坏明确报错。
本地 inline 正文直接返回；
blob_id 正文批量查询 blobs 元信息，然后最多4路读取原件，验证 SHA256/大小后还原 JSON。
SQL 记录保留原存储位置列，更换默认 bucket 后仍按原 provider/bucket/endpoint/region 恢复。

**长期记忆全文检索**由 MemoryManager.retrieve_memories 执行：

1. 启用 OpenSearch 且有查询词时，向 `thinkreel-memories` 发 `match content`，带 `user_id.keyword` 过滤。
2. 得到候选 ID，批量回 SQL，再次校验 user_id；返回 SQL 当前正文或原件恢复的正文。
3. 搜索异常或没有有效候选时，读取该用户最近最多1000条记忆，恢复正文后按关键词、重要度、时间评分。
   云端此降级仍需 OpenSearch 正文存储可用，不能从 RDS 重建丢失正文。

```mermaid
sequenceDiagram
    participant Caller as 记忆检索
    participant OS as OpenSearch
    participant SQL as SQL真源
    participant Blob as OpenSearch正文 / 本地原件
    Caller->>OS: 用户过滤 + match全文检索
    OS-->>Caller: 候选ID，按检索顺序
    Caller->>SQL: get_many，批量读当前实体并核对用户
    opt 正文为引用
        Caller->>Blob: 按原位置读取/恢复并校验
        Blob-->>Caller: 规范JSON正文
    end
    Caller-->>Caller: 返回有效候选的最新正文
    opt 搜索异常或无有效结果
        Caller->>SQL: 当前用户最近1000条
        Caller-->>Caller: 关键词/重要度/时间排序
    end
```

当前实际调用搜索的入口是长期记忆检索；并未实现所有项目/消息的统一全文搜索 API，
也没有向量检索。其他集合已生成投影，不代表已有对应搜索功能。
检索投影后台更新、refresh=false，刚写入的记忆可能还不能被全文检索召回；
立即读取走 SQL 元数据和 OpenSearch 实时 mget。
回 SQL 校验能保证返回的用户和正文正确，不能消除旧索引候选遗漏。

图片/视频/音频不进入 OpenSearch。历史媒体按 filename 查询 media_files，
缺失工作副本且已完成云归档时下载原对象并校验，再签发播放器访问链接。

## 建库和建表在哪里执行

| 入口 | 行为 |
| --- | --- |
| `sql/mysql/create_database.sql` | 手动 CREATE DATABASE / USE 示例，不在自动迁移清单 |
| `Database.ensure_database()` | 根据配置的 database 动态生成 CREATE DATABASE IF NOT EXISTS；库存在则直接使用 |
| `bash bin/sql.sh upgrade --backend rds` | 确保库存在，取得迁移锁，执行 init.json |
| `persistence.rds.create_schema: true` | 启动时执行同一建库/迁移链 |
| SQLite Storage 启动 | 创建数据库文件，自动执行 SQLite 清单；SQLite 没有 CREATE DATABASE |
| `bash bin/sql.sh status ...` | 只读状态，不创建库/文件，也不执行 DDL |

MySQL 使用已有目标库时运行表基线即可。自动建缺失库需要建库权限，
PSM/受管环境先由数据库平台创建库。手动文件中的 thinkreel 是示例名，执行前修改两处库名。
`sql/init.json` 只列业务表基线，迁移历史表由工具自动创建。

MySQL 初始普通索引已放在 CREATE TABLE 内；SQLite 语法要求单独 CREATE INDEX，
使用 IF NOT EXISTS 后可重复执行。两种方言都不因 IF NOT EXISTS 自动修正错误表结构：
迁移工具额外核对字段/主键/唯一性/外键/索引，并在 MySQL 半完成初始化时补齐缺失索引。
手动执行基线不写迁移历史，之后执行 upgrade 可验证并登记。
