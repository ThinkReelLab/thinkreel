# Production flow and responsibilities

ThinkReel connects conversational planning to durable production services. The API, agent tools and Worker call the same service implementations; model adapters and storage clients retain their infrastructure roles.

## Module boundaries

| Directory/module | Responsibility |
| --- | --- |
| `app/agent/` | Product conversation runtime and production-tool orchestration |
| `app/engine/` | Reusable agent execution, models, tools, middleware, skills and checkpoints |
| `app/protocol/` | SSE event structures and serialization |
| `app/context/` | Sessions, messages, long-term memory and model context |
| `app/domain/` | Shared values, entities and commands without HTTP dependencies |
| `app/config/` | YAML/database configuration and model/persistence assembly |
| `app/prompt/` | Markdown templates rendered with placeholders such as `{request}` |
| `app/model/` | Capabilities, catalog, runtime model connection and provider protocols |
| `app/server/service/` | Production, conversation, file, content and recovery use cases |
| `app/storage/` | SQL/cache/search/object clients and repository transaction composition |
| `app/media/` | FFmpeg, subtitles and media processing with injected file access |
| `app/server/worker.py` | One-process queue, leases, recovery and independent background loops |
| `app/server/request/`, `routes/` | DTOs, HTTP resource routes, authentication and responses |
| `frontend/src/`, `app/static/` | React/API/SSE state and wheel-bundled build artifacts |
| `app/cli/` | POST API client |

### Agent engine naming

`app/engine/` provides the agent execution framework; callers assemble it through
its runtime wrapper, factory and middleware.

`app/engine/` groups code by responsibility. Subpackages use singular nouns,
and module names avoid repeating their package name:

| Module or subpackage | Responsibility |
| --- | --- |
| `config.py`, `schema.py` | `AgentConfig`, `SkillConfig`, `SubagentConfig` configuration and `Message`, `MessageState` message structures |
| `factory.py`, `runtime.py` | `AgentFactory` assembles the execution graph; `AgentRuntime` wraps event streaming and resource cleanup |
| `entry.py`, `builder.py` | The former injects `llm`, `checkpointer`, `backend`; the latter accepts convenience options for models and sandboxes |
| `offline.py`, `usage.py`, `cache.py` | `OfflineModel`, `UsageTracker` and `AgentCache` |
| `skill/`, `subagent/`, `tool/` | Skill loading and bundled resources, subagent registration, tool definitions and execution |
| `middleware/` | Modules named by purpose, such as `artifact`, `budget`, `compaction`, `permission` |
| `sandbox/` | `local`, `daytona`, `e2b`, `volc` implementations; `volcengine/` contains the provider client and credentials |
| `utility/` | Shared configuration merging, message chunks and logging |

The call chain is `ChatRuntime → AgentRuntime → AgentFactory → execution graph`.
Bundled skills live in `app/engine/skill/library/` and are staged into the
workspace at `skills/dir_0/` for the graph and tools to read.

Protocol classes describe event meaning; module names identify each category:

| Module | Main types and responsibilities |
| --- | --- |
| `app/protocol/event.py` | Shared `Event` fields; `EventType`, `MessageRole`, `MessageStatus`, `StepStatus` enums |
| `app/protocol/lifecycle.py` | `RunStarted`, `RunFinished`, `RunError`, `StepStarted`, `StepFinished` |
| `app/protocol/text.py` | `TextStart`, `TextContent`, `TextEnd` for text messages |
| `app/protocol/reasoning.py` | `ReasoningStart`, `ReasoningContent`, `ReasoningEnd` for reasoning messages |
| `app/protocol/intervention.py` | `InterventionStart`, `InterventionContent`, `InterventionEnd` for human intervention |
| `app/protocol/tool.py` | `ToolStart`, `ToolArguments`, `ToolResult`, `ToolEnd` |
| `app/protocol/artifact.py` | `Artifact` payload; `ArtifactStart`, `ArtifactContent`, `ArtifactEnd` transfer events |
| `app/protocol/custom.py` | `Custom` extension events |
| `app/protocol/serialization.py` | Event JSON generation, event sequences and text-delta merging |

Python class names are not wire identifiers. Clients recognize events through the `type`
field, including `RUN_STARTED`, `TEXT_MESSAGE_CONTENT` and `HIL_MESSAGE_START`.
Fields, enum values and persisted event formats remain consistent.

