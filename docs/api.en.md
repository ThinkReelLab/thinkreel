# Production API

Business endpoints use **POST**. Except `/health`, paths begin with `/api`; tables below omit that prefix. Request fields use PascalCase and accept legacy snake_case. Domain responses and SSE keep their existing format. Framework pages, Swagger and OpenAPI use GET. Browse `/docs` for field descriptions and schemas.

With `API_TOKEN`, send `Authorization: Bearer TOKEN`. Job submissions and postprocessing require `Idempotency-Key`. Reuse the same key for transport replay; a changed request needs a new key.

## Project creation and production

```bash
curl --fail-with-body -sS http://127.0.0.1:8000/api/projects \
  -H 'Content-Type: application/json' \
  --data-binary @examples/brief.en.json
curl --fail-with-body -sS http://127.0.0.1:8000/api/projects/PROJECT_ID/jobs \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: script-v1' \
  -d '{"Stage":"script","EpisodeNumbers":[]}'
```

Use the returned project `id`. The API's default creative language is Chinese for compatibility; `examples/brief.en.json` explicitly selects English.

| Method and path | Purpose / request |
| --- | --- |
| `POST /models` | Available catalog, prices, credential presence and capabilities; never keys |
| `POST /projects` | Create from a brief |
| `POST /projects/list`, `/projects/{id}` | List projects / complete snapshot |
| `POST /projects/{id}/clone` | Copy production requirements into a new project |
| `POST /projects/{id}/next` | Next eligible stage or confirmation reason |
| `POST /projects/{id}/budget` | Deprecated compatibility `{"BudgetCny":200}`; no spending limit |
| `POST /projects/{id}/scripts` | Import and select a ScriptCandidate |
| `POST /projects/{id}/scripts/select` | `{"CandidateId":"candidate-id"}` |
| `POST /projects/{id}/scripts/revise` | Background candidate revision; requires idempotency key |
| `POST /projects/{id}/assets/{asset_id}/reference` | Import `{"Url":"https://example.com/reference.png"}` |
| `POST /projects/{id}/assets/{asset_id}/decision` | `{"Approved":true,"Feedback":""}`; supports local description revision |
| `POST /projects/{id}/episodes/{number}/storyboard` | `{"Shots":[...]}`; changes require approval again |
| `POST /projects/{id}/episodes/{number}/decision` | Approve/reject storyboard |
| `POST /projects/{id}/episodes/{number}/shots/{shot_id}/narration` | `{"Narration":"Shortened narration"}`; invalidates local speech/export, preserves video |
| `POST /projects/{id}/jobs` | `{"Stage":"video","EpisodeNumbers":[1,2]}` |
| `POST /projects/{id}/jobs/list`, `/jobs/{job_id}` | Status, events, errors and outputs |
| `POST /jobs/{job_id}/cancel` | Request local task cancellation |
| `POST /jobs/{job_id}/retry` | `{"AllowPaidRetry":false}` defaults to known-breakpoint reuse |
| `POST /projects/{id}/recover-video` | Link an unknown submission to a supplier task ID |
| `POST /projects/{id}/episodes/{number}/shots/{shot_id}/check` | Query existing task; optional `TaskId` links an unknown submission |
| `POST /projects/{id}/episodes/{number}/shots/{shot_id}/generate` | Queue one shot; requires idempotency key; reuse completed/submitted work |
| `POST /projects/{id}/episodes/{number}/shots/{shot_id}/retry` | Query before paid retry; requires `AllowPaidRetry:true` and idempotency key |
| `POST /projects/{id}/postprocess` | Background local media processing, HTTP 202 |
| `POST /files` | Multipart `File` upload |
| `POST /files/{filename}` | Download binary |
| `POST /files/{filename}/resolve` | Authenticated preview URL, expiry and MIME; restore missing copy |
| `POST /projects/{id}/artifacts` | Initial snapshot and immutable revision deltas |
| `POST /projects/{id}/notes`, `/notes/list` | Store/read strategy, prompt_review, quality, publishing or analytics notes |

