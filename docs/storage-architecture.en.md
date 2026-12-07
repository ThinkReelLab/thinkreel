# Storage relationships and retrieval

Local mode requires SQLite and files. Cloud mode requires RDS for metadata/transactions, OpenSearch for bodies and object storage for media. SQLite and RDS are alternative business databases, not two destinations for simultaneous writes. LangGraph checkpoints remain a separate SQLite file even with RDS.

See [configuration and backups](storage.en.md), [SQL organization](../sql/README.en.md) and the [field dictionary](database-fields.en.md).

| Store | Data | Responsibility |
| --- | --- | --- |
| SQLite | Local metadata, short bodies, references, paid state, ledger and queues | Local transactions and recovery |
| RDS/MySQL | Cloud metadata, body IDs/indexes, state, ledger and queues | Visibility, pagination and row locking |
| OpenSearch | Immutable bodies and separately rebuildable search projections | Batch body retrieval and candidate search |
| Disk/OSS/COS/TOS | Oversized local JSON originals, images, video, audio and subtitles | Durable files and verified recovery |

```mermaid
flowchart TD
  A["Session, memory and production services"] --> SQL["SQLite or RDS"]
  A --> C["ContentService / BlobService"]
  C --> B["Cloud immutable OpenSearch bodies"]
  C --> L["Local immutable originals"]
  A --> M["Media inventory and archival"]
  M --> O["OSS / COS / TOS"]
  SQL --> Q["Immutable index_outbox"]
  Q --> W["Bounded bulk, leases and retry"]
  W --> S["Search projections"]
  R["Memory query"] --> S
  S --> IDs["Candidate IDs"]
  IDs --> SQL
  SQL --> C
  C --> Result["Current, ownership-checked bodies"]
```

`metadata:rds` with SQLite content or local media is rejected. Local metadata can additionally use search projections without moving its source bodies. Redis remains an optional adapter; current entity reads go directly to SQL.

## Why JSON remains in SQL

Relationships, filtering, ordering, uniqueness and amounts use ordinary columns. Variable structures that usually are not indexed remain JSON; splitting them into many columns or moving all of them to search does not automatically improve transactions.

| Field | Contents and routing |
| --- | --- |
| `messages/memories.content_inline` | Local short canonical body; oversized uses `blob_id`; cloud uses body ID/index |
| `sessions/projects.model_overrides` | Small capability-to-model mapping |
| `components/artifacts.payload` | Body envelope: local inline/blob, cloud ID/index |
| `generation_operations.state` | Requests, paid submission and task state; text result uses a routed `result_payload`; oversized remaining state is rejected |
| `index_outbox.payload` | Immutable projection/reference, cleared on completion |
| `messages.attachments` | Attachment metadata |
| `jobs.payload/episode_numbers/events/output` | Requests, targets, progress and output metadata; business-bounded, not generic body routing |
| `chat_turns.request/chat_events.event/chat_usage.usage` | Request, one event and returned usage; no whole-turn event array |
| `model_configs.models/default_models/persistence` | Variable catalog/configuration with credential-variable names, not secret values |

Source and note TEXT columns are empty in cloud mode, using OpenSearch references. Local source above 16 KiB and canonical note JSON above 60 KiB are external; other bodies default to 256 KiB. `content_format` distinguishes text/serialized note JSON. Generic `extra` and the generic document table are removed.

JSON itself imposes no “small JSON” size cap. Requests, events and configurations need their business controls. Lowering `inline_content_bytes` reduces newly written local hot-row bodies but adds original registration and file-read work; it does not convert existing bodies:

```yaml
persistence:
  inline_content_bytes: 16384
```

`thinkreel-contents` holds canonical immutable JSON and SHA256; `thinkreel-memories` and other indexes hold rebuildable projections. New body IDs protect old content from failed SQL CAS updates. Budget and supplier task state still commit synchronously to SQL.

## Write and delete sequence