Services do not depend on FastAPI, Starlette, HTTP DTOs, routes or bootstrap. Agents import services without assembling an HTTP application. Generic Storage/Database supplies queries, transactions, CAS and indexes; Service/Manager handles business normalization and paid-state rules.

`app.server.bootstrap:create_app --factory` is the formal entry; importing it does not create directories or connect to databases. `app.server.api:app` remains lazy compatibility. Lifecycle cleanup releases Worker/chat resources even on startup failure.

Synchronous SQL/SDK work is dispatched through `app.server.service.async_io`; cancellation waits for in-flight persistence before releasing paid-operation leases and the data-directory lock.

Public error mapping lives in `app/utils/public_errors.py`. JSON response and SSE replay boundaries project safe user state; file/SSE streams are not buffered wholesale. Tool middleware removes raw errors before the next model call. Diagnostic logs retain issue IDs and bounded technical evidence.

## Creation to delivery

```mermaid
flowchart TD
  A["Long text and requirements"] --> B["Blockwise preparation and three initial directions"]
  Q["Latest strategy, characters, style and foreshadowing"] --> B
  B --> C{"Choose direction"}
  C --> D["Expand only selected script"]
  D --> R["Independent acceptance; at most three revision/reviews"]
  R -->|unaccepted| C
  R -->|accepted| E["Characters, scenes, motifs and props"]
  A -->|import complete script| E
  E --> FP["Structured single-frame plans with source anchors"]
  FP --> FC["Local validation and model-capacity compilation"]
  FC -->|one bounded correction| FP
  FC -->|validated| F["Reference images"]
  F -->|clear moderation rejection| FR["Bounded original-expression repair"]
  FR --> F
  F --> G{"Approve references"}
  G --> H["Episode storyboards"]
  Q --> H
  H --> S["Independent storyboard review and technical repair"]
  S --> A1["Generate only missing angles bound to shots"]
  A1 --> I{"Approve storyboard"}
  I --> J["Prompts and measured narration"]
  J --> P["Reference, sound, caption and continuity checks"]
  P -->|eligible| V["Reserve, submit and persist task IDs"]
  P -->|unresolved| W["Retain work and local repair directions"]
  V --> L["Poll, download and archive shots"]
  L --> M["FFmpeg fixed frames and sound composition"]
  J --> M
  M --> O["Episode MP4 and SRT"]
  O --> T["Sound/subtitle editing and optional sampled-frame review"]
```

## Structured reference-image contracts

Asset descriptions explain why an asset is needed; image plans explain what one current frame
shows. `Frame` in `app/domain/frame.py` separates subject, setting, single state, composition,
lighting, style, indispensable details and source evidence. Subject and setting anchors must
appear verbatim in both the stated source and their corresponding frame fields. Sources are
assets in the same project, the project brief and selected script. Scenes may cite their project's
characters and props; temporal labels in asset names need not be used as setting anchors.
Unrelated project examples never become image instructions.

`reference_prompt_service.py` owns batch planning, source validation and durable checkpoints.
The domain compiler assembles instructions within the selected image model's character limit,
without inventing story content or slicing sentence tails. Subject, setting, state, `must_keep`
and variant constraints remain complete. Insufficient mandatory capacity triggers bounded plan
revision; optional composition, lighting and style decoration is omitted as whole fields, with
omissions recorded. Explicit scale, spatial and art requirements belong in `must_keep`.

Primary references and variants reuse the same plan, with framing appropriate to characters,
scenes, themes and metaphors. Image moderation and rejected video-input repairs return the
same `Frame` and use the same compiler.
Both repair paths and initial planning normalize citation metadata locally: an exact quote
found in another source can have its source corrected; a mismatched long anchor may be
replaced only with a project entity name present verbatim in both the source and its frame field.
Setting candidates come from scene assets. Creative fields remain unchanged, and age or
facial attributes cannot substitute for entity names. Fabricated evidence and actual frame
conflicts still fail validation. Changes are recorded in `metadata_repairs`; received terminal
responses blocked by these metadata errors can be reused without another text-model request.
Before reserving an image fee, the service compares
the final prompt with its recorded contract. Old paid responses remain recoverable as
`legacy_expression/pending`; they do not claim validation under the new contract.

