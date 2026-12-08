# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Daytona Cloud Sandbox Backend Implementation - Integrated with Official Langchain Daytona"""
import os
import threading
from typing import Optional, List, Tuple

from deepagents.backends.protocol import ExecuteResponse, FileDownloadResponse
from deepagents.backends.sandbox import BaseSandbox

from app.engine.sandbox.schema import FileUploadResponse
from app.engine.utility.logger import logger


class DaytonaSandbox(BaseSandbox):
    """
    Daytona Cloud Sandbox Backend

    Use Daytona's sandbox service to provide quick-start isolation.

    Reference: https://docs.langchain.com/oss/python/integrations/providers/daytona
    """

    def __init__(
            self,
            api_key: Optional[str] = None,
            snapshot: str = "daytonaio/sandbox:0.6.0",
            timeout: int = 300,
            target: str = "us",
            auto_stop_interval: int = 15,
            base_url: Optional[str] = None,
    ):
        """
        Initialize Daytona Cloud Sandbox Backend

        Args:
            api_key: Daytona API key (default from DAYTONA_API_KEY environment variable)
            snapshot: Snapshot name to use for the sandbox (default: "python")
            timeout: Command timeout in seconds
            target: Target region ("us" or "eu")
            auto_stop_interval: Auto stop interval in minutes
        """
        try:
            from daytona import Daytona, DaytonaConfig, CreateSandboxFromSnapshotParams
        except ImportError as exc:
            raise ImportError("请安装 ThinkReel 的 sandbox-daytona 扩展：uv sync --extra sandbox-daytona") from exc
        self._client_type, self._config_type, self._params_type = Daytona, DaytonaConfig, CreateSandboxFromSnapshotParams
        self._client = None
        self.api_key = api_key or os.environ.get("DAYTONA_API_KEY")
        if not self.api_key:
            raise ValueError(
                "DAYTONA_API_KEY environment variable is required for Daytona sandbox."
                "Get your API key from https://app.daytona.io"
            )

        self.snapshot = snapshot
        self.timeout = timeout
        self.target = target
        self.base_url = base_url or os.environ.get("DAYTONA_BASE_URL") or "https://app.daytona.io/api"
        self.auto_stop_interval = auto_stop_interval
        self._sandbox = None
        self._initialized = False
        self._sandbox_id = None
        self._lock = threading.RLock()

        logger.info(f"DaytonaSandboxBackend initialized (language: {snapshot}, target: {target})")

    def _ensure_sandbox(self):
        """确保沙箱已初始化"""
        with self._lock:
            if self._initialized and self._sandbox is not None:
                return self._sandbox

            try:
                config = self._config_type(
                    api_key=self.api_key,
                    api_url=self.base_url,
                    target=self.target
                )
                self._client = self._client_type(config)
                sandbox = self._client.create(self._params_type(
                    snapshot=self.snapshot, auto_stop_interval=self.auto_stop_interval), timeout=self.timeout)
                self._sandbox = sandbox
                self._sandbox_id = sandbox.id
                self._initialized = True
                logger.info(f"Daytona sandbox created: {self._sandbox_id}")
                return self._sandbox
            except Exception as e:
                self._sandbox = None
                self._sandbox_id = None
                self._initialized = False
                logger.error(f"Failed to create Daytona sandbox: {e}")
                raise

    def execute(self, command: str, timeout: Optional[int] = None) -> ExecuteResponse:
        """Execute a command in the Daytona sandbox"""
        timeout = timeout or self.timeout

        with self._lock:
            sandbox = self._ensure_sandbox()
            try:
                result = sandbox.process.exec(command, timeout=timeout)
                return ExecuteResponse(
                    exit_code=result.exit_code or 0,
                    output=result.result[:100000],
                    truncated=len(result.result) > 100000,
                )
            except Exception as e:
                logger.error(f"Daytona command execution failed: {e}")
                return ExecuteResponse(exit_code=1, output=str(e), truncated=False)

    def upload_files(self, files: List[Tuple[str, bytes]]) -> List[FileUploadResponse]:
        """Upload files to the Daytona sandbox"""
        with self._lock:
            sandbox = self._ensure_sandbox()
            results = []
            for path, content in files:
                try:
                    sandbox.fs.upload_file(content, path)
                    results.append(FileUploadResponse(path=path, error=None, size=len(content)))
                    logger.debug(f"Uploaded to Daytona: {path}")
                except Exception as e:
                    logger.error(f"Daytona upload failed for {path}: {e}", exc_info=True)
                    results.append(FileUploadResponse(path=path, error=str(e), size=len(content)))
            return results

    def download_files(self, paths: List[str]) -> List[FileDownloadResponse]:
        """Download files from the Daytona sandbox"""
        with self._lock:
            sandbox = self._ensure_sandbox()
            results = []
            for path in paths:
                try:
                    content = sandbox.fs.download_file(path)
                    results.append(FileDownloadResponse(path=path, content=content, error=None))
                    logger.debug(f"Downloaded from Daytona: {path}")
                except Exception as e:
                    logger.error(f"Daytona download failed for {path}: {e}")
                    results.append(FileDownloadResponse(path=path, content=None, error=str(e)))
            return results

    @property
    def id(self) -> str:
        return self._sandbox_id or "daytona-sandbox"

    def close(self) -> None:
        """Close the Daytona sandbox"""
        with self._lock:
            if not self._sandbox:
                return
            try:
                self._client.delete(self._sandbox)
                logger.info(f"Daytona sandbox terminated: {self._sandbox_id}")
            finally:
                self._sandbox = None
                self._initialized = False
                self._sandbox_id = None
