# SQL directory and initialization

Tables, fields and indexes come from `app/storage/database/schema.py`; `scripts/generate_schema.py` generates both dialects. Do not manually edit generated SQL. See [storage relationships](../docs/storage-architecture.en.md), the [field dictionary](../docs/database-fields.en.md) and [English SQL comments](../docs/sql-comments.en.md). Managed SQL keeps its original comments to preserve checksums.

```text
sql/
  init.json                 # Only automatic migration manifest
  mysql/
    create_database.sql     # Manual creation/selection example, outside manifest
    1.0.0.sql               # Full MySQL baseline, inline indexes and native COMMENT
  sqlite/
    1.0.0.sql               # Full SQLite baseline, separate idempotent indexes
    1.1.0.sql               # Delivery settings; available in both dialects
    1.2.0.sql               # Conversation pinning; both dialects
    1.3.0.sql               # Creative language; historical projects remain Chinese
    1.4.0.sql               # Session-project history and switching
examples/sql/               # Manual query examples, not initialization
```

## Groups and identities

The baseline creates original registry, sessions/memory, production/paid recovery, jobs/media, artifacts/notes, index outbox and chat/configuration groups in foreign-key order. All business tables use `thinkreel_`. Later migrations add fields and session-project associations. The migration tool creates `thinkreel_schema_migrations` separately.

MySQL exposes table/column COMMENT metadata; SQLite preserves explanations in SQL line comments.

| Table suffix | Unique business identifier |
| --- | --- |
| sessions/messages/memories | session_id/message_id/memory_id |
| projects/project_components | project_id/record_id |
| generation_operations/project_ledger | operation_id/ledger_id |
| jobs/media_files | job_id/file_id |
| artifacts/production_notes | artifact_id/note_id |
| blobs/index_outbox | blob_id/outbox_id |
| chat_turns/chat_events | turn_id/event_id |
| chat_usage/model_configs | usage_id/config_id |
| session_projects | link_id |

Every business table also has auto-increment `id`: MySQL BIGINT AUTO_INCREMENT or SQLite INTEGER PRIMARY KEY AUTOINCREMENT. API IDs map to business identifiers; foreign keys and examples use them. Component `record_id` is global, while `component_id` is project-local. Migration history retains its composite key.

Generic `thinkreel_documents` and `extra` are removed. Fixed settings, amounts and locations use columns; variable requests/events/components/model maps retain JSON. Adapter defaults are not SQL server defaults: direct INSERT must supply required values.

## Creation and idempotency

```bash
bash bin/sql.sh upgrade --data-dir /your/new/thinkreel
bash bin/sql.sh status --data-dir /your/new/thinkreel
bash bin/sql.sh upgrade --backend rds
```

`status` creates nothing. RDS upgrades read YAML/.env. `Database.ensure_database()` safely quotes the configured name; manual creation requires adapting both example database names:

```bash
mysql -h MYSQL_HOST -u MYSQL_USER -p < sql/mysql/create_database.sql
mysql -h MYSQL_HOST -u MYSQL_USER -p thinkreel < sql/mysql/1.0.0.sql
```

That manual file is outside automatic startup. SQLite creation is file creation, not CREATE DATABASE. RDS `create_schema:true` uses the automatic chain; false requires explicit upgrade. Managed platforms may need a precreated database.

MySQL ordinary indexes are inside CREATE TABLE to avoid duplicate creation on baseline replay; SQLite uses separate CREATE INDEX IF NOT EXISTS. Existing unique constraints already provide artifact `(project_id,project_revision)` and ledger `(project_id,entry_index)` indexes.

IF NOT EXISTS does not establish structural correctness. Migration tools validate schema/history and add missing indexes to matching partial MySQL initialization. Manual SQL does not record history; subsequent upgrade validates/registers it. SQLite migration rolls back failed DDL; MySQL implicitly commits DDL and uses a migration lock.

```bash
PYTHONPATH=. .venv/bin/python scripts/generate_schema.py
PYTHONPATH=. .venv/bin/python scripts/generate_schema.py --check
```

The command generates/checks SQL and both language field dictionaries plus the English comment reference. SQL baseline version is independent of application version. Do not rewrite an executed baseline or resign old checksums; use a new empty database for incompatible historical baselines and new incremental versions after deployment.