Original batch tasks, asset fingerprints and correction rounds are persisted in asset preparation.
Received responses can be parsed locally. Schema errors, missing anchors, explicit temporal
collages and mandatory capacity conflicts allow at most one consolidated correction.
Unknown POSTs are never eligible for automatic resubmission. Subset continuation recovers
the original batch before proceeding, without generating images outside the selected subset.
Each batch contains at most four assets and respects the text model's output allowance.
The output inventory explicitly lists asset IDs rather than inferring a count from script shots.
Valid plans are checkpointed individually; corrections target only unresolved assets.
Persistent inventory omissions in a received batch allow one split into single-asset tasks,
each with at most one correction. Legacy terminal batches retain their receipts, reuse valid
plans and recover through the same single-asset path. Persistent single-asset conflicts stop further requests.

Generation state remains separate from quality:

| State | What it establishes |
| --- | --- |
| `checks.status=validated / scope=text_contract` | Source anchors, explicit single-frame conflicts and compilation capacity were checked; actual pixels remain unverified |
| Image `submitting/generated/ready` | Unknown request, saved URL or available media file |
| `visual_review` | Actual-image checks when a vision model is configured; absent capability or uncertainty stays `pending` |
| Asset `approved` | User approval to use the image |

This structure reduces prompt contamination and information loss. It cannot guarantee that a
model executes every spatial instruction, nor can a still reference validate video motion or
final viewing quality. Actual-image review and user approval remain necessary. Code upgrades
do not automatically replace approved assets, downstream storyboard work or unknown requests.

This example validates and compiles locally without a paid model call:

```python
from app.domain.frame import Frame, compile_frame, frame_issues

source = "A mothership hovers above city rooftops with a cold white armor seam."
frame = Frame(
    asset_id="ship", subject="A hovering mothership", setting="Above city rooftops",
    state="The ship is stationary; rooftop pipes remain visible",
    subject_anchor={"source": "project", "quote": "mothership"},
    setting_anchor={"source": "project", "quote": "city rooftops"},
    must_keep=["Visible clearance above the rooftops", "Ship occupies the upper two thirds"],
    lighting="Cold white armor seam",
    evidence=[{"source": "project", "quote": "cold white armor seam"}],
)
assert not frame_issues(frame, {"project": source})
prompt, omitted = compile_frame(frame, 1000, variation="Low-angle view")
assert len(prompt) <= 1000
print(prompt)
```

Local integration check: `.venv/bin/python -m scripts.verify_frame_contract`.
It covers topic isolation, source anchors, bounded schema/intent correction, batch continuation,
unknown POST protection, variant reuse, request-contract equality and all configured image
character limits. Verification scripts remain local according to repository policy.

`production_stages.py` obtains the latest strategy note ordered by creation time/ID and injects it through `production.py`, up to 8,000 characters with a truncation marker. Save complete strategy versions so prior decisions are not lost. Services retrieve it; storage only queries. Note/template changes enter prompt fingerprints and cost estimation.

Three options differ in actions, emotional changes or revelations and initially include whole-series direction plus first-episode sample. `script_options/script_choice` hold selection; selected expansion uses existing acceptance. Until all episodes pass, `selected_script` remains empty and downstream episodes are not created. `script_draft` exposes current work; accepted episodes accumulate in candidates. Switching directions archives and restores their own checkpoints.

The options schema specifies one episode per candidate, numbered 1. Extra episodes can be
projected to each candidate's unique first episode only when all three candidates are structurally
complete and episode numbers are unique. Missing or duplicate content, unknown fields and
truncated responses remain invalid; recovery never invents or renumbers content.
Normalized full responses are archived as separate text-result records, linked from the active
cache. Options requests persist script checkpoints even without a dedicated text profile;
legacy ownership can be reconstructed from operation history. New scope guidance preserves
legacy task fingerprints, allowing received-result reuse without duplicate fees or unknown POSTs.

User revisions are managed by `script_revision_service.py`: candidate, feedback, episode scope, source snapshot, constraints and strategy are fixed at submission. Completed episodes accumulate in `script_draft.completed`. Only full accepted revisions atomically replace the candidate and append previous/revised history. Fixed identity can be deterministically restored for an unambiguous one-candidate/one-episode response; mismatched counts/numbers require bounded correction rather than guessed renumbering.

