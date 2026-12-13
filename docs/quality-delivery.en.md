# Quality review and film delivery

Creative conversations and production projects share **Optimize and continue**. Checks produce actionable directions; ordinary batch generation skips affected shots while eligible shots continue. Existing provider tasks are queried under their original identities.

```mermaid
flowchart LR
  A["Script and storyboard"] --> T["Local timeline recovery"]
  T --> B["Independent script review"]
  B --> E["Complete missing evidence within shared allowance"]
  E --> P["Repair verified defects and linked fields"]
  P --> S["Independent review and full read-through"]
  S -->|accepted| C["Measured narration and references"]
  S -->|unresolved or unknown| W["Readable draft with reasons"]
  C --> D["Generate eligible shots"]
  D --> N["Check actual dialogue and narration"]
  N --> G["One audio source per shot; fixed frames and samples"]
  G --> H["PCM concatenation and one AAC encode"]
  H --> I["Measured speech boundaries and shared subtitles"]
  I --> V["Optional actual-frame visual review"]
  V --> R["Delivery status and items requiring viewing"]
```

## Script acceptance and effective revisions

One ordinary text request creates three directions, each with a whole-series trajectory and representative first-episode scene. After selection, only that direction is expanded and reviewed episode by episode. Other directions do not consume formal revision work. Before acceptance there are no formal downstream episodes or asset tasks. Switching back restores that direction's accepted episodes, draft and request state. Historical complete candidates and imported scripts retain their original entry paths.

Each episode permits initial review plus at most three revision-and-review rounds. Stop early when accepted. New tasks share **one additional call** among missing-evidence completion, unreadable/truncated review recovery and checking a retained draft. That allowance is shared rather than added separately for each recovery type. Older tasks replay their submitted identities to reuse paid results.

Initial review examines genre, watchability and production constraints. Follow-up reviews check changed fields, unresolved issues, regressions and serious new defects across the complete candidate. They do not repeatedly generate the initial three-dimensional aesthetic assessment. Generation and substantive revisions keep their script reasoning configuration; review uses ordinary mode: 12,288 tokens initially, 8,192 after changes and 16,384 for received invalid or truncated responses. Many directions expand this to `max(base, 4096 + directions × 320)`, capped by the model's configured output allowance.

Evidence completion checks only the indicated candidate and episode. Local execution questions receive the relevant shots and neighbors; motivation and payoff questions retain sufficient story context. It cannot introduce unrelated issues or overturn other verified conclusions. Unanswered, contradictory or invalidly quoted entries remain pending and are not sent to the author as verified defects.

Quotations may differ in whitespace and use ellipses, but every fragment must occur verbatim, in order, in the same current field of the corresponding candidate. Old text, another candidate's wording and a bare “resolved” do not close an issue. Multiple substantial quoted fragments must all match. Contradictory resolved/unresolved judgments and serious findings supported only by old text are isolated while verified defects continue through repair.

Stable issue IDs merge the same underlying defect within a candidate and episode despite wording or timing changes. Different causes at one location remain separate. Existing directions close known issues; the new-issues list reports newly discovered defects. Changed fields and completed calls are attempts, not proof of resolution.

The first revision consolidates verified defects. Patches may change only located shots, quotation-anchored text and explicitly linked fields. A transition problem in shots 2–3 of episode 1 does not authorize rewriting shot 4, episode 2 or another candidate. An action affecting the synopsis or opening should identify those linked fields so they change together.

New tasks adopt a revision only when current evidence shows a net reduction in unresolved serious issues and no new or upgraded blockers. Missing conclusions still count as unresolved. Without proven improvement, restore the last independently reviewed draft and stop rewriting. Record actual changes, verified counts and the reason for rejection. A rollback can reuse conclusions only for unchanged complete candidate content; other findings become historical pending opinions rather than proven regressions.

An unchanged candidate can retain content-bound issue-closing evidence while another candidate is repaired, though the full review still checks for new problems. Changed requirements, changed candidate content or new current evidence invalidate the relevant conclusions. Returning to an already reviewed complete version stops repeated revisions and reviews.

Specific evidence-based safeguards prevent false blocks: an intentional cut at a consistent spatial anchor does not require a filmed entrance; disjoint action and display windows are not charged twice; foreground occlusion at unchanged height is not automatically camera descent. An emotional title alone does not create a literal plot requirement. Real spatial jumps, missing key actions, supplier limits and explicit user requirements still need correction.

Before first-episode confirmation, automatic repair may synchronize direction, synopsis and opening with the corrected body. IDs, titles, fixed user requirements and user revision scope remain protected. Confirmed candidates and later episodes retain their direction. Recovery seeds are deep copies; damaged historical seeds are rebuilt from the earliest immutable revision records.