`stage` accepts `auto/script/discover/references/variants/storyboard/prompts/video/voice/edit/optimize`. `auto` proceeds to the next confirmation or completed film. Script/discovery/reference/variant stages apply to the entire series and cannot restrict episodes. Omitted episode numbers process all episodes in the selected script. Postprocess has its own endpoint.

`production_estimate.total_cny` is submitted costs plus remaining work; `committed_cny` is submitted cost, and `remaining_cny/remaining_by_kind` estimate image/video/speech/text work. `partial=true` means unknown counts/prices, shown with `≥` rather than `≈`. Assumptions identify duration-based narration estimates and conservative text allowances. Historical BudgetCny does not limit submission or drive the estimate.

The chain is brief/assets/shots → catalog selection and pricing → committed plus remaining work → conversation snapshot → estimate display. Extra revisions and retries add cost; the supplier bill remains authoritative.

## Approval and readable drafts

Batch reference approval is a session action:

```json
{"Action":"assets_confirm","AssetIds":["character-1","scene-1"],"RequestId":"approve-references-v1"}
```

`AssetIds` must contain 1–100 distinct current-project IDs with generated/imported references. Validate the whole batch before one save; there is no partial approval. Already approved assets are skipped. Replaying RequestId reuses the result. Running projects or projects already in audiovisual production cannot approve assets. Approval itself submits no paid job.

Session actions also support:

```json
{"Action":"script","TargetId":"candidate-id","RequestId":"select-v1"}
```

Use `Action=asset/storyboard` for references/storyboards; storyboard TargetId is the episode number as a string. `{"Action":"continue","EpisodeNumbers":[1],"RequestId":"continue-e1"}` continues the selected episodes.

Initial script options provide three directions; only the selected one receives full expansion and independent acceptance. `script_draft` records job, episode, round and readable candidates. Drafts are not selectable; formal candidates require completed acceptance and contiguous episode numbers. Failed/cancelled work retains readable drafts.

User revisions target a candidate and optional episodes:

```bash
curl -X POST "$BASE/api/projects/$PROJECT/scripts/revise" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: revise-script-v1' \
  -d '{"CandidateId":"candidate-id","Feedback":"Add interaction and make the ending answer the opening.","EpisodeNumbers":[1]}'
```

Omitted/empty EpisodeNumbers revises the whole candidate. The chat equivalent uses `Action=script`, `Approved:false`, Feedback and TargetId; the agent uses `revise_script`. `script_draft` adds `operation="revise"`, candidate, feedback and completed-episode checkpoints. `script_revisions` stores previous/revised complete versions. The original remains until the entire revision is accepted and atomically replaced; the user still selects the result.

Quality notes store `scope/passed/mock/issues`; issue fields include severity, location, evidence and fix, with `category=editorial/timing/identity/execution/continuity`. Initial `assessments` cover audience appeal, watchability and craft without invented audience scores. Actual changes and unresolved reasons are recorded. Scripts use up to three revision-and-review rounds; technical storyboard work has its own bounded repair policy. See [delivery quality](quality-delivery.en.md) for acceptance and issue-closing evidence.

## Audio plans, technical checks and continuity

`narration_timing` exposes conservative estimates, risks and original revision text. `voice.seconds/duration_status` expose measured duration. Estimates do not prevent saving/review; unresolved measured overrun pauses export. Saving identical narration does not invalidate outputs, and unknown speech submissions must be verified before changing them.

`brief.native_audio` controls native dialogue, `brief.voiceover` independent narration; they are mutually exclusive. `brief.delivery.ambient_audio` independently requests environment sound and defaults true. Supported Seedance requests set `generate_audio=true` for dialogue or ambience; a no-dialogue sound contract forbids extra voices. Unsupported models retain their protocol and need postproduction ambience.

```bash
curl -X POST "$BASE/api/sessions/$SESSION/models" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"Model":"deepseek","ModelOverrides":{"video":"seedance-pro"},"Delivery":{"subtitles":"none","ambient_audio":true}}'
```

Changing ambience prepares only unsubmitted requests; existing tasks, clips and ledger remain. Downloaded `clip.has_audio` and `audio_warning` report actual audio presence without automatically paying for regeneration. Ordinary export can fill measured long unrequested near-silence with generic room tone, not specified effects or missing dialogue.