Shared directing and genre guides protect causal clarity, genre promises, natural action and first-view comprehension. Reviews keep current quotations, issue IDs, actual changed fields and regression evidence. Current acceptance behavior, including net improvement and rollback, is detailed in [creative quality](creative-quality.en.md) and [delivery quality](quality-delivery.en.md).

## Structured text and durable recovery

`TextProvider → validate_text_output → recovery` validates all production text. A single deterministic recovery can close complete containers, remove trailing commas, escape actual control characters and restore unambiguously misplaced peer list elements to their schema-declared parent. It preserves values/body and continues only when the complete original schema validates. Episode counts, references and durations still undergo business checks.

`finish_reason=length`, incomplete strings, missing/unknown fields and ambiguous structures are not invented or discarded. Failed responses remain `invalid` with usage and field/line evidence. Later rule fixes locally reparse cached responses without paid POST repetition.

Before schema parsing, a request-context receipt writer saves full text, usage and finish reason as `received`. Recovery reparses and idempotently settles it. Project in-memory revision advances only after transaction success, allowing a failed receipt save to retry persistence. Empty content after a complete HTTP response is a format failure, not an unknown submission.

Reading only HTTP 200 headers without full content cannot establish generation completion or charges. Keep `submitting`, schema and submission diagnostics; do not resend automatically. Input fingerprints protect pending patches from applying to changed storyboards. Unknown scope is conservatively protected; precise narration scopes can leave unrelated work eligible.

`recover_production_text` and explicit recovery UI archive only chosen `TextInputKeys` after possible-charge acknowledgment and queue recovery transactionally. Complete responses are applied locally. Generic retry does not clear every unknown text/image/speech/video operation.

Script generation/revision uses task-local reasoning and output allowances; independent reviews use bounded ordinary mode. Storyboard creation uses its own limit, default DeepSeek 32,768 tokens, with at most eight shots per batch. Truncation reuses only a complete contiguous shot prefix with required lines/states and full validation. If the first shot truncates, halve batches with separate cached requests; a truncated single shot stops. Old twenty-shot batch identities and unknown requests remain protected.

## Image generation and portrait recovery

References/variants run through `image_with_recovery → image → Provider.image`. `image_error.py` classifies exact supplier HTTP/error-code families, including policy suffixes, instead of mistaking clear rejection for unknown POST.

`image_recovery_service.py` preserves asset identity, narrative use and scene type while cached ImagePromptRepair proposes original trademark-free expression. At most two additional image attempts save original prompt, refusal and every round in `auto_repair`. Save the round/prompt before sending; returned URLs resume download only. Success waits for reference approval; persistent rejection retains other successful images.

Parallel image generation uses `MAX_INFLIGHT_IMAGES`, default three, range one to eight. Workers cover request and download; one state lock serializes reservations, submitting markers, revisions and checkpoints. Failure stops taking new images but waits for sent requests to save results. Cancellation waits for child tasks/persistence. Reference approval still precedes variants.

Rejected video inputs can reuse a verified same-project replacement when original fingerprint, reference position, provider model/account and availability match. New replacement generation is explicitly authorized, bounded and scoped. Seedance portrait repair preserves photographic style and uses proven same-account original Seedream 5.0 pro/flash provenance, not an inferred “animated” appearance. See [models](models.en.md) for provenance constraints.

## Agent framework and persistent streams

The engine retains factory configuration, skills/tools/middleware/sandbox/subagent extension, AgentRuntime/cache wrappers, dynamic specialists and async checkpoint injection. Current default experts are writer, visual director and postproduction. Default sandbox is restricted filesystem; Daytona/E2B/Volc use optional extensions. Checkpoints support memory/sqlite/custom; old LanceDB does not implement the current protocol.

SessionManager/MemoryManager retain async APIs, message identity and memory semantics, now through paginated SQL/body references. Protocol RUN/TEXT_MESSAGE/TOOL_CALL/STATE_SNAPSHOT events remain compatible. Logging, date/text/serialization utilities and installation entry purposes are reused.

