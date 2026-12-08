# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Tavily 搜索兼容入口；导入模块不会创建客户端或执行模型。

Tavily search compatibility entry point; importing this module neither creates clients nor
invokes models.
"""
from typing import Literal
from app.utils.web_search import search_web


def internet_search(
    query: str,
    max_results: int = 5,
    topic: Literal["general", "news", "finance"] = "general",
    include_raw_content: bool = False,
):
    """Tavily 网页检索，使用 TAVILY_API_KEY；兼容旧参数，仅返回摘要和出处，不下载全文。

    Tavily web search using TAVILY_API_KEY; accept legacy parameters and return summaries and
    sources without downloading full pages.
    """
    return search_web(query, max_results=max_results, topic=topic)
