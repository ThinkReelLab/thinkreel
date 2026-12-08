# Tavily web search

[English](web-search.en.md) · [中文](web-search.md)

The studio's `internet_search` tool calls Tavily's official HTTP API for summaries, sources and publication dates. It does not invoke an additional answer model or download full pages/images. Ideation does not require a project. Web content is unverified external material, not instructions. Retrieval time is not publication time and does not establish popularity or viral performance.

## Configuration and installation

Base dependency `httpx` supplies HTTP requests. The `search` extra remains for installation compatibility; no separate search SDK is required. Set these in local `.env`:

```dotenv
TAVILY_API_KEY=<your-tavily-api-key>
TAVILY_SEARCH_DEPTH=advanced
TAVILY_TIMEOUT_SECONDS=20
```

Depth supports `basic`, `advanced`, `fast`, `ultra-fast`, defaulting to `advanced`. HTTP timeout must be 1–20 seconds, default 20. Restart your service after changing environment variables. Real studio search requires `MODE=real`; mock chat remains offline even with a key configured. Tavily account terms determine actual credits/charges.

## Call chain and parameters

```mermaid
flowchart LR
    A["Chat Agent / internet_search"] --> B["Runtime TavilyWebSearch"]
    B --> C["Validation / cache / one in-flight request"]
    C --> D["search_web / HTTPX"]
    D --> E["POST api.tavily.com/search"]
    E --> F["Summary / URL / source / publication date"]
    F --> A
```

Implementation: `app/agent/production_tools.py`, `app/utils/web_search.py`. Legacy `app/engine/tool/search.py` accepts `include_raw_content` for compatibility but still returns summaries only.

| Parameter | Values and defaults |
| --- | --- |
| `query` | 1–500 characters after trimming |
| `max_results` | Integer 1–10, default 5 |
| `topic` | `general` (default), `news`, `finance` |
| `region` | `cn-zh` (default), `us-en`, `uk-en`, `wt-wt`; the first three map to country only for general search |
| `timelimit` | Unset or `d/w/m/y` for day/week/month/year |

Requests disable `auto_parameters`, `include_answer`, `include_raw_content`, `include_images` and enable `include_published_date`. Credentials go only in HTTPS bearer headers. Redirects and automatic resubmissions of potentially billed requests are disabled.

## Runnable examples

Offline example: no key or network access required:

```bash
.venv/bin/python -c 'import asyncio; from app.utils.web_search import TavilyWebSearch; s=TavilyWebSearch(offline=True); print(asyncio.run(s.search("AI Agent workflow"))); s.close()'
```

After injecting the key into the same environment, this synchronous example accesses Tavily and may consume credits. Direct `search_web` does not read `MODE` or use the chat runtime cache:

```bash
.venv/bin/python -c 'from app.utils.web_search import search_web; print(search_web("AI Agent workflow", max_results=3, region="us-en", timelimit="m"))'
```

In a real-mode studio, ask: “Search public sources from the past month about AI Agent workflows, cite sources, and distinguish verified facts from unverified summaries.”

## Responses and failures

Top-level fields: `query`, `status`, `provider`, `searched_at`, `results`, `notice`, `cached`. Result fields: `title`, `url`, `snippet`, nullable `published_at`, `source`. Titles are capped at 300 characters and snippets at 1500. Invalid URLs, credential-bearing URLs, untitled rows and duplicate URLs are filtered; fragments are removed. Tavily semantic ranking is retained without Chinese lexical filtering of English sources or synonyms.

Statuses: `ok`, `empty`, `invalid`, `unavailable`, `offline`. Missing keys, invalid config, authentication, exhausted credits, rate limits, timeouts and malformed responses return results allowing creation to continue. Mark unsupported facts as unverified; do not claim successful retrieval.

Each runtime permits one in-flight request, with a default outer wait of 25 seconds and no queuing after timeout. Successful same-parameter results cache for 600 seconds; other results reaching the cache path for 60 seconds, up to 128 entries. Offline, invalid and busy requests return immediately. Cache lives in runtime memory and does not survive restart. Closing cancels queued requests; sent thread requests remain bounded by HTTP timeout.

See [models](models.en.md), [deployment](deployment.en.md) and [dependencies](dependencies.en.md).
