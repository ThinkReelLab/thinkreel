# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Shell 命令执行工具

Shell command execution tool.
"""
import json
import os
import subprocess
import time
from typing import Optional

from langchain_core.tools import tool


@tool
def execute_command(
        command: str,
        cwd: Optional[str] = None,
        timeout_s: int = 300,
        tail_lines: int = 100,
        log_dir: str = "logs"
) -> str:
    """在沙箱环境中执行 shell 命令。

    此工具返回 JSON 摘要而非完整输出，避免上下文爆炸。
    完整日志保存在文件中，Agent 可通过 read_file 按需读取。

    Args:
        command: 要执行的 shell 命令
        cwd: 工作目录（可选）
        timeout_s: 超时时间（秒）
        tail_lines: 返回的尾部行数
        log_dir: 日志目录

    Execute a shell command in a sandbox.

    Return a JSON summary rather than full output to limit context size. Save complete logs in a file for on-demand read_file access.

    Args:
        command: Shell command to execute.
        cwd: Optional working directory.
        timeout_s: Timeout in seconds.
        tail_lines: Number of trailing lines to return.
        log_dir: Log directory.
    """
    os.makedirs(log_dir, exist_ok=True)

    ts = time.strftime("%Y%m%d_%H%M%S")
    log_path = os.path.join(log_dir, f"exec_{ts}.log")

    with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=cwd or ".",
                env=os.environ.copy(),
                stdout=logf,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=timeout_s
            )
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            exit_code = 124
            logf.write(f"\n[Command timeout after {timeout_s}s]")
        except Exception as e:
            exit_code = 1
            logf.write(f"\n[Error: {str(e)}]")

    def tail_file(path: str, lines: int = 100) -> str:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return "".join(f.readlines()[-lines:])
        except OSError:
            return "[Cannot read log file]"

    tail = tail_file(log_path, tail_lines)

    summary = {
        "exit_code": exit_code,
        "cwd": cwd or ".",
        "command": command,
        "log_path": log_path,
        "tail": tail,
        "note": "Full output saved to log_path; use read_file to view complete log."
    }

    return json.dumps(summary, ensure_ascii=False)