One session lock prevents model changes/approval and chat racing; independent sessions run concurrently. StreamProcessor separates producer from subscribers. Event append and turn event_count use CAS in one transaction, then independent readers are notified. Cancelling a browser subscription does not cancel the producer.

```mermaid
sequenceDiagram
  participant UI as Studio
  participant Runtime as ChatRuntime
  participant Stream as StreamProcessor
  participant SQL as Repository
  UI->>Runtime: POST chat with RequestId
  Runtime->>Runtime: Start one agent producer
  Runtime->>Stream: Append event
  Stream->>SQL: Commit event and sequence
  Stream-->>UI: Event and next-index id
  Note over UI,Stream: Disconnect leaves producer running
  UI->>Runtime: Same identity and FromIndex
  Runtime->>Stream: Subscribe to persisted turn
  Stream->>SQL: Read remaining events
  Stream-->>UI: Replay and wait for new events
```

Events persist with their turn rather than a separate 300-second retention limit. Pages contain 128 events and terminal streams drain remaining pages. `chat_turns.message_id` uniquely maps the response; event IDs contain turn plus twelve-digit index. Snapshots obtain partial response text and cursor from one log view; browser recovery subscribes at `active_streams.message_id + next_index`.

Process restart preserves partial events and marks running turns interrupted with RUN_ERROR rather than replaying uncertain tools. One Agent service process owns runtime lifecycle. Redis loss does not remove replay. Full conversation-history views can still be large; no retention/archive policy or distributed runtime is implemented.

`CHAT_RECURSION_LIMIT` defaults to 1,000, range 60–1,000, and is explicitly passed to each stream call to avoid framework defaults. Graph steps include model/tool/middleware nodes, not just model calls. ChatStepBudgetMiddleware ends before another model call when RemainingSteps is at most twenty. Background submission is followed by at most one status query, then the chat turn ends while the studio independently refreshes production.

Confirmation buttons call session actions and save PRODUCTION_ACTION records, not synthetic user/assistant exchanges. `action_notice` provides brief feedback. Same RequestId reuses results and failures never report successful confirmation. Legacy recognizable confirmation pairs are folded only in the read view, preserving originals.

## Worker, transactions and progress

Projects separate root settings, components, attempts, ledger and jobs. Project-revision CAS protects grouped writes; manual changes conflict during execution. Artifact history stores an initial snapshot and later field/index deltas with base/project revision, without copying ledger entries repeatedly.

`MAX_INFLIGHT_PROJECTS` gives one Worker one to four project slots, default two. Same-project work is serialized by SQL claiming: SQLite BEGIN IMMEDIATE; MySQL project-row FOR UPDATE SKIP LOCKED with task rechecks. Slots exclude projects still executing or retrying final persistence. Expired work is recovered before new tasks for that project.

Each slot renews its own lease and saves/requeues independently. SQL faults make health unready; independent index/media loops continue. Project-level concurrency multiplies total provider activity; image/video limits remain per project. It does not reduce review quality or resend unknown calls.

UI progress reflects persisted checkpoint events and ready artifacts. A `task_id` means provider generation; a returned URL means download waiting; only saved clip.file counts as complete/playable. Percentages are completed items in the current selected stage, not provider internal progress or ETA. Unknown counts show steps rather than fabricated percentages.

Conversation snapshots refresh every three seconds. Streaming chat updates only the production snapshot without replacing partial response text. Wide screens split chat/production; at 1,180 px or below workspace switching preserves mounted state. The divider defaults to 45% conversation width, minimum chat 360 px/production 440 px, with browser-session persistence.

`Episode.storyboard_draft` exposes initial/revised readable drafts before review ends, but not formal completion/approval/video submission. Acceptance writes shots and clears the draft; failed review retains it and changed references invalidate it. Shot previews are explicitly labeled before final speech/subtitles/editing.

Task history separates old failures from current results. Public progress uses safe reasons; server diagnostics include actual provider codes and bounded redacted messages. ContextVar diagnostic identity prevents concurrent shot logs from mixing. Failed provider terminal statuses emit ERROR, not successful-return INFO.

## Paid calls and failure boundaries