No actual change means no repeated full review. Unknown submissions are never automatically resent. Unaccepted drafts are readable but are not released as complete candidates; a user revision keeps the original candidate available. Continuing starts from saved content and rechecks resolved items, while reentry into the same task reuses its fixed starting point and paid cache.

If a synchronous review times out without a complete response, **Script review recovery** requires explicit acknowledgment of possible additional charges. Only the selected request is archived; acceptance restarts from the last valid revision with other caches and ledger entries preserved. A received full response is locally parsed and applied instead. A provider's inaccessible timed-out result cannot be guaranteed recoverable or confirmed free.

| Stage | Continue or retain for handling |
| --- | --- |
| Script | Repair verified defects and release only with current independent acceptance evidence |
| References | Reuse completed images; adapt only clearly rejected assets within bounded attempts |
| Storyboard and audio | Confirm applied repairs with current preflight and measured audio; completed shots are protected |
| Video | Query original task IDs; after three unrecognized query statuses pause that shot, allowing other work |
| Editing | Preserve exports; optional sampled-frame review failure does not require regenerating completed video |

```bash
.venv/bin/python -m scripts.verify_script_current_evidence
.venv/bin/python -m scripts.verify_script_review_profiles
.venv/bin/python -m scripts.verify_script_selection_flow
.venv/bin/python -m scripts.verify_script_timeline_recovery
```

These offline responses, HTTP substitutes and temporary databases check evidence, rollback, request parameters and isolation. They do not establish real-provider latency or creative quality.

## Audible narration, subtitle coverage and visual review

Production investigation on 2026-12-02 found that dedicated captions could exclude narration captions, and lowering original sound to a fixed 35% did not make weak narration reliably audible. An audio stream's presence is insufficient proof of intelligible delivery.

Composition measures average and peak levels within actual speech windows. Narration targets −20 dB average, with gain capped at +18 dB and peaks at −3 dB. Background drops to at most 35% during narration and is further controlled to place narration 10 dB above measured background, followed by episode loudness normalization. This is signal-level control, not a listener comprehension score; it cannot separate weak dialogue already mixed into native sound. Shots without narration retain source sound; explicit silence remains silent.

Location/theme captions, native dialogue captions and measured narration captions share one timeline. Overlaps retain both contents, bilingual text is merged by language and identical text is deduplicated. Encoding checks subtitle coverage over measured narration windows. Translation includes both dedicated and narration captions. Native speech without usable recognition remains a review preview.

`quality_status=ready` means no registered delivery issue, not artistic approval. `delivery_checks.visual_review` and `visual_review` record actual image review separately:

| Status | Meaning |
| --- | --- |
| `pending` | Vision is unconfigured, mode is offline, a call failed or judgment is uncertain; playback and downloads remain available |
| `sampled` | Listed sampled images show no clear defect; the complete film has not been watched |
| `review` | Sampled images show a specific defect, with retained preview and local evidence |

The currently selected text model may inspect generated references and variants only when its endpoint has verified Chat Completions `image_url` support and explicitly sets `supports_vision: true`. The default catalog does not declare vision support; names are not used to infer it. Enabling it adds real text-model costs and requires SQL catalog synchronization when applicable.

Ordinary composition samples at most twelve frames, covering the opening and ending and distributing the rest across the film. Selected shots are sampled at 15% and 85%; some shots with distinct planned start and end states also get a 50% sample to check visible changes and framing. Records retain actual timestamps, model version and per-image evidence. Samples can reveal visible anatomy, props, identity and state contradictions; they cannot establish continuous movement, lip synchronization, sound or the film's complete emotional rhythm. User-edited exports add no model call and wait for viewing confirmation.

Review fingerprints contain file SHA-256 values, sample range, creative plan and model specification. Same-content recovery reuses responses and the existing ledger; unknown POST protection remains in force. Failures do not automatically regenerate or discard media.

Recomposition can apply audio and subtitle improvements to existing valid clips and narration. Incorrect generated pixels require local asset/storyboard changes and a remake. Explicit optimization can still shorten independent postproduction narration on completed video; native dialogue and user-edited tracks remain protected. Old playable exports are retained pending recomposition.

```bash
.venv/bin/python -m scripts.verify_media_delivery
.venv/bin/python -m scripts.verify_visual_delivery
```

## Storyboard timing and response recovery

