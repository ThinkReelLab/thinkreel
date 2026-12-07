# Storage configuration and data organization

Storage implementations live in `app/storage/`: `Database` provides SQL queries and
transactions, `Migrator` manages database migrations, and `Repository` composes entity
access with content storage. `StorageConfig` in `app/config/storage_config.py` validates
connections, cache, media and checkpoints. YAML retains the `persistence` key as a
configuration group; it does not represent a separate code directory.

`CONFIG` selects `config/studio.yaml` for models, connections and media. Local defaults use SQLite and local files. Cloud mode requires **RDS/MySQL, OpenSearch and object storage together**. Redis is optional and is not the business source of truth.

SQL uses a fresh **1.0.0 baseline**, with later incremental migrations, for SQLite and **MySQL 8.0.16+**. It does not convert older data. Business and migration tables use `thinkreel_`; default search prefix is `thinkreel`, object prefix `thinkreel/media`. Renaming does not move tables, objects or Docker volumes, or resign migration checksums. Use a new empty database or `DATA_DIR` when moving from an incompatible old baseline.

See [storage relationships](storage-architecture.en.md), [SQL directory](../sql/README.en.md) and the [field dictionary](database-fields.en.md).

## Configuration and prerequisites

| Section | Purpose | Enablement |
| --- | --- | --- |
| `config_store` | Catalog source and document ID | YAML by default; optional database source |
| `models/default_models` | Addresses, key-variable names, versions, capabilities and prices | Match actual account availability |
| `persistence.metadata` | `sqlite/rds` | Selects the business SQL backend |
| `persistence.content` | `sqlite/opensearch` | Cloud bodies require OpenSearch |
| `persistence.cache/redis` | Optional Redis adapter | Entity reads currently query SQL directly |
| `persistence.rds` | MySQL pool, timeout and account variables | RDS metadata or database catalog |
| `persistence.opensearch` | Host, authentication and index prefix | OpenSearch content |
| `persistence.inline_content_bytes` | Local canonical JSON byte threshold | Default 262,144; cloud bodies are never inline |
| `persistence.checkpoint_path` | LangGraph SQLite file | Default `DATA_DIR/checkpoints.sqlite3` |
| `persistence.media_path` | Persistent media directory | Default `DATA_DIR/media` |
| `persistence.media` | Local/OSS/COS/TOS | Cloud provider requires connection settings |

The default is `metadata: sqlite`, `content: sqlite`, `media.provider: local`. `metadata: rds` requires `content: opensearch` and `media.provider: oss/cos/tos`; incomplete combinations are rejected. Graph checkpoints remain SQLite and deployment supports one Worker process. SQL leases protect queue claiming, not a complete distributed deployment.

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

Set corresponding variables in `.env` and install `object-storage`. Host fields exclude protocol and port. Ordinary MySQL uses `mysql+pymysql`; internal PSM requires its own driver. Password fields contain variable names, avoiding manual URL encoding.

`${NAME}` resolves missing/empty variables to an empty string; `${NAME:-default}` uses the default. A placeholder occupies the whole quoted YAML field; its value is not reparsed as YAML. Model addresses, key-variable names, model IDs, connection and log paths support placeholders. Existing nonempty `DATABASE_URL`, `REDIS_URL`, `CONFIG_DATABASE_URL` and complete `OPENSEARCH_URL` inputs take priority. Syntax compatibility does not imply old-data conversion.

Redis ACL username, port, database and TLS must match the instance; default database is zero and password-only authentication leaves username empty. Creating a Redis adapter does not add entity caching to the current direct-SQL read path.

## Entities, bodies and transactions

`app/storage/database/schema.py` defines one entity contract for both dialects. Database `id` is auto-increment, while a nonempty unique string is the business ID. API/domain `id`, CAS, cursors and search projections use that business ID. Message foreign keys reference `session_id`; body foreign keys reference `blob_id`. Migration history retains `(app_name, profile, version)` as its composite key.

