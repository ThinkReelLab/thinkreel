# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Cloud sandbox backend implementation."""
import functools
import json
import os
import threading
import time
from typing import Optional, Tuple

import tos
import volcenginesdkcore
import volcenginesdkvefaas
from agent_sandbox import Sandbox, ResponseShellCommandResult, ResponseFileUploadResult
from agent_sandbox.core import ApiError
from deepagents.backends.protocol import ExecuteResponse, FileDownloadResponse, FileUploadResponse, WriteResult
from deepagents.backends.sandbox import BaseSandbox
from volcenginesdkcore.rest import ApiException
from volcenginesdkvefaas import CreateSandboxResponse, KillSandboxRequest, InstanceImageInfoForCreateSandboxInput, \
    InstanceTosMountConfigForCreateSandboxInput, TosMountPointForCreateSandboxInput, SetSandboxTimeoutRequest, \
    DescribeSandboxResponse, DescribeSandboxRequest, GetFunctionRequest, GetFunctionResponse
from volcenginesdkvefaas.models import CreateSandboxRequest

from app.engine.sandbox.schema import TosMountPoint
from app.engine.utility.logger import logger


class VolcSandbox(BaseSandbox):
    """Cloud sandbox backend with remote execution and file access."""

    # 沙箱状态
    _STATE_NONE = "none"  # 未创建
    _STATE_CREATING = "creating"  # 创建中
    _STATE_RUNNING = "running"  # 运行中
    _STATE_EXPIRED = "expired"  # 已过期

    def __init__(
            self,
            access_key: Optional[str] = None,
            secret_key: Optional[str] = None,
            region: Optional[str] = None,
            func_id: Optional[str] = None,
            sandbox_image_id: Optional[str] = None,
            sandbox_base_url: Optional[str] = None,
            tos_mount_points: Optional[list[TosMountPoint]] = None,
            # minutes
            sandbox_expire_time: int = 3,
            cmd_timeout: int = 10,
            update_expire_time_on_access: bool = True,
            sandbox_id: Optional[str] = None,
            envs: Optional[dict] = None,
            workspace_dir: Optional[str] = None,
            mask_keys: Optional[list[str]] = None,
            account_id: Optional[str] = None,
            sub_account_id: Optional[str] = "",
            credential: Optional[str] = None,
    ):
        """
        Initialize the cloud sandbox backend.

        Args:
            access_key (str, optional): Access key. Defaults to None.
            secret_key (str, optional): Secret key. Defaults to None.
            region (str, optional): Service region.
            timeout: Command timeout in seconds
            sub_account_id: 子账号ID，写入环境变量并用于 credential 文件路径
            credential: 临时凭证 JSON 字符串，写入沙箱 /root/.ssh/${sub_account_id}_sts

        """
        # 配置 AK/SK 和区域，请确保您已获取鉴权信息，并已填入替换
        self._region = region or os.getenv("VOLCENGINE_REGION")
        configuration = volcenginesdkcore.Configuration()
        configuration.ak = access_key or os.getenv("VOLCENGINE_SANDBOX_AK")
        configuration.sk = secret_key or os.getenv("VOLCENGINE_SANDBOX_SK")
        configuration.region = self._region
        configuration.custom_bootstrap_region = [self._region] if self._region else None
        volcenginesdkcore.Configuration.set_default(configuration)
        api_client = volcenginesdkcore.ApiClient(configuration)
        self._lock = threading.RLock()
        self._account_id = account_id
        self._sub_account_id = sub_account_id
        self._credential = credential

        # 异步创建相关状态（受 self._lock 保护）
        self._mask_keys = []
        self._envs = envs or {}
        if self._account_id:
            self._envs["VOLCENGINE_ACCOUNT_ID"] = self._account_id
        if self._sub_account_id:
            self._envs["SUB_ACCOUNT_ID"] = self._sub_account_id
        for mask_key in mask_keys or []:
            if mask_key:
                self._mask_keys.append(mask_key)
            if mask_key in self._envs and self._envs[mask_key]:
                self._mask_keys.append(self._envs[mask_key])
        self._sandbox_state: str = self._STATE_NONE
        self._sandbox_ready = threading.Event()
        self._create_error: Optional[BaseException] = None
        self._create_thread: Optional[threading.Thread] = None
        self._sandbox_base_url = sandbox_base_url or os.getenv('VOLCENGINE_SANDBOX_GATEWAY')
        self._workspace_dir = workspace_dir
        self._tos_client = tos.TosClientV2(
            ak=access_key or os.getenv("VOLCENGINE_SANDBOX_AK"),
            sk=secret_key or os.getenv("VOLCENGINE_SANDBOX_SK"),
            endpoint=os.getenv("VOLCENGINE_TOS_ENDPOINT") or f"tos-{self._region}.volces.com",
            region=self._region
        )
        self._volc_sandbox_client = volcenginesdkvefaas.VEFAASApi(api_client)
        self._func_id = func_id or os.getenv("VOLCENGINE_SANDBOX_FUNCID")
        self._sandbox_expire_time = sandbox_expire_time or 3
        self._last_update_time = time.time()
        self._update_expire_time_on_access = update_expire_time_on_access
        self._cmd_timeout = cmd_timeout
        self._sandbox_image_id = sandbox_image_id
        self._tos_mount_points = tos_mount_points
        self._sandbox_id = sandbox_id
        self._sandbox: Optional[Sandbox] = None
        if not sandbox_id:
            self._create_sandbox()
        elif self._sandbox_exists():
            self._sync_sandbox()
        else:
            self._create_sandbox()

    def _sync_sandbox(self):
        self._sandbox: Sandbox = Sandbox(
            base_url=self._sandbox_base_url,
            headers={
                "Authorization": os.getenv("VOLCENGINE_SANDBOX_GATEWAY_TOKEN"),
                "x-faas-instance-name": self._sandbox_id,
                "accept": "application/json, text/plain, */*"
            }
        )

        # 同步已有沙箱后，标记为运行中
        with self._lock:
            self._sandbox_state = self._STATE_RUNNING
            self._create_error = None
            self._sandbox_ready.set()

    def _create_sandbox(self):
        """异步创建沙箱（立刻返回、后台创建、并发幂等）。

        语义：
        - 未创建/已过期：启动后台线程创建并立刻返回
        - 创建中/运行中：直接返回，不重复创建
        """

        with self._lock:
            if self._sandbox_state in (self._STATE_CREATING, self._STATE_RUNNING):
                return

            # 进入创建中状态，并清理上一轮错误/就绪信号
            self._sandbox_state = self._STATE_CREATING
            self._create_error = None
            self._sandbox_ready.clear()

            def _worker() -> None:
                try:
                    request = CreateSandboxRequest(
                        function_id=self._func_id,
                        timeout=self._sandbox_expire_time,
                    )
                    if self._credential:
                        credential_dict = json.loads(self._credential)
                        for k, v in credential_dict.items():
                            self._envs[k] = v
                            # if k: self._mask_keys.append(k)
                            if v:
                                self._mask_keys.append(v)
                    if self._envs:
                        response: GetFunctionResponse = self._volc_sandbox_client.get_function(
                            GetFunctionRequest(
                                id=self._func_id,
                            )
                        )
                        origin_envs = {env.key: env.value for env in response.envs}
                        origin_envs.update(self._envs)
                        request.envs = [
                            {
                                "Key": k,
                                "Value": v,
                            } for k, v in origin_envs.items()
                        ]
                    if self._sandbox_image_id is not None:
                        request.instance_image_info = InstanceImageInfoForCreateSandboxInput(
                            id=self._sandbox_image_id,
                            port=8080,
                            command="/opt/gem/run.sh"
                        )
                    if self._tos_mount_points:
                        mount_points = []
                        for mount_point in self._tos_mount_points:
                            tos_dir = mount_point.mount_tos_path.strip("/") + "/"
                            self._tos_client.put_object(mount_point.mount_tos_bucket, tos_dir)
                            mount_points.append(TosMountPointForCreateSandboxInput(
                                bucket_path=mount_point.mount_tos_path,
                                local_mount_path=mount_point.mount_local_path,
                            )
                            )
                        request.instance_tos_mount_config = InstanceTosMountConfigForCreateSandboxInput(
                            enable=True,
                            tos_mount_points=mount_points
                        )

                    start = time.time()
                    response: CreateSandboxResponse = self._volc_sandbox_client.create_sandbox(request)
                    end = time.time()
                    logger.info(f"Volc sandbox create time: {end - start}")

                    sandbox_id = response.sandbox_id
                    sandbox = Sandbox(
                        base_url=self._sandbox_base_url,
                        headers={
                            "Authorization": os.getenv("VOLCENGINE_SANDBOX_GATEWAY_TOKEN"),
                            "x-faas-instance-name": sandbox_id,
                            "accept": "application/json, text/plain, */*"
                        }
                    )
                    with self._lock:
                        self._sandbox_id = sandbox_id
                        self._sandbox = sandbox
                        self._sandbox_state = self._STATE_RUNNING
                        self._create_error = None

                    # 写入 credential 到沙箱文件
                    if self._credential:
                        result = self.update_credential(self._credential)
                        if result.error:
                            raise RuntimeError("写入沙箱凭证失败")
                except BaseException as e:
                    logger.error("Volc sandbox 异步创建失败", exc_info=e)
                    with self._lock:
                        # 创建失败视为未创建，允许后续重试
                        self._create_error = e
                        self._sandbox_id = None
                        self._sandbox = None
                        self._sandbox_state = self._STATE_NONE
                finally:
                    self._sandbox_ready.set()

            self._create_thread = threading.Thread(
                target=_worker,
                name="VolcSandboxCreateWorker",
                daemon=True,
            )
            self._create_thread.start()

    def _wait_sandbox_ready(self, timeout: float = 30.0) -> None:
        """等待沙箱创建就绪（无副作用）。

        - 若已创建成功：立刻返回
        - 若创建中：等待最多 timeout 秒
        - 其它状态（未创建/已过期）：立刻返回
        """

        with self._lock:
            state = self._sandbox_state
            err = self._create_error
            ready = self._sandbox_ready.is_set()

        if state == self._STATE_RUNNING and ready and err is None:
            return

        if state != self._STATE_CREATING:
            return

        if not self._sandbox_ready.wait(timeout=timeout):
            return

        with self._lock:
            if self._sandbox_state == self._STATE_RUNNING and self._create_error is None:
                return
            if self._create_error is not None:
                raise RuntimeError("Volc sandbox 创建失败") from self._create_error

    def _sandbox_exists(self) -> bool:
        # 创建中时，不做远端检查（避免把“创建中”误判成“不存在”并产生副作用）
        with self._lock:
            if self._sandbox_state == self._STATE_CREATING or not self._sandbox_id:
                return False
        try:
            response: DescribeSandboxResponse = self._volc_sandbox_client.describe_sandbox(DescribeSandboxRequest(
                function_id=self._func_id,
                sandbox_id=self._sandbox_id
            ))
            # if response.status != 'Ready':
            if response.status == 'Terminating':
                self._sandbox_state = self._STATE_EXPIRED
                return False
            return True
        except ApiException as e:
            self._sandbox_state = self._STATE_EXPIRED
            if e.status == 404:
                return False
            else:
                logger.error(f"desc sandbox error: {e}")
                return False
        except Exception as e:
            self._sandbox_state = self._STATE_EXPIRED
            logger.error(f"desc sandbox error: {e}")
            return False

    def _ensure_sandbox(self, force_check=False) -> Sandbox:
        """Ensure the sandbox exists"""
        now = time.time()
        if (not force_check and self._sandbox_state == self._STATE_RUNNING and
                now - self._last_update_time < 60):
            return self._sandbox
        if self._sandbox_exists():
            if self._sandbox is None and self._sandbox_id:
                self._sync_sandbox()
            return self._sandbox

        # 不存在：可能是未创建/创建中/已过期
        self._create_sandbox()
        # 创建是异步的：等待创建完成一段时间
        self._wait_sandbox_ready(timeout=30.0)

        if self._sandbox is None:
            # 若仍未就绪，交给调用方处理（此处保持最小副作用）
            raise TimeoutError("Volc sandbox 尚未就绪")
        return self._sandbox

    @staticmethod
    def update_expire_time(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            this = args[0]
            this._update_expire_time()
            this._ensure_sandbox()
            result, ex = func(*args, **kwargs)
            if VolcSandbox._is_instance_not_found_error(ex):
                logger.error(f"still expired after ensure method: {ex}")
                this._ensure_sandbox(force_check=True)
                result, ex = func(*args, **kwargs)
                if ex is not None:
                    logger.error(f"failed again after twice ensure: {ex}")
            return result

        return wrapper

    def _do_mask_keys(self, result: str | bytes):
        if isinstance(result, bytes):
            return result
        else:
            for key in self._mask_keys:
                result = result.replace(key, key[:4] + "******")
            return result

    def _update_expire_time(self):
        if not self._update_expire_time_on_access:
            return
        now = time.time()
        # 为避免频繁修改，每60秒最多一次更新
        if now - self._last_update_time < 60:
            return
        try:
            self._volc_sandbox_client.set_sandbox_timeout(
                SetSandboxTimeoutRequest(
                    function_id=self._func_id,
                    sandbox_id=self._sandbox_id,
                    timeout=self._sandbox_expire_time,
                )
            )
            # 沙箱更新过期时间的时候，就算是已经终止中，也能更新成功，所以更新后需要再判断一下，沙箱到底存在不存在
            if self._sandbox_exists():
                self._last_update_time = now
        except ApiException as e:
            if e.status == 404:
                logger.warning(f"sandbox expired, set timeout failed: {e}")
                return
            logger.error(f"set sandbox timeout error: {e}")
        except Exception as e:
            logger.error(f"set sandbox timeout error: {e}")

    @staticmethod
    def _is_instance_not_found_error(e: BaseException) -> bool:
        if not e:
            return False
        if not isinstance(e, ApiError) or e.status_code != 404:
            return False
        msg = str(e)
        instance_not_found_code = os.getenv("SANDBOX_INSTANCE_NOT_FOUND_CODE") or "instance_not_found"
        if instance_not_found_code in msg:
            return True
        return False

    @update_expire_time
    def execute(self, command: str, timeout: Optional[int] = None) -> Tuple[ExecuteResponse, Exception | None]:
        """Execute a command in the sandbox."""
        try:
            with self._lock:
                result: ResponseShellCommandResult = self._sandbox.shell.exec_command(
                    exec_dir=self._workspace_dir,
                    command=command,
                    timeout=timeout or self._cmd_timeout
                )
                return ExecuteResponse(
                    exit_code=result.data.exit_code or 0,
                    output=self._do_mask_keys(result.data.output)[:100000],
                    truncated=len(result.data.output) > 100000,
                ), None
        except Exception as e:
            logger.error(f"Volc command execution failed: {e}")
            return ExecuteResponse(exit_code=1, output=str(e), truncated=False), e

    @update_expire_time
    def upload_files(self, files: list[tuple[str, bytes]]) -> Tuple[list[FileUploadResponse], Exception | None]:
        try:
            with self._lock:
                results = []
                for upload_path, file_data in files:
                    response: ResponseFileUploadResult = self._sandbox.file.upload_file(
                        path=upload_path,
                        file=file_data
                    )
                    results.append(FileUploadResponse(
                        path=upload_path,
                        error=response.message if not response.success else None
                    ))
                return results, None
        except Exception as e:
            logger.error(f"Volc file upload failed: {e}")
            return [], e

    @update_expire_time
    def download_files(self, paths: list[str]) -> Tuple[list[FileDownloadResponse], Exception | None]:
        try:
            with self._lock:
                results = []
                for path in paths:
                    response: bytes = b"".join(self._sandbox.file.download_file(path=path))
                    results.append(FileDownloadResponse(
                        path=path,
                        content=self._do_mask_keys(response),
                    ))
                return results, None
        except Exception as e:
            logger.error(f"Volc file download failed: {e}")
            return [], e

    @property
    def id(self) -> str:
        return self._sandbox_id or "Volc-sandbox"

    def update_credential(self, credential: str) -> WriteResult:
        """更新沙箱中的 credential 文件

        Args:
            credential: 临时凭证 JSON 字符串

        Returns:
            WriteResult
        """
        self._credential = credential
        # 凭证可更新；通用 write 遵循“只能创建”协议。
        path = f"/root/.ssh/{self._sub_account_id}_sts"
        result = self._sandbox.file.write_file(file=path, content=credential)
        return WriteResult(path=path) if result.success else WriteResult(error=result.message)

    def close(self) -> None:
        """Close the sandbox."""
        with self._lock:
            if not self._sandbox:
                return
            try:
                kill_request = KillSandboxRequest(function_id=self._func_id, sandbox_id=self._sandbox_id)
                self._volc_sandbox_client.kill_sandbox(kill_request)
                logger.info(f"Volc sandbox terminated: {self._sandbox_id}")
            finally:
                self._sandbox = None
                self._sandbox_id = None