Generation, structure correction, sound repair, model adaptation and creative storyboard revisions share complete-response recovery. All times are **shot-local seconds**. In the fourth ten-second shot, episode seconds 36–38 become shot seconds 6–8. Recovery uses requested shot order and fixed durations, synchronizing narration start, dialogue, sound beats and captions while preserving words and speakers.

A single postproduction speech window ends at the shot's reserved upper bound; actual audible end is measured later. Native dialogue windows retain their values. Complete responses are locally recovered first, retaining raw text, parsed results, usage and costs for reuse. Ambiguous results allow at most two format-correction rounds with stable caches. Truncation follows valid shot-prefix reuse and smaller batches. Mixed local/absolute time, out-of-range values and already produced/measured timelines are not guessed or silently relaxed.

```bash
.venv/bin/python -m scripts.verify_storyboard_timing
.venv/bin/python -m scripts.verify_storyboard_truncation
```

## Narration overruns and rejected references

Overruns solvable with at most 15% acceleration use local speed adjustment. Larger overruns show the shot, measured duration and repair direction. Optimization allows at most two local line revisions and new speech generation, storing original narration/audio and round status without regenerating completed video. Native `speech_plan` text is fixed: change its windows or shot arrangement and review again instead of automatically rewriting native lines.

```bash
curl -X POST http://127.0.0.1:8000/api/sessions/SESSION_ID/actions \
  -H "Authorization: Bearer $THINKREEL_TOKEN" -H 'Content-Type: application/json' \
  -d '{"Action":"optimize","EpisodeNumbers":[2],"AllowPaidRetry":true,"RequestId":"optimize-e2-v1"}'
```

Repeated `RequestId` values reuse the task. Project-stage submission uses `{"Stage":"optimize","EpisodeNumbers":[2]}` with `Idempotency-Key`.

Continuation may generate replacement references when explicitly authorized by session `AllowPaidRetry:true` or project-stage `RepairRejectedReferences:true`. First reuse verified replacements. Otherwise replace only supplier-located rejected positions, with at most two positions starting automatic replacement in one task. Repeated clicks do not repeatedly generate for the same shot, model and position.

Reference preparation occurs before bounded parallel generation controlled by `max_inflight_images`. Existing images and downloaded results are reused; already sent parallel requests still save results after another request fails. Progress separates image queueing, saved references, preflight, provider generation and downloads.

A replacement used successfully in another shot is reusable only when asset position, original-image fingerprint, video model, account and current availability match. Original assets and completed clips remain intact. Unlocated rejection, another rejection or unknown result retains work and specific guidance.

Known balance, authentication, rate-limit and connection failures produce specific recovery reasons. Existing task IDs are queried before retry. A missing ID with unknown submission requires either linking the provider task or **both** `AllowPaidRetry:true` and `AllowUnconfirmedRetry:true`; ordinary paid-retry acknowledgment does not clear unknown submissions.

## Sound, subtitles and composition

Postproduction uses the selected narration. Source sound is retained when requested and reduced under speech. Shots without narration use `original`; shots without a usable source use `silence`. Native mixed tracks cannot reliably separate environment and voices. An episode requesting narration without narration text or captions is flagged for improvement.

With `delivery.ambient_audio` enabled, ordinary export measures the mix. Intervals at least four seconds below −55 dBFS receive low-level room tone after excluding explicit `audio_source=silence` shots. The repair is remeasured and saved in `ambient_repair.ranges`. Failed verification retains the original mix and identified intervals. Short pauses, disabled ambient sound and manually edited tracks retain their settings. Generic room tone does not simulate specified action sounds or replace missing dialogue.

Each shot becomes 24 fps, 48 kHz stereo with reset timestamps and fixed frame/sample counts. Video shortfall up to 0.15 seconds uses the last frame; greater shortfall stops export. PCM tracks are concatenated before one AAC encode to avoid accumulated per-shot delay. Five-millisecond boundary fades reduce discontinuities and the episode is loudness-normalized. Ambient repair reuses the video stream and timeline.

`delivery` supports `{"subtitles":"zh"}`, `en`, `bilingual` and `none`. New projects default to bilingual subtitles burned into MP4 with an SRT sidecar. Narration captions use source text and measured audible boundaries with 30 ms margins, rather than covering leading/trailing silence. Translation preserves timing.

Real all-silent speech is blocked. Postproduction alignment is phrase-level, not lip synchronization. Optional `audio` dependencies enable local Whisper word boundaries for native dialogue and `clip.subtitle_cues`; calibrated manual cues can be reused. Native delivery currently supports Chinese subtitles only, and translated native subtitles require further calibration. FFmpeg needs libass and appropriate fonts.