| Table, with `thinkreel_` prefix | Contract |
| --- | --- |
| `sessions` | User/update-time/ID pagination; atomic `next_message_index` |
| `messages` | Session foreign key and unique `(session_id,message_index)`; body references |
| `memories` | User/creation-time/ID pagination, importance and optional source session |
| `projects` | Root settings, compatibility budget, reservations and revision; source references |
| `project_components` | Independent candidate, asset, episode and shot payloads |
| `generation_operations` | Attempts, model, provider task ID, active status and recovery state |
| `project_ledger` | Append-only integer micro-CNY amounts; 1 CNY = 1,000,000 |
| `jobs` | Unique request keys, due-time and lease indexes |
| `media_files` | Filenames, original cloud location, checksums, archival leases and backoff |
| `artifacts/production_notes` | Immutable revision history and routed note bodies |
| `blobs` | Immutable-original locations, object keys, hash, bytes, MIME and format version |
| `index_outbox` | Immutable per-revision work, leases, attempts, errors and completion |
| `chat_turns/chat_events/chat_usage` | Turn requests, individually appended events and usage |
| `model_configs` | Models/defaults/persistence; legacy `endpoints` retained but unused |
| `session_projects` | Historical project associations within a conversation |
| `schema_migrations` | Applied versions, checksums and execution records |

Generic `extra` fields and `thinkreel_documents` are removed. Unknown fields/collections are rejected. Fixed properties use columns; variable requests, events, attachments and structured bodies retain JSON. UTC ISO-8601 timestamps have fixed microseconds for identical sorting across backends.

The field dictionary specifies exact lengths, precision and constraints. Principal type choices are:

| Category | Type and purpose |
| --- | --- |
| Database row ID | MySQL BIGINT / SQLite INTEGER, auto-increment; public identity remains a string |
| Business identifiers and locations | Bounded VARCHAR; relationship columns match their targets and supplier IDs are not assumed UUIDs |
| SHA256 | VARCHAR(64), preserving the complete hexadecimal digest |
| Source, requirements, local notes and errors | TEXT; large bodies follow routing thresholds and cloud bodies use references |
| Project ledger amounts | BIGINT micro-CNY; 1 CNY = 1,000,000, avoiding floating-point money |
| Chat reservation, billable units and memory importance | DECIMAL(20,10), DECIMAL(20,6) and DECIMAL(8,6), respectively |
| Message sequences, revisions and file size | BIGINT for cumulative growth |
| Creation, retry and lease times | VARCHAR(40), fixed-microsecond UTC ISO-8601 for consistent ordering |
| Variable requests, events, model maps and recovery state | JSON; relationships, filters and amounts retain ordinary columns |

Historical budget columns are compatibility fields, not spending limits. VARCHAR lengths count characters; MySQL TEXT capacity counts bytes. SQLite does not enforce declared VARCHAR lengths, so SQLite checks do not replace MySQL capacity checks or real deployment integration.

```mermaid
flowchart TD
  API["API / ChatRuntime / ProductionService"] --> UC["Managers and project storage services"]
  UC --> C["ContentService / BlobService"]
  C --> B["Cloud: immutable OpenSearch bodies"]
  C --> L["Local: immutable disk originals"]
  UC --> R["Repository / ProductionStore"]
  R --> SQL["One SQL transaction: entity, revision, ledger, outbox"]
  SQL --> IW["Independent index scheduler"]
  IW --> S["Rebuildable search projections"]
  SQL --> MW["Independent media archival"]
  MW --> O["OSS / COS / TOS media"]
```

Ordinary message pages use one session validation and one page query. Memory pages directly filter by user with LIMIT/cursor. `get_many` batches at most 200 IDs. Search returns candidate IDs, then SQL verifies ownership and loads current bodies. A failed search projection falls back to recent user records; cloud body recovery still needs OpenSearch.

Message append prepares the body, then locks the session, validates the message ID, allocates a sequence, updates its counter and writes references/outbox in one transaction. Same ID/content is idempotent; changed content conflicts. It does not scan history for a maximum sequence.

