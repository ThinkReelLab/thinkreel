# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""自定义工具模块

Custom tools module.
"""
import json
import os

from langchain_core.tools import tool


@tool
def calculate(expression: str) -> str:
    """计算数学表达式。

    Args:
        expression: 要计算的数学表达式，如 "2 + 3 * 4"

    Evaluate a mathematical expression.

    Args:
        expression: Expression to evaluate, such as "2 + 3 * 4".
    """
    try:
        result = eval(expression, {"__builtins__": {}}, {})
        return f"计算结果: {result}"
    except Exception as e:
        return f"计算错误: {str(e)}"


@tool
def fetch_url(url: str) -> str:
    """获取 URL 内容。

    Args:
        url: 要获取的 URL 地址

    Fetch URL content.

    Args:
        url: URL to fetch.
    """
    try:
        import requests
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        content = response.text[:10000]
        if len(response.text) > 10000:
            content += "\n...[内容已截断]..."
        return content
    except ImportError:
        return "requests 库未安装，请先安装: pip install requests"
    except Exception as e:
        return f"获取 URL 失败: {str(e)}"


@tool
def save_memory(key: str, value: str) -> str:
    """保存记忆到持久化存储。

    Args:
        key: 记忆的键名
        value: 记忆的值内容

    Save memory to persistent storage.

    Args:
        key: Memory key.
        value: Memory content.
    """
    memory_dir = os.environ.get("AGENT_MEMORY_DIR", "./agent_memory")
    os.makedirs(memory_dir, exist_ok=True)

    file_path = os.path.join(memory_dir, f"{key}.json")
    with open(file_path, "w", encoding="utf-8") as f:
        json.dump({"key": key, "value": value}, f, ensure_ascii=False)

    return f"记忆已保存: {key}"


@tool
def load_memory(key: str) -> str:
    """从持久化存储加载记忆。

    Args:
        key: 记忆的键名

    Load memory from persistent storage.

    Args:
        key: Memory key.
    """
    memory_dir = os.environ.get("AGENT_MEMORY_DIR", "./agent_memory")
    file_path = os.path.join(memory_dir, f"{key}.json")

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("value", "未找到记忆内容")
    except FileNotFoundError:
        return f"未找到记忆: {key}"
    except Exception as e:
        return f"加载记忆失败: {str(e)}"


CUSTOM_TOOLS = [calculate, fetch_url, save_memory, load_memory]