```mermaid
sequenceDiagram
  participant Service as Repository / Service
  participant Body as OpenSearch bodies
  participant SQL as RDS
  participant Worker as Index scheduler
  participant Search as Search projections
  Service->>Body: Write canonical JSON, SHA256 and new body ID
  Body-->>Service: Confirm reference
  Service->>SQL: Transaction: metadata, reference, revision, outbox
  SQL-->>Service: Commit
  Worker->>SQL: Claim due work and lease
  Worker->>Body: mget and verify
  Worker->>Search: external_gte bulk, revision + 1
  Worker->>SQL: Batch completion or backoff
```

Body I/O occurs outside SQL locks. Body failure prevents metadata commit; SQL failure leaves an orphan body, not visible business content. Local large bodies are durably published before references. [Read-only original auditing](storage.en.md#body-routing-and-durable-originals) does not cover orphaned OpenSearch bodies.

Project saves combine settings, changed components, attempts, ledger, artifacts and outbox in one transaction. Internal deletion first commits metadata deletion and delete outbox, then clears bodies/projections. Failed cleanup cannot make deleted metadata visible. Old projection work checks SQL existence and uses versioned deletion. Retention and orphan collection remain separate maintenance concerns.

Media uses a different sequence: save local file and `media_files`, then archive. `archive_pending` failures retry uploads without regenerating media. Body-original upload additionally downloads for verification.

## Read and search sequence

ID reads, message pages and user memory pages query SQL first. Cloud bodies are retrieved by their original index/ID in batches up to 200 with SHA256 validation. Local inline data returns directly; external bodies batch-load registry metadata and use up to four concurrent file reads with hash/size verification.

`MemoryManager.retrieve_memories` is the current full-text search entry:

1. With search enabled and query text, match `content` in `thinkreel-memories` with `user_id.keyword` filtering.
2. Batch-load candidate IDs from SQL, verify owner again and restore current bodies.
3. On search failure or no valid candidates, load up to 1,000 recent memories for that user and score keyword relevance, importance and recency.

Cloud fallback still needs OpenSearch **body storage**. RDS cannot reconstruct missing bodies.

```mermaid
sequenceDiagram
  participant Caller as Memory retrieval
  participant Search as OpenSearch projection
  participant SQL as SQL source
  participant Body as Body storage
  Caller->>Search: Owner-filtered full-text query
  Search-->>Caller: Candidate IDs
  Caller->>SQL: Batch current entities and verify owner
  Caller->>Body: Restore referenced bodies and verify
  Body-->>Caller: Canonical content
  opt Search unavailable or no valid result
    Caller->>SQL: Up to 1000 recent user memories
    Caller->>Caller: Keyword, importance and recency scoring
  end
```

Other projected collections do not imply a public unified project/message search API. There is no vector retrieval here. `refresh=false` means recently written memories can be absent from candidate search even though SQL plus realtime body mget can read them immediately. SQL verification fixes returned ownership/content, not candidate omission.

Images/video/audio never enter OpenSearch. Historical filenames resolve through the original media inventory and verified cloud recovery.

## Database creation

| Entry | Behavior |
| --- | --- |
| `sql/mysql/create_database.sql` | Manual example outside the manifest |
| `Database.ensure_database()` | Safely quotes configured name for missing-database creation |
| `bash bin/sql.sh upgrade --backend rds` | Ensures database, obtains lock and applies manifest |
| `persistence.rds.create_schema:true` | Same chain at startup |
| Local Storage startup | Creates SQLite file and applies manifest |
| `bash bin/sql.sh status ...` | Read-only; no creation or DDL |

Managed platforms may require precreated databases. MySQL ordinary indexes are inside CREATE TABLE; SQLite uses separate `CREATE INDEX IF NOT EXISTS`. Idempotent creation is not schema validation. Migration tools check columns, keys, foreign keys, indexes and history, and complete matching partial MySQL initialization. Manual baseline execution alone does not record migration history.