Project save prepares bodies and uses project-revision CAS to atomically save changed components, recovery state, reservations, ledger and artifact references. Reservation totals match ledger totals. Paid `submitting` markers and provider IDs are synchronous SQL state; explicit retries archive previous attempts. SQLite uses `BEGIN IMMEDIATE` and explicit read snapshots; MySQL uses transactions and row locks.

## Body routing and durable originals

Cloud messages, memories, source, components, text results, artifacts and notes always live in OpenSearch. SQL holds `content_id/content_index` or a reference envelope. Each write creates an independent body ID with canonical JSON and SHA256. Reads use original index names, mget batches up to 200 and integrity checks; missing or corrupt bodies fail explicitly.

Local short bodies remain inline; larger bodies use `blob_id`. Source is external above 16 KiB, canonical note JSON above 60 KiB and other bodies above the configured default 256 KiB. ContentService and ProjectStorageService own routing; generic SQL does not interpret business bodies.

```mermaid
sequenceDiagram
  participant App as Repository / Service
  participant Body as Body storage
  participant SQL as Metadata
  participant Index as Background indexer
  App->>Body: Write independent cloud body or durable local original
  Body-->>App: Stable reference and integrity metadata
  App->>SQL: Commit reference, entity, revision and outbox
  SQL-->>App: Success
  Index->>SQL: Claim bounded immutable work
  Index->>Body: Restore and verify body
  Index->>Index: OpenSearch external_gte bulk
  Index->>SQL: Complete or back off
```

Remote body writes occur before and outside the SQL write lock. Body failure prevents metadata commit. SQL/CAS failure leaves an invisible orphan rather than overwriting old bodies. SQL controls business visibility and search must validate against it. Old bodies/orphans are not automatically collected.

Local originals use `media_path/blobs/<first-two-sha-characters>/<sha>`. Registered cloud locations remain stable after default bucket changes. Missing working copies recover through the original location, verify hash/size and publish atomically. An unregistered file after SQL failure is not automatically deleted.

```bash
PYTHONPATH=. .venv/bin/python scripts/audit_blobs.py --data-dir /your/persistent/thinkreel
```

This explicit read-only full scan reports unregistered files, unreferenced registrations, missing registrations/copies and capacity, including history, operation and failed-outbox references. A missing cloud working copy is not proof that the original is lost. Unreferenced entries are only collection candidates; concurrent writes, backups and retention must be considered. It does not enumerate cloud bucket orphans or orphaned OpenSearch bodies.

Internal `Repository.delete()` / `ProductionStore.delete()` commit metadata deletion and a delete outbox before remote cleanup. Failed cleanup backs off while the entity remains invisible. Project deletion removes component, operation, ledger, job, artifact and note metadata. This storage layer does not itself introduce HTTP deletion routes.

## Background scheduling

Generation uses random SQL claim tokens, 60-second leases and ten-second renewals. Lost claim responses wait for lease expiry and rely on saved paid-operation state. Final-save failure retries saving, not completed business execution. Losing a lease cancels new business operations; shutdown waits for in-flight I/O before releasing the process lock.

Indexing claims at most 100 entries, sends groups of 20 and allows five seconds for subsequent sends. It cannot interrupt a request already sent. Unsent work releases leases without consuming failures. Leases last 60 seconds, exponential backoff caps at 300 seconds and twelve failures enter `failed`. Bulk uses `external_gte`, business `revision+1` and `refresh=false`; superseded versions are complete rather than errors.

Each group acknowledges successes/failures in one transaction. Completed payloads are cleared, preserving diagnostics. `IndexOutbox.stats()`, `replay_failed()` and `prune_completed()` expose status, explicit replay and completed-record cleanup, defaulting to seven-day retention. Pending/failed work is not automatically discarded and backlog capacity has no automatic hard cap.

Index/media errors appear in `/health.background_errors`. Cloud startup also checks required body storage. Media scheduling runs each minute, claiming 25 due records; upload backoff retries archival only, retaining disk copies without automatic eviction.

## SQL initialization and upgrades

