<div align="center">

# ThinkReel

**From thought to film.**

Turn stories, long-form text and ideas into a reviewable, recoverable video production workflow.

[English](README.md) · [中文](README.zh.md)

[Quick start](#quick-start) · [Demo](#demo) · [Models](#connect-real-models) · [Docs](#documentation) · [Learning & community](#learning--community) · [Commercial licensing](docs/licensing.en.md)

</div>

ThinkReel is a self-hosted AI video production studio. You choose the story, visual references and storyboard; the agent connects scripting, reference images, narration, video generation and editing. Use it for short dramas, narrated stories, short films and episodic content, or integrate its production API and CLI into your workflow.

The public version uses **[AGPL-3.0-only](LICENSE)**. A separate **[commercial license](docs/licensing.en.md)** is available by agreement. Third-party components retain their original licenses.

## Demo

### Actual film: Three Suns

**“三日凌空（含旁白版）” (Three Suns, with narration)** was produced with ThinkReel: six shots composed into a 60-second portrait film with Chinese narration, original audio and Chinese–English subtitles. Play the complete film below. This version is compressed to approximately 9 MB with the full content preserved.

https://github.com/user-attachments/assets/b5f71a68-4e9b-4bc5-a37c-8a46c2b939fe

### Actual film: Dawn over the Snowy Peaks

Three shots take us from a close view of a snowy ridge to the peaks in morning light, then settle on a lone figure on the ridge. This complete 30-second portrait film was produced with ThinkReel and retains its original audio and Chinese–English closing subtitles.

https://github.com/user-attachments/assets/cf7d88d6-8f2c-4e18-9458-f107603a378c

### Workflow animation

[![ThinkReel English storyboard animation; click for the full workflow demo](docs/assets/workflow-preview-en.gif)](docs/demo/workflow.en.mp4)

**[Download the 120-second English demo](docs/demo/workflow.en.mp4)** · **[English player source](docs/demo/index.en.html)** · **[English subtitles](docs/demo/workflow.en.srt)**

The demo follows the fictional **“The Last Light”** story through idea intake, script selection, references, storyboards, narration, review, per-shot generation, recovery and episodic delivery. All chapter labels, illustrative screens, narration and captions are in English. It is an original capability animation, not a recording of a paid model run or evidence of generated video quality. GitHub does not execute HTML; to use the interactive player locally:

```bash
python3 -m http.server 8090 --bind 127.0.0.1 --directory docs/demo
```

Open <http://127.0.0.1:8090/index.en.html> to play, pause, seek, jump between chapters and toggle sound. The player makes no model or production API calls. See the [English demo notes](docs/demo/README.en.md) for provenance and export instructions.

### Actual studio screenshots

These screenshots show the current running studio with the real-model project **“三日凌空（含旁白版）” (Three Suns, with narration)**: 13 approved reference assets, six completed shots and one composed 60-second portrait episode. They include generated reference images and the actual video preview. The interface is English; the existing Chinese story, narration and asset names remain unchanged.

**Reference review:** expand the separate reference section to inspect generated images, visual anchors and variants. It collapses by default once audiovisual production starts; the screenshot shows the approved assets expanded.

![Actual English studio: reference review and episode status](docs/assets/studio-references-en.png)

**Storyboard approval:** inspect shots, actions, camera movement, narration, sound and references in the storyboard workspace, alongside preflight checks, measured narration duration and reference usage.

![Actual English studio: storyboard workspace and approval](docs/assets/studio-storyboard-en.png)

**Episode delivery:** preview the composed 60-second video in the full-width episode section, download MP4 video and SRT subtitles, or recompose sound and subtitles.

![Actual English studio: real project video preview and downloads](docs/assets/studio-delivery-en.png)

The studio supports **English and Chinese**. Use the language selector in the header; the choice is remembered in this browser and applies immediately. New creative messages use the selected interface language. In **Models and production settings**, choose the **creative language** for a new project's scripts and narration, and select subtitle language independently. Existing project text is preserved when the interface changes.

To explore a separate offline sample without model credentials (different from the real project above), install dependencies, build the frontend and run:

```bash
.venv/bin/python -m scripts.readme_demo --language en
```

Open <http://127.0.0.1:18099/?lang=en> and select **The Last Light · Offline demo** in the sidebar. The isolated sample stops at episode 1's storyboard approval. Review and approve it, then click **Continue selected episodes**; approve episode 2's storyboard and continue again to preview both offline episodes. Press `Ctrl+C` to exit and remove the temporary project. Use `--port 18098` to choose a different port. See [language settings](docs/i18n.en.md) for API fields and behavior.

## What you can do

| Capability | Benefit |
| --- | --- |
| Story to episodic scripts | Organize long text, generate three candidate directions and run independent reviews with bounded revisions, while keeping creative choices in your hands. |
| Character and scene references | Extract characters, settings and visual motifs; confirm reference images before generating variants to support continuity. |
| Reviewable storyboards | Plan actions, camera movements, narration, audio and references before submitting video jobs. |
| Per-shot generation and recovery | Persist remote task IDs, completed assets and progress; query existing tasks and reuse results after interruptions. |
| Production estimates and model selection | Estimate costs from video duration, reference images and variants, narration and text production using configured, available models; allow explicit model overrides. |
| Audio, subtitles and delivery | Measure narration, plan timing and use local FFmpeg to export episodic MP4 and SRT, burn subtitles, normalize loudness and mix music. |
| Self-hosting and integration | Start with SQLite and local media; optionally configure MySQL/RDS, OpenSearch and OSS/COS/TOS. Extend through APIs, CLI and agent skills. |

## Production workflow

```mermaid
flowchart LR
    A["Story / text / idea"] --> B["Three initial directions"]
    B --> V["Revise one or all directions in natural language"]
    V --> B
    B --> C{"Choose direction"}
    C --> SC["Expand selected script and review"]
    SC --> D["Character and scene references"]
    D --> E{"Approve assets"}
    E --> F["Storyboard and audio plan"]
    F --> G{"Approve storyboard"}
    G --> H["Prompts and preflight checks"]
    H --> I["Narration and per-shot video jobs"]
    I --> J["FFmpeg composition"]
    J --> K["Episode MP4 + SRT"]
```

Script selection, asset approval and storyboard approval are the main creative checkpoints. Automatic production waits when confirmation is required. Review suggestions and technical conflicts remain inspectable. Recovery checks existing jobs first; unknown submissions require verification or explicit authorization for another paid request.

Before choosing, use **Request changes** on a card, select **Revise all directions**, or say in chat: “Rename the second direction to ‘What if intelligence evolved in them instead of us?’ and keep the script unchanged.” You can also ask all three directions to share a premise while keeping distinct first episode samples. Previous versions stay available for comparison, and only the direction you choose is expanded into a full script.

Once production starts, you can keep editing the project from chat. Name the asset, episode, or shot and say what should stay:

| Stage | Example chat request |
| --- | --- |
| References and variants | Create a new candidate for the lab’s second variant. Use cool blue light and keep the metal walls. |
| Storyboard and video prompts | Use a low angle only for episode 1, shot 3. / Edit this shot’s video prompt without generating footage. |
| Video clips | Remake episode 1, shot 3, with darker lighting and keep the original version. |
| Voice, mixing, and captions | Slow the narration in episode 1, shot 3. / Mix my uploaded music into episode 1, turn off captions, and keep the footage. |

Scoped edits affect the named shots or episodes. Remakes keep the original production, and retries that can incur additional charges require confirmation. Changing a shared reference may require new storyboards; chat explains the impact first.

## Quick start

### Docker

Install Docker Engine and Docker Compose v2 with `up --wait` support. The image is built locally from source and includes the frontend, Python dependencies, FFmpeg and CJK fonts.

```bash
git clone https://github.com/ThinkReel/thinkreel.git
cd thinkreel
docker compose build
docker compose up -d --wait
```

Open **<http://127.0.0.1:8080/?lang=en>**. The default offline walkthrough requires no model credentials and persists data in a named volume. The first build downloads dependencies. See the [deployment guide](docs/deployment.en.md) for deployment and recovery.

### Run from source

Install **Python 3.12–3.13, Node.js 22, npm and uv**, plus FFmpeg with `libx264`, AAC and `subtitles/libass`. Chinese subtitle rendering requires CJK fonts. See the [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/).

```bash
git clone https://github.com/ThinkReel/thinkreel.git
cd thinkreel
cp .env.example .env
bash bin/install.sh
bash bin/frontend.sh build
bash bin/run.sh
```

Open **<http://127.0.0.1:8000/?lang=en>**. API documentation is at <http://127.0.0.1:8000/docs>. Python dependencies are pinned in `uv.lock`; the frontend uses `npm ci`. With Python 3.13, use `PYTHON=python3.13 bash bin/install.sh`.

### Make your first project

Select **English** in the header and **Create in English** in production settings, then send this brief in the creative conversation:

> Create a two-episode short film, 10 seconds per episode and 5 seconds per shot. During a storm, a small-town clockmaker repairs the light outside his door while waiting for his daughter to return from sea. Use a realistic cinematic style, warm golden light against a blue-gray rainy night, and narration.

1. Wait for script candidates and choose a direction.
2. Review and approve reference assets in the production workspace.
3. Inspect the shots and narration, then approve the selected episode's storyboard.
4. Click **Continue selected episodes**; preview and download the completed video and subtitles.

[examples/brief.en.json](examples/brief.en.json) contains a complete English brief for this story, with `ContentLanguage: "en"` and English subtitles. The default `MODE=mock` runs the agent and production workflow with a deterministic offline model: image steps produce workflow records, video clips are test patterns and narration is silent. Use it to explore the workflow, rather than evaluate model reasoning or creative quality.

## Connect real models

Set `MODE=real` in `.env` and supply credentials for your chosen providers. Verify model IDs, capabilities and **positive prices** in `config/studio.yaml`. Restart and create a new project; mock and real assets cannot be mixed within one project.

```bash
# Edit an existing .env; copy the template only on first setup.
cp -n .env.example .env
# After editing .env and config/studio.yaml, restart:
bash bin/run.sh
```

| Type | Existing adapters | Example credential variables |
| --- | --- | --- |
| Text | DeepSeek, GLM, Kimi, MiniMax, OpenAI-compatible APIs | `ARK_API_KEY` / `DEEPSEEK_API_KEY` / `ZHIPU_API_KEY` / `KIMI_API_KEY` / `MINIMAX_API_KEY` |
| Images | Seedream, GLM-Image, MiniMax Image | `ARK_API_KEY` / `ZHIPU_API_KEY` / `MINIMAX_API_KEY` |
| Video | Seedance, MiniMax H3, Wan | `ARK_API_KEY` / `MINIMAX_API_KEY` / `DASHSCOPE_API_KEY` |
| Speech | MiniMax Speech, Qwen3-TTS, CosyVoice | `MINIMAX_API_KEY` / `DASHSCOPE_API_KEY` |
| Web research | Tavily | `TAVILY_API_KEY` |

Availability, specifications and prices depend on your provider account. A configured price of `0` means unpriced and blocks real-mode calls. Automatic selection compares configured prices, rather than live pricing or quality scores. Production estimates include submitted costs and remaining work, updating as assets, storyboards and narration become available. Missing asset counts or prices are marked with `≥` and explained. Text uses conservative allowances for generation, initial reviews, context and configured output limits; extra revisions, optimization and retries add costs. Production has no spending ceiling; calculated costs and pending estimates remain separate, and provider invoices determine actual charges. Chat text costs are recorded separately.

An adapter does not imply that every model combination has been validated with paid requests. See the [model guide](docs/models.en.md) and [web research guide](docs/web-search.en.md) for details.

## API and CLI examples

With the server running, create a project from the included brief:

```bash
curl --fail-with-body -sS http://127.0.0.1:8000/api/projects \
  -H 'Content-Type: application/json' \
  --data-binary @examples/brief.en.json
```

Copy the project `id` from the response, then submit a script job and inspect its status:

```bash
.venv/bin/thinkreel-video submit PROJECT_ID --stage script --key script-v1
.venv/bin/thinkreel-video status PROJECT_ID
```

You can also create a project with `.venv/bin/thinkreel-video create --brief examples/brief.en.json`. Business endpoints use **POST**, request fields use PascalCase such as `Title`, `ContentLanguage`, `Stage` and `EpisodeNumbers`, and job submissions require `Idempotency-Key`. Nested delivery settings use `"Delivery": {"subtitles": "en"}`.

When `API_TOKEN` is configured, add an `Authorization: Bearer ...` header to curl, or `--token ...` before the CLI subcommand. Enter the token through the studio's connection settings. See the [API guide](docs/api.en.md) for approvals, production, recovery and downloads.

## Architecture and current scope

```mermaid
flowchart TD
    UI["React studio / CLI"] --> API["FastAPI · API / SSE"]
    API --> AG["DeepAgents · LangChain / LangGraph"]
    API --> SVC["Production services · single worker"]
    AG --> SVC
    SVC --> P["Text / image / video / speech providers"]
    SVC --> FF["FFmpeg"]
    SVC --> DB["Projects, jobs, costs and media inventory"]
    AG --> MEM["Sessions, memory and graph checkpoints"]
    DB --> LOCAL["SQLite + local media by default"]
    DB --> CLOUD["Optional MySQL/RDS + OpenSearch + object storage"]
```

The current design targets a **single instance with one Uvicorn worker**, rather than a managed multi-tenant platform. Local data defaults to `data/`. Cloud deployments still require backups of metadata, content, graph checkpoints, workspaces and media. Recovery reduces duplicate submissions but cannot guarantee exactly one provider charge under every network failure.

See the [architecture guide](docs/architecture.en.md) and [storage guide](docs/storage.en.md) for service boundaries and cloud requirements.

## Documentation

The links below open English guides, including their related technical references. Use the language selector at the top for the Chinese README and Chinese documentation.

| Guide | Topics |
| --- | --- |
| [Language settings](docs/i18n.en.md) / [English demo](docs/demo/README.en.md) | Interface and creative language, English examples and demo reproduction |
| [Deployment](docs/deployment.en.md) | Environment, Docker, wheels, startup and recovery |
| [Models](docs/models.en.md) | Model catalog, capabilities, prices and speech plans |
| [API](docs/api.en.md) | Projects, approvals, jobs, recovery, media and SSE |
| [Architecture](docs/architecture.en.md) | Agents, services, worker and production flow |
| [Creative quality](docs/creative-quality.en.md) / [Delivery quality](docs/quality-delivery.en.md) | Reviews, revisions, technical checks and repairs |
| [Storage](docs/storage.en.md) / [Database fields](docs/database-fields.en.md) | Local and cloud persistence, backup boundaries |
| [Scripts](scripts/README.en.md) / [Dependencies](docs/dependencies.en.md) | Development entry points and version management |
| [Contributing](CONTRIBUTING.en.md) | Development checks, contribution licensing and CLA |
| [Licensing](docs/licensing.en.md) | AGPL, commercial terms and third-party boundaries |
| [Attribution and infringement evidence](docs/ip-protection.en.md) | File-wide SPDX notices, delivery provenance and detection limits |
| [Authors](AUTHORS.en.md) | Project author attribution, contact and third-party authorship |

## Learning & community

**Technical depth, grounded in practice.**

If you are learning about AI agents, designing LLM applications, or turning an idea into a working project, follow the **ThinkReel** WeChat official account and join the Knowledge Planet community. Articles, tutorials and discussions are primarily in Chinese.

| WeChat official account · ThinkReel | Knowledge Planet · AI短剧实验室 |
| :---: | :---: |
| <a href="docs/assets/wechat-official-account.jpg"><img src="docs/assets/wechat-official-account.jpg" alt="QR code for the ThinkReel WeChat official account" width="200" /></a> | <a href="docs/assets/knowledge-planet-invitation.png"><img src="docs/assets/knowledge-planet-qr.png" alt="QR code for the AI短剧实验室 Knowledge Planet community" width="200" /></a> |
| Scan with WeChat for AI agent technical articles and practical experience | Scan with WeChat to join, access tutorials and ask questions |

**ThinkReel on WeChat: sharing AI agent knowledge and practice.** Explore LLM application architecture, agent development methods and practical project experience. Topics include context and memory, tool use, workflow orchestration, evaluation and reliability. Regular articles explain principles, design tradeoffs, implementation and lessons from concrete projects, with code and results to help readers put ideas into practice.

**Knowledge Planet: learn through tutorials and discussion.** Join **AI短剧实验室** (AI Short Drama Lab) to access related tutorials and ask questions about tutorial exercises, agent development and AI video production. The community host answers questions and participates in discussions. Bring your use case, what you have tried and the specific issue you encountered; share your own experience as well.

**Join AI短剧实验室 on Knowledge Planet to receive the complete “Short Video Agent in Practice: From an Idea to a Finished Film” course materials.** The Chinese-language package includes a course overview and contents, 12 separate PDFs with ThinkReel watermarks, and accompanying code exercises and production record templates. Topics progress from scripts, characters, storyboards and multimodal production to agent tool development, task recovery and studio delivery.

The images below show the current course overview and complete contents. Click either image for the full-resolution version; use the Knowledge Planet QR code above to join.

| Course overview (Chinese) | Complete twelve-chapter contents (Chinese) |
| :---: | :---: |
| <a href="docs/assets/course-overview.png"><img src="docs/assets/course-overview.png" alt="ThinkReel short video agent course overview: learning outcomes, audience and practice path" width="360" /></a> | <a href="docs/assets/course-contents.png"><img src="docs/assets/course-contents.png" alt="Complete twelve-chapter ThinkReel course contents with deliverables and page counts" width="360" /></a> |

You can also contact the community host on Knowledge Planet to discuss commercial licensing, project partnerships and other commercial opportunities.

Report project bugs and suggest features through [GitHub Issues](https://github.com/ThinkReel/thinkreel/issues). Code and documentation improvements are welcome through pull requests.

## Open source and commercial licensing

Original project code is publicly licensed under **AGPL-3.0-only**. Learning, modification, commercial use and charging for distribution are permitted. Distributing covered works brings source and copyleft obligations; operating a modified network version requires offering Corresponding Source to interacting users under section 13.

For proprietary integrations or deployments and distributions that cannot comply with applicable AGPL obligations, contact the host through the [AI短剧实验室 Knowledge Planet community](#learning--community), or contact the maintainers through a [GitHub issue](https://github.com/ThinkReel/thinkreel/issues), to discuss a separate commercial license. You can also use these channels to discuss project partnerships and other commercial opportunities. A valid agreement defines the license scope. Ordinary generated videos do not automatically inherit the software license; model, input and third-party rights still apply.

AGPL permits commercial use, compliant forks and resale. It protects source-sharing obligations and **does not prohibit all competition or resale**. Later commercial terms cannot retroactively revoke compliant public grants. The code license does not grant trademark rights to the project name or marks.

See [LICENSE](LICENSE), the [commercial EULA translation](LICENSE.commercial.en.md), [third-party notices](THIRD_PARTY_NOTICES.en.md) and the [licensing guide](docs/licensing.en.md). Issues and PRs are welcome. Code and documentation contributions require explicit [CLA](CLA.md) acceptance before merging; contributors retain copyright.