Technical checks are shared by storyboard delivery, confirmation, prompts, batch/single-shot generation and confirmed-failure retries. They inspect actual references, model capacity, sound plan, timing and continuity, prepare measured narration early and locally repair deterministic metadata/timeline errors. Eligible shots continue while known-problem shots wait; new unknown paid-text submissions pause affected new submissions.

`start_state/end_state` capture visual state; `continuity=cut` permits intentional changes of framing and omitted intermediate action. A cut conflict requires `cut_conflict` with current earlier end-state and later start-state quotations. `continue` is same-camera action continuation; first-frame models wait for and use the previous actual final frame.

`speech_plan` stores exact lines, speakers, windows and source. Native speech is only estimated before generation; actual content/timing is checked after generation. Manual/native calibrated captions use `clip.subtitle_cues=[{"start":0.25,"end":2.0,"text":"Calibrated dialogue"}]`. Recognition does not establish speaker identity or lip synchronization. `dialogue_check`, `quality_status/quality_issues`, `timeline/audio_source/subtitle_granularity` distinguish preview and measured delivery.

## Per-shot recovery and references

Known provider failures retain internal supplier codes/reasons. A MiniMax `1008 / insufficient balance` means the provider account needs funds; a project estimate does not recharge it. For older MiniMax records, `PYTHONPATH=. .venv/bin/python scripts/inspect_video_failure.py TASK_ID` queries read-only without submitting or changing a project.

```json
{"EpisodeNumber":1,"ShotId":"shot-id","TaskId":"supplier-task-id"}
```

Link only a `submitting` shot through recover-video or the check endpoint. With active background work, checks queue a one-time query through the same Worker rather than permanently occupying it. Generate always queues the target shot and reuses existing work.

Retry queues with `previous_remote`, then the Worker queries: running means wait, success means download, confirmed failed/cancelled/expired means reset the target attempt transactionally and regenerate. Unclear query, missing ID or changed task cannot silently resubmit. `retry_outcome` records running/completed/regenerating/regenerated/unconfirmed/changed for later inspection.

```bash
curl -X POST "$BASE/api/projects/$PROJECT/episodes/1/shots/$SHOT/check" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"TaskId":null}'
curl -X POST "$BASE/api/projects/$PROJECT/episodes/1/shots/$SHOT/generate" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Idempotency-Key: shot-generate-001'
curl -X POST "$BASE/api/projects/$PROJECT/episodes/1/shots/$SHOT/retry" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: shot-retry-001' -d '{"AllowPaidRetry":true}'
```

For an unknown submission without an ID, explicitly accepting unconfirmed resubmission requires both `AllowPaidRetry:true` and `AllowUnconfirmedRetry:true`. Ordinary retry authorization alone does not clear an unknown request. Images/text/speech also retain unknown submissions until verification or explicit retry.

Supplier-located rejected video inputs use internal `input_image_rejected` records with asset/variant/fingerprint, not signed URLs. Without a returned image position, the system lists inputs for inspection rather than guessing. Import changes only the target shot's replacement reference, not shared assets, storyboard, narration or historical video:

```bash
curl -X POST "$BASE/api/projects/$PROJECT/episodes/1/shots/$SHOT/reference" \
  -H 'Content-Type: application/json' \
  -d '{"Url":"https://example.org/original-character.png","ReferenceKey":"CHARACTER_ID:variant:1"}'
curl -X POST "$BASE/api/projects/$PROJECT/episodes/1/shots/$SHOT/optimize-reference" \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: optimize-shot-v1' \
  -d '{"AllowPaidRetry":true,"ResumeVideo":true}'
```

Use real response `ReferenceKey` values. `ResumeVideo:false` produces replacement images only; `ReferenceKey` targets one input. `RestoreStyle:true` restores project style while retaining `previous_image`. Seedance portrait recovery can use same-account original Seedream 5.0 Flash **or Pro**; Pro is not mandatory. Endpoint `display_version` must match its true binding.

