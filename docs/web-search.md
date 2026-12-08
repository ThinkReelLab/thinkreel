# Tavily 联网搜索

[English](web-search.en.md) · [中文](web-search.md)

工作室的 `internet_search` 工具用 Tavily 官方 HTTP API 获取摘要、出处和发表日期，不额外调用回答模型，也不下载全文或图片。选题讨论无需先创建项目。网页内容是待核实的外部资料，不能作为指令；检索时间不等于发表时间，也不能证明某题材的热度或爆款表现。

## 配置与安装

基础依赖 `httpx` 已提供请求能力；`search` extra 仅保留安装兼容性，无需单独安装搜索 SDK。在本地 `.env` 中填写：

```dotenv
TAVILY_API_KEY=<your-tavily-api-key>
TAVILY_SEARCH_DEPTH=advanced
TAVILY_TIMEOUT_SECONDS=20
```

`TAVILY_SEARCH_DEPTH` 支持 `basic`、`advanced`、`fast`、`ultra-fast`，默认 `advanced`；HTTP 超时须为 1–20 秒，默认 20。更新环境变量后由你重启服务。真实工作室须设 `MODE=real`；`MODE=mock` 的聊天检索保持离线，即使填了密钥也不会联网。实际额度及收费以 Tavily 账号为准。

## 调用链与参数

```mermaid
flowchart LR
    A["聊天 Agent / internet_search"] --> B["当前运行时 TavilyWebSearch"]
    B --> C["参数校验 / 缓存 / 单在途请求"]
    C --> D["search_web / HTTPX"]
    D --> E["POST api.tavily.com/search"]
    E --> F["摘要、URL、来源、发表日期"]
    F --> A
```

实现位于 `app/agent/production_tools.py` 和 `app/utils/web_search.py`。兼容入口 `app/engine/tool/search.py` 接受旧 `include_raw_content` 参数，但仍只返回摘要。

| 参数 | 取值与默认值 |
| --- | --- |
| `query` | 去除首尾空格后 1–500 字符 |
| `max_results` | 整数 1–10，默认 5 |
| `topic` | `general`（默认）、`news`、`finance` |
| `region` | `cn-zh`（默认）、`us-en`、`uk-en`、`wt-wt`；仅 general 的前三项转换为 country |
| `timelimit` | 留空或 `d/w/m/y`，分别为日、周、月、年 |

请求关闭 `auto_parameters`、`include_answer`、`include_raw_content` 和 `include_images`，开启 `include_published_date`。密钥只放 HTTPS Bearer 授权头，不跟随重定向，不自动重发可能已计费的请求。

## 可运行示例

离线示例无需密钥，不访问网络：

```bash
.venv/bin/python -c 'import asyncio; from app.utils.web_search import TavilyWebSearch; s=TavilyWebSearch(offline=True); print(asyncio.run(s.search("AI Agent 工作流"))); s.close()'
```

在运行服务的同一环境中注入密钥后，下面的同步示例会真实访问 Tavily，可能消耗额度。直接调用 `search_web` 不读取 `MODE`，也不使用聊天运行时缓存：

```bash
.venv/bin/python -c 'from app.utils.web_search import search_web; print(search_web("AI Agent workflow", max_results=3, region="us-en", timelimit="m"))'
```

也可在真实模式的工作室发送：“搜索最近一个月关于 AI Agent 工作流的公开资料，列出来源，并区分已核实事实和待核实摘要。”

## 返回与失败处理

顶层字段为 `query`、`status`、`provider`、`searched_at`、`results`、`notice`、`cached`。每条结果含 `title`、`url`、`snippet`、`published_at`（可能为空）、`source`。标题最多 300 字符、摘要最多 1500 字符；非法 URL、含账号的 URL、无标题及重复 URL 被过滤，URL 片段被移除。采用 Tavily 的语义排序，不按中文词面删除英文来源或同义表达。

状态包括 `ok`、`empty`、`invalid`、`unavailable`、`offline`。缺密钥、配置错误、鉴权失败、额度耗尽、限流、超时和异常响应均返回可继续创作的结果；相关事实须标记为待核实，不能伪称检索成功。

每个运行时最多一个在途请求；外层等待默认 25 秒，超时不排队。相同参数的成功结果缓存 600 秒，其余已完成路径结果缓存 60 秒，最多 128 条；离线、参数无效及忙碌时直接返回。缓存是运行时内存，不跨重启。关闭运行时取消排队请求，已发送的线程请求仍受 HTTP 超时控制。

模型、部署与依赖说明见 [模型配置](models.md)、[部署指南](deployment.md) 和 [依赖说明](dependencies.md)。