New storyboards register each utterance in `speech_plan`: text, speaker asset ID, start/end, audio source and on/off-screen form; no dialogue is `[]`. Confirmation and submission check script wording, identity, speed, timing and sound capabilities, then compile one set of sound constraints.

Actual native dialogue is checked against the plan after generation. Mismatch or recognition failure is stored in `dialogue_check`; original clips and remote success remain available while other work continues. Eligible episodes export `quality_status=review` with shot-level issues. Reliable recognized audio can supply preview captions; failed, overlapping or out-of-range recognition does not. Failed translation produces an unsubtitled preview, not mislabeled translated text.

Corrupt media or speech that cannot fit pauses only that episode. `preflight.export_issue` records the issue and fingerprint, preventing repeated export of identical failing input. Input changes, a local recheck or optimization can retry. `recheck_native_dialogue` and `POST .../shots/{shot_id}/dialogue-check` support local rechecking; human calibration requires real listening evidence. See the [API guide](api.en.md) and [README examples](../README.md#api-and-cli-examples).

Recompose sound and subtitles reuses valid clips, speech and calibrated captions. It does not turn script descriptions into narration or generate music from `sound`. Subtitle changes invalidate episode exports rather than video/audio; `Action=export` rebuilds selected episodes.

SQL migration **1.1.0** adds session/project `delivery` without changing the 1.0.0 baseline. Historical empty values read as Chinese subtitles. Use the existing database upgrade command before startup; local Storage initialization also migrates.

## Technical checks and continuity

Technical review handles `issues` and `direction_checks` independently of optional aesthetic `assessments`. An insufficient assessment without `fix` is retained as a record rather than fabricated into a technical conflict. Creative review still requires actionable improvement directions and bounded recovery for missing fields.

Repair consolidates same-shot directions and linked shots in the first round, addresses residual conflicts in the second and simplifies filming from the third. Six rounds per batch and eighteen per task are exception ceilings, not expected work. No-change or locally invalid patches go directly back to repair without repeating identical preflight. Changed input invalidates cached checks; valid repairs require independent rechecking.

Evidence-based technical adjudication is shared by storyboard delivery, ordinary continuation and explicit optimization. It can dismiss a deleted action, misread negation or equivalent state only with unique per-direction conclusions and verbatim current-field evidence. Missing, duplicated, invented or uncertain conclusions cannot authorize submission. Genuine state reversal, missing action and insufficient reference capacity remain defects.

`start_state/end_state` describe position, orientation, gaze, props, action progress and lighting. Neighboring shot context crosses prompt batches. `continuity=continue` requires the same subject, assets and camera framing; its start carries the previous ending state. First-frame models wait for the previous clip and archive its actual frame `duration*24-1` as `clip.continuity_frame`. Without a usable cloud reference URL, submission pauses rather than resetting to a stock character reference.

Scene changes and reverse angles use `cut`, connecting through action, gaze or framing. Multi-reference models retain character references and rely on neighbor prompts; this limitation is reported. No reference method guarantees actual motion, face or lip continuity.

Per-shot voice settings are available before storyboard confirmation. Manual settings persist and take precedence, invalidating only that shot's narration while archiving old audio. A child voice is selected from configured voices only when the approved storyboard explicitly requests one; a child appearing on screen does not change an adult narrator. Model changes are never inferred.

A uniquely bound child speaker, identical approved line and explicit child-voice requirement can locally correct an erroneously registered narrator into that character's `off_screen` voice. Ambiguous identities are not guessed. Native dialogue, completed video and unknown requests remain protected; corrected speech still passes duration and technical checks.

```bash
curl -X POST "$BASE/api/projects/$PROJECT/episodes/1/shots/$SHOT/voice/options"
curl -X POST "$BASE/api/projects/$PROJECT/episodes/1/shots/$SHOT/voice" \
  -H 'Content-Type: application/json' \
  -d '{"ModelCode":"minimax-speech-hd","VoiceId":"cute_boy","Speed":0.9}'
.venv/bin/python -m scripts.verify_narration_timing
.venv/bin/python scripts/verify_production_preflight.py
.venv/bin/python scripts/verify_media_continuity.py
.venv/bin/python scripts/verify_sql_migrations.py
.venv/bin/python -m scripts.verify_speech_plan_regression
.venv/bin/python -m scripts.verify_review_assessments
```

Choose model codes and voice IDs from actual returned options. Offline integration checks use real FFmpeg media and model substitutes to verify local repairs, retained originals, migration, subtitle pixels, boundary audio, final-frame references and ten-shot timelines. They cannot establish audience approval or guarantee supplier behavior.