`asset://asset-…` is supported for current-account Seedance portrait assets and passed unchanged; the system does not fabricate authorization. Replacement generation is bounded, preserves results and does not guarantee moderation acceptance. `RepairRejectedReferences:true` on auto/video/optimize stages or `AllowPaidRetry:true` session actions authorizes new replacement generation; verified replacements can be reused without that additional call.

```bash
python -m scripts.repair_video_rejections PROJECT_ID
# Apply only while no project task is running; stores an original local snapshot.
python -m scripts.repair_video_rejections PROJECT_ID --apply
```

This local diagnostic repair defaults to preview and submits no model request.

## Video remakes

Remaking a saved clip/episode creates an independent video version, inheriting approved script/storyboard/references and valid narration. Only target clips regenerate; complete episodes compose automatically. The original work/ledger remains accessible through conversation projects; the new ledger records new costs.

```bash
curl -X POST "$BASE/api/sessions/$SESSION/actions" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"Action":"video_remake","TargetId":"saved-shot-id","EpisodeNumbers":[1],"VideoModelId":"seedance-pro","VideoResolution":"720p","VideoAmbientAudio":true,"AllowPaidRetry":true,"RequestId":"remake-clip-v1"}'
```

Leaving both `TargetId` and `VideoShotIds` empty remakes all clips in `EpisodeNumbers`; all targeted clips must be saved. Save model selection through `/sessions/{id}/models` first; remake parameters must match it. The source needs no queued/running task or unverified request, and the new model must support existing specs. Omitted VideoAmbientAudio inherits the source; explicit true requires native-audio support, false disables ambience demand but does not disable required native dialogue. Repeated RequestId creates no duplicate version/task. Local recomposition uses `Action=export` and does not regenerate video.

To revise a set of shots in one episode, choose **Revise multiple shots** from Video Clips. Select two or more saved shots, enter shared direction, and optionally add notes to individual shots. The API uses the same `video_remake` action:

```bash
curl -X POST "$BASE/api/sessions/$SESSION/actions" \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"Action":"video_remake","EpisodeNumbers":[1],"VideoShotIds":["shot-1","shot-3"],"Feedback":"Compress time and make each stage of the transformation visible.","VideoShotNotes":{"shot-3":"Hold the final form for two seconds."},"VideoModelId":"seedance-pro","VideoResolution":"720p","AllowPaidRetry":true,"RequestId":"revise-shots-1-3"}'
```

`VideoShotIds` accepts saved shots from the specified episode and cannot be combined with `TargetId`. Compare each candidate with its original. Once all candidates are saved, adopt the batch with `Action=video_revision_adopt` and the generation job ID as `TargetId`. Adoption starts episode export if the remaining clips are already saved.

## Editing episode sound and subtitles

`POST /projects/{id}/episodes/{number}/editing` requires Idempotency-Key and returns HTTP 202. Poll `/jobs/{id}`; successful `output` contains the new film. Failure preserves old output and saved editing settings.

```json
{
  "SourceAudio":"existing",
  "SourceVolume":1,
  "Tracks":[{
    "File":"uploaded-audio.wav","Name":"Room tone",
    "Volume":0.2,"Start":2,"End":10,"Offset":0,"Loop":true,"Fade":0.3
  }],
  "Subtitles":"custom",
  "Bilingual":true,
  "Cues":[{"Start":2,"End":5,"Text":"有东西在上升\nSomething is rising."}]
}
```

Upload audio through multipart File first. SourceAudio `existing` retains current shot audio/narration; `original` takes only source clips; `mute` silences the base but plays added tracks. Volume is linear, 1=100%, maximum 2. Track Start/End are episode times; Offset is within the audio file. Short tracks play once unless Loop is true. Fade is per-end seconds; at most sixteen tracks.

Custom/SRT captions must be ordered, nonoverlapping and within actual duration. `none` removes postproduction captions. Bilingual text shares windows, Chinese on the first line and English thereafter; this save operation does not translate.

Editing uses local FFmpeg only and rebuilds from original shots to avoid repeated mixing/burning. Text already generated into video pixels cannot be removed as a subtitle layer. New settings/output are saved in `postproduction/output`, old versions in `output_history`; export reuses saved settings.