```mermaid
sequenceDiagram
  participant Worker as Worker
  participant Service as ProductionService
  participant SQL as SQL
  participant Provider as Model provider
  Worker->>Service: Execute shot
  Service->>SQL: Reservation and submitting
  Service->>Provider: POST generation
  Provider-->>Service: task_id
  Service->>SQL: Save submitted and task_id
  Service->>Provider: Query original task
  Provider-->>Service: succeeded and media URL
  Service->>SQL: Save result URL
  Service->>Service: Download
  Service->>SQL: Save clip file
```

A crash before the POST result keeps submitting; link the provider task or explicitly authorize another paid attempt. Download failure queries the original task for a fresh URL rather than regenerating. Archived references are resigned before provider use; unarchived expired supplier image URLs still need an available source.

The Worker checks active cancellation every 0.5 seconds, interrupts waiting model operations and waits for synchronous persistence before releasing leases/slots. **Stop production** calls `/api/jobs/{id}/cancel` directly, independent of chat busy state. Queued work cancels immediately; running work reports stopping until cleanup. Cancellation CAS conflicts reread/write at most three times. Browser subscription cancellation is a separate operation.

Sent supplier requests can continue and incur charges; returned work is saved first. No provider remote-cancel API is called. Shutdown cancels FFmpeg processes and retains checkpoints. A file lock permits one Worker per data directory on macOS/Linux; adding Uvicorn workers is unsupported.

Scheduling faults retry with one-to-thirty-second backoff. Uncertain claim results are reread; completed business execution retries only final save. Health reflects Worker liveness and latest queue readiness, recovering automatically after storage returns.

## Model/preflight and delivery boundaries

One catalog provides ratio, duration, resolution, image profiles, references, audio and voices to UI/API/services. Persisted requests identify the selected model; resumed work refuses a changed actual model identifier. Explicit model choices are not silently replaced. GLM supports text-to-image; Seedream supports declared reference capabilities; MiniMax image uses its own subject protocol. MiniMax H3/H3 Max use v2 endpoints, not Seedance switches.

Preflight centralizes reference capacity/availability, exact dialogue, measured narration, caption timing and technical identity/execution/continuity. It runs before expensive new video operations and the final generation boundary rechecks fingerprints and reference URLs before saving reservation/submitting. Existing task queries/downloads continue independently.

Ordinary current production skips known-problem shots and continues eligible ones; unknown paid-text results retain protected scopes. Older strict batch validation paths may reject a batch before any POST. Each eligible target still requires all applicable checks; a completed text call is not acceptance.

Narration preparation first compresses clearly overlong text and then measures speech, reusing audio/receipts. Per-input new text repairs are bounded at two and do not reset on reentry. Compression retains one or two core messages and reserves timing margin; matching measured voice rate improves estimates, while actual measurement remains required. Slight overrun above 0.1 seconds can use at most 15% local atempo adjustment, retaining original audio and remeasuring.

`episode.preflight/shot.preflight` retain targets, measured voice, captions, references, blockers and validation limits. Fingerprints include approved content, assets, model and voice/audio. Same-content cache reuse still verifies real audio/reference availability. `cut` and `continue` have distinct continuity semantics; evidence adjudication cannot hide genuine constraints.

Final composition checks all clip/audio/caption lengths, fixes 24 fps frame counts and 48 kHz samples, concatenates PCM, encodes AAC once, applies boundary fades and normalizes loudness. Sound selection, caption coverage, room-tone repair and optional actual-frame review are described in [delivery quality](quality-delivery.en.md). Neither text acceptance nor mock completion establishes actual visual quality, intelligibility, lip synchronization or audience response.

## Verification entry points

```bash
.venv/bin/python -m scripts.verify_architecture
.venv/bin/python -m scripts.verify_text_response_recovery
.venv/bin/python -m scripts.verify_script_revision
.venv/bin/python -m scripts.verify_image_auto_recovery
.venv/bin/python -m scripts.verify_storyboard_truncation
.venv/bin/python -m scripts.verify_production_preflight
.venv/bin/python -m scripts.verify_message_resume
node scripts/verify_stream_client.mjs
npm --prefix frontend run check
```

These maintainer checks use isolated data and model substitutes where described. Their availability varies in public source packages. Runtime changes take effect after restarting the loaded backend process. See [deployment](deployment.en.md), [models](models.en.md), [storage](storage.en.md) and [API](api.en.md) for operational details.
