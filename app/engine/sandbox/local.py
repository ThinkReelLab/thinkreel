# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel


"""local sandbox backend"""
import os
import shutil
import subprocess
import tempfile
from typing import List, Tuple, Optional

from deepagents.backends.protocol import ExecuteResponse, FileDownloadResponse
from deepagents.backends.sandbox import BaseSandbox

from app.engine.sandbox.schema import FileUploadResponse
from app.engine.utility.logger import logger


class _AwaitableExecuteResponse(ExecuteResponse):
    def __await__(self):
        async def _wrap():
            return self
        return _wrap().__await__()


class _AwaitableResultList(list):
    def __await__(self):
        async def _wrap():
            return self
        return _wrap().__await__()


class LocalSandbox(BaseSandbox):
    """
    local sandbox

    Execute commands in the local directory for development and testing environments.
    """

    def __init__(
            self,
            workspace_dir: Optional[str] = None,
            cleanup_on_close: bool = True,
            default_timeout: int = 300
    ):
        resolved = workspace_dir or tempfile.mkdtemp(prefix="sandbox_")
        self.workspace_dir = os.path.abspath(os.path.expanduser(resolved))
        self.cleanup_on_close = cleanup_on_close
        self.default_timeout = default_timeout
        self._id = f"local-{os.path.basename(self.workspace_dir)}"
        os.makedirs(self.workspace_dir, exist_ok=True)
        logger.info(f"LocalSandboxBackend initialized with workspace: {self.workspace_dir}")

    def _resolve_workspace_path(self, path: str) -> str:
        normalized = os.path.normpath(path)

        # Convert absolute paths into workspace-relative paths.
        if os.path.isabs(normalized):
            normalized = os.path.relpath(normalized, self.workspace_dir)

        # Treat workspace root as a valid target; callers will handle dir/file checks.
        if normalized in {"", "."}:
            candidate = self.workspace_dir
        else:
            if normalized.startswith(".."):
                raise ValueError(f"Path escapes workspace: {path}")
            candidate = os.path.join(self.workspace_dir, normalized)

        # Prevent escaping via symlinks/.. by checking real paths.
        workspace_real = os.path.realpath(self.workspace_dir)
        candidate_real = os.path.realpath(candidate)
        if os.path.commonpath([workspace_real, candidate_real]) != workspace_real:
            raise ValueError(f"Path escapes workspace: {path}")

        return candidate

    def execute(self, command: str, timeout: Optional[int] = None) -> ExecuteResponse:
        """execute command in the local directory"""
        timeout = timeout or self.default_timeout
        try:
            process = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                cwd=self.workspace_dir,
                env={k: v for k, v in os.environ.items()
                     if k in {"PATH", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT"}},
                timeout=timeout,
            )
            output = process.stdout.decode("utf-8", errors="replace") + process.stderr.decode("utf-8", errors="replace")
            truncated = len(output) > 100000
            if truncated:
                output = output[:100000] + "\n...[output truncated]..."
            return _AwaitableExecuteResponse(
                exit_code=process.returncode or 0,
                output=output,
                truncated=truncated,
            )
        except subprocess.TimeoutExpired:
            return _AwaitableExecuteResponse(
                exit_code=124,
                output=f"Command timeout after {timeout}s",
                truncated=False,
            )
        except Exception as e:
            logger.error(f"Command execution failed: {e}")
            return _AwaitableExecuteResponse(exit_code=1, output=str(e), truncated=False)

    def upload_files(self, files: List[Tuple[str, bytes]]) -> List[FileUploadResponse]:
        """upload files to the local directory"""
        results = _AwaitableResultList()
        for path, content in files:
            full_path = self._resolve_workspace_path(path)

            try:
                os.makedirs(os.path.dirname(full_path), exist_ok=True)
                with open(full_path, "wb") as f:
                    f.write(content)
                results.append(FileUploadResponse(path=path, error=None, size=len(content)))
                logger.debug(f"Uploaded file: {path} ({len(content)} bytes)")
            except Exception as e:
                logger.error(f"Failed to upload {path}: {e}")
                results.append(FileUploadResponse(path=path, error=str(e)))
        return results

    def download_files(self, paths: List[str]) -> List[FileDownloadResponse]:
        """download files from the local directory"""
        results = _AwaitableResultList()
        for path in paths:
            full_path = self._resolve_workspace_path(path)

            try:
                if not os.path.exists(full_path):
                    raise FileNotFoundError(f"File not found: {path}")
                if not os.path.isfile(full_path):
                    raise IsADirectoryError(f"Path is a directory: {path}")

                with open(full_path, "rb") as f:
                    content = f.read()
                results.append(FileDownloadResponse(path=path, content=content, error=None))
                logger.debug(f"Downloaded file: {path} ({len(content)} bytes)")
            except Exception as e:
                logger.error(f"Failed to download {path}: {e}")
                results.append(FileDownloadResponse(path=path, content=None, error=str(e)))
        return results

    @property
    def id(self) -> str:
        return self._id

    async def close(self) -> None:
        if self.cleanup_on_close and os.path.exists(self.workspace_dir):
            shutil.rmtree(self.workspace_dir, ignore_errors=True)
            logger.info(f"Cleaned up workspace: {self.workspace_dir}")