The editor's generation option first creates an auditionable draft:

```json
{
  "Requirements":"Write brief English narration with pauses and bilingual subtitles.",
  "Target":"both",
  "TextModel":"deepseek",
  "SpeechModel":"minimax-speech-hd",
  "VoiceId":"Chinese (Mandarin)_Reliable_Executive",
  "Bilingual":true
}
```

Send it to `POST /projects/{id}/episodes/{number}/editing/generate` with Idempotency-Key. Choose actual available model/voice values from `/models`; the example voice is not a language-quality recommendation. Target is voice/subtitles/both; subtitle-only needs no speech model/voice. Job output contains tracks/cues/target/bilingual/plan.

This generation uses selected paid text/speech models and existing visual descriptions, not recognition of source audio. Music/environment generation models are not integrated; upload those tracks. Speech uses measured duration, up to 15% speed adjustment and one compression/new-speech attempt for larger overruns; no-progress or persistent overrun retains the draft and stops. Audition before saving; optional GenerationJobId distinguishes saved settings from unsaved generated drafts. Identical requests reuse results and unknown submissions do not repeat.

## Chat, sessions and SSE

Chat accepts Message/RequestId/Model/ModelOverrides, attachments and production settings. `Language` controls conversation replies; `ContentLanguage` fixes a new project's creative language. Ratio/resolution/duration and native/narration scheme are fixed for an existing project, while Delivery subtitles can change and invalidate episode exports only. See [language settings](i18n.en.md).

| POST path | Purpose |
| --- | --- |
| `/skills` | Factory-loadable production skills |
| `/sessions`, `/sessions/list`, `/sessions/{id}` | Create, list and recover conversation/project state |
| `/sessions/{id}/update` | Name/Pinned; conflict while responding |
| `/sessions/{id}/models` | Save explicit model/preferences and current-project model selection; conflict during response or production |
| `/sessions/{id}/delete` | Delete conversation messages/events/usage; preserve projects/media/preferences |
| `/sessions/{id}/chat` | Start/replay an SSE response |
| `/sessions/{id}/chat/resume` | Resume by MessageId or compatible RequestId and FromIndex |
| `/sessions/{id}/chat/status` | Response status, total_results and next_index |
| `/sessions/{id}/actions` | Approvals/continuation; saved activity and action_notice, not synthetic chat messages |

```bash
SESSION_ID=$(curl -sS http://127.0.0.1:8000/api/sessions \
  -H 'Content-Type: application/json' -d '{"Model":"deepseek"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -N "http://127.0.0.1:8000/api/sessions/$SESSION_ID/chat" \
  -H 'Content-Type: application/json' \
  -d '{"Message":"Create a short film about returning home on a rainy night.","Language":"en","ContentLanguage":"en","Model":"deepseek","RequestId":"demo-first"}'
```

Same RequestId and content replays persisted events without tools/model repetition; changed content gives 409. Text-model switching uses the same graph thread. `MessageId`, if supplied, is 1–64 letters/digits/underscores/hyphens; otherwise generated. It is fixed for that RequestId, unique across sessions and shared by SSE/history.

SSE retains `type/threadId/runId/timestamp`. Main events are RUN_STARTED, TOOL_CALL_START, TOOL_CALL_RESULT, TEXT_MESSAGE_CONTENT with delta, STATE_SNAPSHOT, RUN_FINISHED and RUN_ERROR. Errors after HTTP 200 use RUN_ERROR.

`eventIndex` starts at zero; SSE `id` is the **next** index. After eventIndex 2/id 3, resume from 3:

```bash
curl -N "http://127.0.0.1:8000/api/sessions/$SESSION_ID/chat/resume" \
  -H 'Content-Type: application/json' \
  -d '{"RequestId":"demo-first","FromIndex":3}'
```

Original chat also accepts FromIndex or Last-Event-ID, with header precedence, and unchanged original fields. Resume needs only identity/cursor. Running subscribers receive independent streams and fifteen-second heartbeats. Missing requests give 404; negative cursor 422; cursor beyond stored events 400. Terminal end-cursor returns an empty stream. Redis expiry does not remove SQL replay.

