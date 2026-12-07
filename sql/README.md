# SQL 目录与初始化

表、字段、索引说明统一来自 `app/storage/database/schema.py`，
由 `scripts/generate_schema.py` 生成两种方言；不要直接修改生成结果。
存储分工、正文分流与检索链见 [存储组织关系](../docs/storage-architecture.md)，
全部实际字段见 [字段字典](../docs/database-fields.md)。

```text
sql/
  init.json                 # 唯一自动迁移清单
  mysql/
    create_database.sql     # 手动建库/选择库示例；不在清单中
    1.0.0.sql               # MySQL完整业务基线，表内索引/原生COMMENT
  sqlite/
    1.0.0.sql               # SQLite完整业务基线，幂等独立索引/行注释
    1.1.0.sql               # 后期交付配置增量，两种方言均提供
    1.2.0.sql               # 对话置顶状态增量，两种方言均提供
    1.3.0.sql               # 中英文创作语言增量，历史项目保持中文
    1.4.0.sql               # 会话项目关联增量，保留历史项目并支持切回
examples/sql/               # 人工查询示例，不参与初始化
```

## 基线的业务分组

| 顺序 | 分组 | 表 |
| --- | --- | --- |
| 01 | 原件登记 | blobs |
| 02 | 会话与长期记忆 | sessions / messages / memories |
| 03 | 制作项目与付费恢复 | projects / project_components / generation_operations / project_ledger |
| 04 | 任务与媒体归档 | jobs / media_files |
| 05 | 产物历史与制作笔记 | artifacts / production_notes |
| 06 | 检索投影队列 | index_outbox |
| 07 | 聊天事件与配置 | chat_turns / chat_events / chat_usage / model_configs |

表名均带 `thinkreel_` 前缀，按外键依赖顺序创建。
每组有用途说明，每张表有字段解释和索引用途；MySQL 表/字段 COMMENT 可在数据库工具里查看。
SQLite 不支持原生 COMMENT，说明保留在 SQL 行注释中。
`thinkreel_schema_migrations` 由迁移工具创建，保存版本、校验和和执行时间。

## 主键与业务标识

所有业务表采用主键与业务标识分离的双标识结构，`id` 均由数据库自增，
业务标识列非空且唯一。MySQL 使用 `BIGINT AUTO_INCREMENT`，
SQLite 使用 `INTEGER PRIMARY KEY AUTOINCREMENT`，删除后不会复用已提交行的编号。

| 表 | 业务标识 |
| --- | --- |
| sessions / messages / memories | session_id / message_id / memory_id |
| projects / project_components | project_id / record_id |
| generation_operations / project_ledger | operation_id / ledger_id |
| jobs / media_files | job_id / file_id |
| artifacts / production_notes | artifact_id / note_id |
| blobs / index_outbox | blob_id / outbox_id |
| chat_turns / chat_events | turn_id / event_id |
| chat_usage / model_configs | usage_id / config_id |

组件的 `record_id` 是全局记录标识，`component_id` 保留项目内组件标识语义。
消息/正文外键引用 `session_id` / `blob_id`；业务 API 的 `id` 由存储适配层映射到业务标识列。
人工查询示例也使用业务标识进行排序和关联。迁移历史表保留原联合主键。

`thinkreel_documents` 和通用 `extra` 已移除；回答流映射合并到 chat_turns.message_id，
项目设定、媒体位置、账本等固定字段显式建列。请求、事件、组件、模型映射等可变结构保留 JSON。
直接执行 INSERT 时需提供非空字段；应用适配器默认值不是服务端 DEFAULT。

## 建库、执行与幂等性

```bash
# 本地：创建文件并初始化；status 不创建任何文件
bash bin/sql.sh upgrade --data-dir /your/new/thinkreel
bash bin/sql.sh status --data-dir /your/new/thinkreel

# RDS：使用 YAML/.env；确保目标库存在后执行清单
bash bin/sql.sh upgrade --backend rds
```

自动建库 SQL 在 `Database.ensure_database()` 中动态生成，使用配置库名并安全转义；
如需手动建库，可修改 `mysql/create_database.sql` 两处 thinkreel 后执行：

```bash
mysql -h MYSQL_HOST -u MYSQL_USER -p < sql/mysql/create_database.sql
mysql -h MYSQL_HOST -u MYSQL_USER -p thinkreel < sql/mysql/1.0.0.sql
```

此手动示例不会由启动读取，避免固定库名覆盖运行配置。SQLite 建库就是创建文件，没有 CREATE DATABASE。
RDS create_schema=true 启动使用同一自动链，false 时先显式执行 upgrade。

MySQL 普通索引放在 CREATE TABLE 内，避免重新执行基线时索引重复创建；
SQLite 普通索引只能独立创建，因此使用 CREATE INDEX IF NOT EXISTS。
artifacts 的 `(project_id, project_revision)`、ledger 的 `(project_id, entry_index)`
已有唯一约束及其索引，不再重复创建相同普通索引。
IF NOT EXISTS 只跳过已存在对象，不证明结构正确；迁移工具负责结构/历史校验，
并对 MySQL 半完成建表补齐缺失索引。手动基线可以重复执行，推荐仍通过 upgrade 纳管历史。

## 维护

```bash
PYTHONPATH=. .venv/bin/python scripts/generate_schema.py
PYTHONPATH=. .venv/bin/python scripts/generate_schema.py --check
```

SQL 基线版本1.0.0独立于应用版本2.0.0。本次仍按“无需兼容旧数据”整理新库基线；
已记录旧版1.0.0校验和的数据库不会自动重签或转换，请使用新空库。
后续正式部署后新增增量版本，不修改已执行文件。