`sql/init.json` is the only automatic manifest. Version 1.0.0 is a full business baseline independent of application version; migrations 1.1.0–1.4.0 add delivery, pinning, language and session-project history. Manual database creation and `examples/sql` are outside the manifest.

```bash
bash bin/sql.sh status --data-dir /your/new/thinkreel
bash bin/sql.sh upgrade --data-dir /your/new/thinkreel
bash bin/sql.sh status --backend rds
bash bin/sql.sh upgrade --backend rds
PYTHONPATH=. .venv/bin/python scripts/generate_schema.py
PYTHONPATH=. .venv/bin/python scripts/generate_schema.py --check
```

Local Storage runs the manifest at startup. RDS `create_schema:true` ensures the database and locks/validates/applies migrations; false requires CLI initialization first. Automatic missing-database creation safely quotes the configured name. Managed/PSM databases may need platform creation. `status` is read-only and creates no files or database.

SQLite DDL and history share a rollback-capable transaction. MySQL DDL commits implicitly; `GET_LOCK` serializes migration and a partial retry accepts only matching structures, adding missing indexes. Changed recorded checksums, gaps and unknown versions are rejected. Add new versions rather than modifying an executed baseline.

## Database model catalog

```bash
PYTHONPATH=. .venv/bin/python scripts/import_studio_config.py \
  --config config/studio.yaml --create-schema
```

The import writes models/defaults, optionally persistence with `--include-persistence`, using revision CAS for `thinkreel_model_configs/config_id=active`. Legacy endpoints become `{}`. Existing schemas can omit `--create-schema`. Set `config_store.source: database` and restart. Bootstrap connections remain YAML/.env to avoid circular loading; import saves placeholders/key-variable names rather than resolved secrets. See [model configuration](models.en.md).

## Cloud media and historical access

Install `bash bin/install.sh --extra object-storage`, set `OBJECT_ACCESS_KEY/OBJECT_SECRET_KEY`, optionally `OBJECT_SESSION_TOKEN`, and a bucket:

| Provider | Endpoint | Region |
| --- | --- | --- |
| OSS | `https://oss-cn-hangzhou.aliyuncs.com` | Optional |
| COS | Usually left to the SDK | For example `ap-shanghai` |
| TOS | `https://tos-cn-beijing.volces.com` | `cn-beijing` |

Historical media keeps original provider/bucket/endpoint/region and credential-variable names. Changing defaults does not relocate it. Media upload uses SDK confirmation; recovery verifies hash/size. Original-body upload additionally verifies by downloading, a separate path.

```mermaid
sequenceDiagram
  participant UI as Studio
  participant API as File resolve API
  participant SQL as media_files
  participant Cloud as Object storage
  UI->>API: POST filename with Bearer authentication
  API->>SQL: Original location, hash and size
  opt Archived working copy is missing
    API->>Cloud: Download original object key
    API->>API: Verify and restore atomically
  end
  API-->>UI: One-hour signed URL, MIME and expiry
  UI->>API: Signed GET/HEAD with Range
```

Downloads are POST; preview GET/HEAD signatures authorize a single file and expire on restart/timeout. Persist filenames, not supplier URLs, signed URLs or browser Blob URLs. Asynchronous processing restores files through `path_async` in a thread. Upload only registers media and does not create project artifact revisions.

## Chat events and backups

Chat events have `turn_id:000000000000` business keys. Event append and `chat_turns.event_count` update share a transaction; pages use turn/index. Response `message_id` uniquely maps its turn. Startup finds running turns, preserves partial events and marks interruption without replaying uncertain tool effects.

Backups should stop the service and include SQL, graph checkpoints, media/originals and conversation workspaces. Cloud mode additionally requires OpenSearch body backups; RDS cannot reconstruct lost bodies. Do not copy only the main SQLite file while it is writing. Original registry paths are absolute: restore the original mount or make a controlled location mapping rather than changing only default `media_path`. Cloud archival is not a metadata/checkpoint backup. Old-code rollback needs the original code and backups; no reverse data conversion is provided.
