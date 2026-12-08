# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""E2B Cloud Sandbox Backend Implementation"""
import os
import threading
from typing import Optional, List, Tuple

from deepagents.backends.protocol import ExecuteResponse, FileDownloadResponse
from deepagents.backends.sandbox import BaseSandbox

from app.engine.sandbox.schema import FileUploadResponse
from app.engine.utility.logger import logger


class E2BSandbox(BaseSandbox):
    """
    E2B Cloud Sandbox Backend

    Use E2B's sandbox service to provide quick-start isolation.

    Reference: https://e2b.dev/docs
    """

    def __init__(
            self,
            api_key: Optional[str] = None,
            template: str = "base",
            timeout: int = 300,
            cpus: int = 2,
            memory: int = 2048,
    ):
        """
        Initialize E2B Cloud Sandbox Backend

        Args:
            api_key: E2B API key (default from E2B_API_KEY environment variable)
            template: Template name to use for the sandbox (default: "base")
            timeout: Command timeout in seconds
            cpus: Number of CPUs to allocate (note: may not be supported by all E2B templates)
            memory: Memory in MB to allocate (note: may not be supported by all E2B templates)
        """
        try:
            from e2b import Sandbox
        except ImportError as exc:
            raise ImportError("请安装 ThinkReel 的 sandbox-e2b 扩展：uv sync --extra sandbox-e2b") from exc
        self._sandbox_type = Sandbox
        self.api_key = api_key or os.environ.get("E2B_API_KEY")
        if not self.api_key:
            raise ValueError(
                "E2B_API_KEY environment variable is required for E2B sandbox. "
                "Get your API key from https://e2b.dev/docs/getting-started/api-key"
            )

        self.template = template
        self.timeout = timeout
        # Note: cpus and memory may not be directly supported by E2B's Sandbox.create()
        # These are kept for interface compatibility
        self.cpus = cpus
        self.memory = memory
        self._sandbox = None
        self._initialized = False
        self._sandbox_id = None
        self._lock = threading.RLock()

        logger.info(f"E2BSandbox initialized (template: {template}, timeout: {timeout}s)")

    def _ensure_sandbox(self):
        """Ensure the E2B sandbox is initialized"""
        with self._lock:
            if self._initialized and self._sandbox is not None:
                return self._sandbox

            try:
                self._sandbox = self._sandbox_type.create(
                    template=self.template,
                    api_key=self.api_key,
                    timeout=self.timeout,
                )
                self._sandbox_id = self._sandbox.sandbox_id
                self._initialized = True
                logger.info(f"E2B sandbox created: {self._sandbox_id}")
                return self._sandbox
            except Exception as e:
                self._sandbox = None
                self._sandbox_id = None
                self._initialized = False
                logger.error(f"Failed to create E2B sandbox: {e}")
                raise

    def execute(self, command: str, timeout: Optional[int] = None) -> ExecuteResponse:
        """Execute a command in the E2B sandbox"""
        timeout = timeout or self.timeout

        with self._lock:
            sandbox = self._ensure_sandbox()
            try:
                result = sandbox.commands.run(
                    cmd=command,
                    timeout=timeout,
                )
                output = ""
                if result.stdout:
                    output += result.stdout
                if result.stderr:
                    output += result.stderr

                return ExecuteResponse(
                    exit_code=result.exit_code or 0,
                    output=output[:100000],
                    truncated=len(output) > 100000,
                )
            except Exception as e:
                logger.error(f"E2B command execution failed: {e}")
                return ExecuteResponse(exit_code=1, output=str(e), truncated=False)

    def upload_files(self, files: List[Tuple[str, bytes]]) -> List[FileUploadResponse]:
        """Upload files to the E2B sandbox"""
        with self._lock:
            sandbox = self._ensure_sandbox()
            results = []
            for path, content in files:
                try:
                    sandbox.files.write(path, content)
                    results.append(FileUploadResponse(path=path, error=None, size=len(content)))
                    logger.debug(f"Uploaded to E2B: {path}")
                except Exception as e:
                    logger.error(f"E2B upload failed for {path}: {e}", exc_info=True)
                    results.append(FileUploadResponse(path=path, error=str(e), size=len(content)))
            return results

    def download_files(self, paths: List[str]) -> List[FileDownloadResponse]:
        """Download files from the E2B sandbox"""
        with self._lock:
            sandbox = self._ensure_sandbox()
            results = []
            for path in paths:
                try:
                    content = bytes(sandbox.files.read(path, format="bytes"))
                    results.append(FileDownloadResponse(path=path, content=content, error=None))
                    logger.debug(f"Downloaded from E2B: {path}")
                except Exception as e:
                    logger.error(f"E2B download failed for {path}: {e}")
                    results.append(FileDownloadResponse(path=path, content=None, error=str(e)))
            return results

    @property
    def id(self) -> str:
        return self._sandbox_id or "e2b-sandbox"

    def close(self) -> None:
        """Close the E2B sandbox"""
        with self._lock:
            if not self._sandbox:
                return
            try:
                self._sandbox.kill()
                logger.info(f"E2B sandbox terminated: {self._sandbox_id}")
            except Exception as e:
                logger.error(f"Error closing E2B sandbox: {e}")
            finally:
                self._sandbox = None
                self._initialized = False
                self._sandbox_id = None
