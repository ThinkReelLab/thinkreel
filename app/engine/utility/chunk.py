# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import Any, Optional, Dict

from langchain_core.messages import BaseMessage


def _chunk_to_serializable(value):
    if isinstance(value, BaseMessage):
        return {
            "type": value.type,
            "content": value.content,
            "additional_kwargs": value.additional_kwargs,
            "response_metadata": getattr(value, "response_metadata", {}),
            "tool_calls": getattr(value, "tool_calls", []),
            "id": getattr(value, "id", None),
        }
    if isinstance(value, dict):
        return {key: _chunk_to_serializable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_chunk_to_serializable(item) for item in value]
    return value


def _print_chunk_messages(messages) -> None:
    for i, message in enumerate(messages or []):
        print(f"\n=== 消息 {i + 1} ===")
        if isinstance(message, BaseMessage):
            print(f"角色: {message.type}")
            print(f"内容: {message.content}")
        elif isinstance(message, dict):
            print(f"角色: {message.get('type') or message.get('role')}")
            print(f"内容: {message.get('content')}")
        else:
            print(f"角色: {getattr(message, 'type', type(message).__name__)}")
            print(f"内容: {getattr(message, 'content', str(message))}")
        print("=" * 50)


def _to_int(value: Any) -> int:
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _normalize_token_usage(usage: Any) -> Optional[Dict[str, int]]:
    if not isinstance(usage, dict):
        return None

    input_tokens = _to_int(usage.get("input_tokens", usage.get("prompt_tokens")))
    output_tokens = _to_int(usage.get("output_tokens", usage.get("completion_tokens")))
    total_tokens = _to_int(usage.get("total_tokens"))

    if total_tokens <= 0 and (input_tokens > 0 or output_tokens > 0):
        total_tokens = input_tokens + output_tokens

    if input_tokens <= 0 and output_tokens <= 0 and total_tokens <= 0:
        return None

    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
    }


def extract_token_usage(value: Any) -> Optional[Dict[str, int]]:
    if isinstance(value, BaseMessage):
        usage = getattr(value, "usage_metadata", None)
        normalized = _normalize_token_usage(usage)
        if normalized:
            return normalized

        response_metadata = getattr(value, "response_metadata", {}) or {}
        return _normalize_token_usage(response_metadata.get("token_usage"))

    if isinstance(value, dict):
        normalized = _normalize_token_usage(value.get("usage_metadata"))
        if normalized:
            return normalized

        response_metadata = value.get("response_metadata") or {}
        if isinstance(response_metadata, dict):
            normalized = _normalize_token_usage(response_metadata.get("token_usage"))
            if normalized:
                return normalized

        return _normalize_token_usage(value.get("token_usage"))

    return None


def get_total_token_usage(value: Any) -> Dict[str, int]:
    totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    def _accumulate(item: Any) -> None:
        usage = extract_token_usage(item)
        if usage:
            totals["input_tokens"] += usage["input_tokens"]
            totals["output_tokens"] += usage["output_tokens"]
            totals["total_tokens"] += usage["total_tokens"]
            if isinstance(item, BaseMessage):
                return
            if isinstance(item, dict) and ("type" in item or "role" in item):
                return

        if isinstance(item, dict):
            for nested in item.values():
                _accumulate(nested)
        elif isinstance(item, (list, tuple)):
            for nested in item:
                _accumulate(nested)

    _accumulate(value)
    return totals