Conversation snapshots include `active_streams` with message_id/user_message_id/request_id/status/next_index and response text from the same event snapshot. Display that text and subscribe at next_index rather than appending a from-zero replay. Only one response runs per session; different sessions are independent. Browser switching cancels subscriptions, not background producers.

React retries disconnect/45 seconds without data at most five times with 0.5/1/2/4/8-second backoff; 4xx stops. An empty completed stream is confirmed by status. Process restart preserves events, adds interruption RUN_ERROR and does not replay uncertain tools. One Agent service process owns the lifecycle.

Session rename/pinning merge by revision so delayed polls cannot overwrite saved state. Deletion is locked against turn registration; checkpoint/cache cleanup failure retains the session with 409. Completed subscriptions end normally after deletion. Sharing previews/exports content, not a hosted public conversation. Deleting a responding session conflicts rather than stopping production.

An explicit new subject uses `create_project(switch_project=True)`: after validation it cancels old queued/running work, retains old projects/ledger/history, links the new project and submits its script. Changed complete strategy similarly creates a new version on script/auto submission; unchanged complete script returns already_complete without an empty job. Tools emit fresh STATE_SNAPSHOT and the client rejects stale association/revision responses.

Asset edit actions can supply VisualPrompt/Invariants/Feedback, invalidating only that asset and related storyboard preparation before audiovisual production. Import uses Action=asset_import and ReferenceUrl and generates no image. Unknown original requests need verification/AllowPaidRetry before replacing their breakpoints; submitted-video projects need cloning for shared-asset changes.

## Local media operations and diagnostics

```json
{"Operation":"subtitles","InputFile":"uploaded-video.mp4","Cues":[{"Start":0,"End":2.5,"Text":"The light shows the way home."}],"Burn":false}
```

Burn=false creates SRT; true burns captions with libass/fonts. `mix_audio` accepts InputFile/AudioFile/Volume, loops short background music and needs an input audio stream. Exported silent films have a silent track. `extract_audio/normalize_audio` return WAV; normalization uses loudnorm.

Uploads accept MP4/MOV/WAV/MP3/M4A/PNG/JPG/WEBP/SRT/TXT/MD up to 500 MB. File IDs are generated relative paths. Text attachments can be read by the agent; media is not automatically understood by a text-only model. Remote providers need accessible HTTPS references; object storage can reissue them.

Resolve returns file/url/expires_at/mime. Signed GET/HEAD supports Range and requires no Bearer in the URL. Persist the filename and resolve again after expiry/restart.

```bash
curl -sS -X POST "$BASE/api/projects/$PROJECT/artifacts"
curl -sS -X POST "$BASE/api/files" -F 'File=@examples/brief.en.json;filename=brief.txt'
curl -sS -X POST "$BASE/api/files/FILE_ID.mp4" -o output.mp4
curl -sS "$BASE/api/projects/$PROJECT/notes" \
  -H 'Content-Type: application/json' \
  -d '{"Kind":"quality","Content":"Structure checked; visuals and listening still pending."}'
```

Artifact deltas use field/array-index paths in `content.changes` and deletion paths in `content.removed`, applied by ascending project_revision. Current detail is the authoritative assembled snapshot.

HTTP 400 indicates dependencies/specification, 401 credentials, 404 absence, 409 active work/idempotency/version conflict, 422 invalid structure. Public errors include safe detail and `error_id`, with X-Request-Id for correlation. Project/job/history/SSE projections remove internal provider codes, stacks, raw tool messages and text caches while retaining recovery state internally.

Logs are `DATA_DIR/logs/app.log`, overridden by LOG_FILE. Match error_id or job/project/stage; model diagnostics retain address host/path, version, status, bounded supplier codes and source location without credentials, signed URLs, prompts or complete responses.

`POST /health` is unauthenticated. A live Worker with a successful queue check returns 200, `status=ok/worker=single/worker_ready=true`. Startup, storage backoff or stopped Worker returns 503/unavailable/false with exception type only. Successful storage recovery restores readiness.
