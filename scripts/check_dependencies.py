# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""检查选定扩展的包和接口；不会创建云资源或请求供应商。

Check packages and interfaces for selected extras without creating cloud resources or requesting
providers.
"""
import argparse
import importlib
import importlib.metadata
import inspect

FEATURES = {
    "base": ["fastapi", "uvicorn", "httpx", "pydantic", "yaml", "python_multipart", "imageio_ffmpeg",
             "deepagents", "langchain", "langchain_core", "langchain_openai", "langchain_deepseek",
             "langgraph", "langgraph.checkpoint.memory", "langgraph.prebuilt", "langgraph.checkpoint.sqlite.aio",
             "requests", "tenacity", "cachetools", "sqlalchemy", "pymysql", "redis", "opensearchpy"],
    "object-storage": ["oss2", "qcloud_cos", "tos"],
    "search": ["httpx", "app.utils.web_search"],
    "sandbox-daytona": ["daytona", "app.engine.sandbox.daytona"],
    "sandbox-e2b": ["e2b", "app.engine.sandbox.e2b"],
    "sandbox-volc": ["agent_sandbox", "volcenginesdkvefaas", "app.engine.sandbox.volc"],
    "dev": ["ruff", "build", "packaging"],
    "audio": ["faster_whisper", "av"],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extra", action="append", choices=list(FEATURES), default=[])
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    selected = list(FEATURES) if args.all else ["base", *args.extra]
    failed = []
    for feature in dict.fromkeys(selected):
        for module in FEATURES[feature]:
            try:
                importlib.import_module(module)
            except ImportError as exc:
                failed.append(f"{feature}: {module}: {exc}")
        if feature == "sandbox-daytona" and not failed:
            from daytona import Daytona, CreateSandboxFromSnapshotParams
            assert "params" in inspect.signature(Daytona.create).parameters
            assert "snapshot" in inspect.signature(CreateSandboxFromSnapshotParams).parameters
        if feature == "base" and not failed:
            from deepagents import create_deep_agent, FilesystemMiddleware
            from deepagents.backends import FilesystemBackend
            from deepagents.backends.protocol import ExecuteResponse, FileUploadResponse
            from deepagents.backends.sandbox import BaseSandbox
            from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
            from langgraph.prebuilt import ToolRuntime
            assert {"model", "backend", "skills", "subagents", "middleware", "checkpointer"} <= set(
                inspect.signature(create_deep_agent).parameters)
            assert "tools" in inspect.signature(FilesystemMiddleware).parameters
            assert callable(AsyncSqliteSaver.from_conn_string)
            assert all(item is not None for item in (
                FilesystemBackend, BaseSandbox, ExecuteResponse, FileUploadResponse, ToolRuntime))
        print(f"CHECK: {feature}")
    if failed:
        parser.exit(1, "\n".join(failed) + "\n安装: bash bin/install.sh --extra <扩展名>\n")
    print(f"PASS: selected dependency imports and SDK interfaces; thinkreel {importlib.metadata.version('thinkreel')}")


if __name__ == "__main__":
    main()
