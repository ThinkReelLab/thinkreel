# Script purposes and maintenance

[English](README.en.md) · [中文](README.md)

Run the offline README studio with `.venv/bin/python -m scripts.readme_demo --language en` and open <http://127.0.0.1:18099/?lang=en>. It uses temporary local data and `MODE=mock`, makes no paid model calls and cleans up the temporary project on exit. This is a demonstration tool, not a deployment entrypoint.

This directory holds development checks, maintenance tools and offline previews, not application runtime modules. Application code does not import `scripts`; the application package includes only `app`. Many scripts preserve integration regressions from feature development and fixes. Similar names or absence of imports are not sufficient reasons to remove them.

## Categories

Git scope: tests, `verify*` checks and helper modules, `bin/verify.sh`, offline previews and temporary outputs remain local according to `.gitignore`. Regression commands below require those local files; a fresh checkout must obtain them separately. Database migration, config import, dependency maintenance and source delivery remain tracked for installation and maintenance.

| Category | Files | Purpose |
| --- | --- | --- |
| Integration/protocol checks | `verify.py`, `verify_*.py` (except orchestrator below), `verify_*.mjs` | Chat, production, recovery, SQL, storage, provider protocols and UI states; many use real SQL, workers or FFmpeg |
| Production regression orchestration | `verify_speech_plan_regression.py` | Registered production checks, lint and frontend checks; supports `--only`, `--start-from`, full logs |
| Database/config maintenance | `generate_schema.py`, `migrate_database.py`, `import_studio_config.py` | Generate/check SQL and field dictionary, migrate databases and import catalogs; `bin/sql.sh` calls the migration script |
| Dependency maintenance | `check_dependencies.py`, `audit_dependencies.py` | Installed extensions/interfaces; direct dependency inventory and optional PyPI queries |
| Commercial source delivery | `source_delivery.py` | Marked buyer copies, private registry and offline comparison; entrypoint `bin/deliver_source.sh` |
| Source notices | `source_notices.py` | Check/add author/SPDX notices; `bin/source_notices.sh`; sidecars for upstream files and SQL baselines |
| Read-only diagnosis | `audit_blobs.py`, `inspect_audio_models.py`, `inspect_video_failure.py` | Body inventory, voice config diagnosis, existing video task queries (queries access the provider) |
| Film repair | `repair_subtitle_export.py` | Re-export subtitles using existing assets; back up project and retain old film |
| Offline preview | `preview_genre_prompt.py`, `preview_shot_progress.py` | Inspect genre prompts or preview shot progress |
| Check helpers | `cloud_fakes.py`, `verification_logs.py` | Shared cloud substitutes and log directories; not standalone commands |

`verify_optional_sdks.py` checks installed Daytona/E2B/Volc SDK upload, download, execution truncation and release protocols with substitutes, creating no cloud resources. Its scope differs from the installation checks in `check_dependencies.py`.

## Common entrypoints

Run from the project root:

```bash
# Basic integration and frontend regressions; install prerequisites from README
bash bin/verify.sh

# Individual offline regression
.venv/bin/python -m scripts.verify_script_revision_recovery

# Registered production checks; full logs in data/logs/verification
.venv/bin/python -m scripts.verify_speech_plan_regression \
  --only verify_speech_plan --only verify_production_preflight

# Check the database baseline and field dictionary
.venv/bin/python -m scripts.generate_schema --check
```

Neither orchestrator covers every script. These checks run separately:

| Script | Additional coverage |
| --- | --- |
| `verify_chat_cost_policy.py` | Accumulated text costs do not block chat; usage retained; legacy error display |
| `verify_chat_steps.py` | DeepAgents turn step limits, tool-loop exit, stream/history consistency |
| `verify_creation_progress.py` | Non-divisible duration alignment, duplicate creation protection, error events and next-turn recovery |
| `verify_ideation.py` | Ideation without a project, parallel note/memory reads, session isolation |
| `verify_storyboard_speech_repair.py` | Automatic storyboard audio repair/confirmation, idempotency and failure retention |
| `verify_script_closure.py` | Same-source review deduplication, current citations, evidence scope, closure conflicts, historical cycles and regression rollback; can replay paid snow-story responses against a database copy without model calls |
| `verify_script_current_evidence.py` | Current-draft quotations, pending-review isolation, revision scope, true issues retained after rollback |
| `verify_script_selection_flow.py` | Three directions/one selection, acceptance gates, continued revision after switching, response reuse, session-to-job flow |
| `verify_wan_video.py` | Wan parameters, prices, task states, unknown submission/download recovery |
| `verify_frame_contract.py` | Topic/source anchors, single-frame contracts, bounded correction, variant reuse, batch recovery, unknown requests and single-asset reset authorization, request equality and model character limits |

Read each file's introductory notes and arguments before execution. Container checks restart the named container; MySQL checks need an explicit test instance; SDK checks need their extras; browser checks need Playwright and Chrome.

`verify_project_switch.py` is registered in `bin/verify.sh` and covers changing genre in a session, interrupting the old single-slot task and starting the new one, preserving results/costs, duplicate creation and stop scope.

## Cleanup

Place verification outputs in `data/`, not random root directories:

| Directory | Contents | Cleanup |
| --- | --- | --- |
| `data/tmp/verification/` | Isolated databases, media, preview data | Automatic on normal exit; remove interrupted remnants after stopping the preview |
| `data/tmp/ruff/` | Ruff cache | Removable; rebuilt by later checks |
| `data/logs/verification/` | Full logs/screenshots; older root outputs under `legacy-root/` | Remove individual run directories after diagnosis |
| `data/debug/` | Local inputs, cached model responses and historical evidence | Check references before deleting; some regressions read these |

New scripts use `scripts.verification_logs.temporary_directory()` and preserve `TemporaryDirectory` context cleanup. `VERIFY_TMP_DIR` and `VERIFY_LOG_DIR` override temporary/log directories. Relative paths resolve from the project root; no `.env` change is needed.

```python
from scripts.verification_logs import temporary_directory

with temporary_directory(prefix="preview-") as data:
    # Write isolated databases and verification media under data.
    print(data)
```

- `__pycache__/` and `*.pyc` are regenerable caches.
- Before removing a source script, establish replacement coverage or removal of its feature; update `bin` entrypoints, cross-script imports and documented commands.
- Reuse shared helpers. Merge checks only when prerequisites, execution cost and scope align; do not unconditionally add cloud/browser/extra-SDK checks to basic regression.

The original inventory did not establish that any source script was safe to delete; unregistered checks still cover current features.
