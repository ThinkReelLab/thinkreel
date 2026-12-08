# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""config module"""
import os
from pathlib import Path
from typing import Optional, Dict, Any, List, Union, Literal

import yaml
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field, model_validator

from app.engine.utility.config import _merge_configs


from app.model.runtime import RuntimeModelConfig as ModelConfig


class SandboxConfig(BaseModel):
    """sandbox config"""
    type: Literal["local", "daytona", "e2b", "volc"] = Field(default=None,
                                                     description="沙箱类型: local/modal/daytona/e2b")
    workspace_dir: str = Field(default=None, description="工作目录")
    timeout: int = Field(default=300, description="命令执行超时(秒)")
    block_network: bool = Field(default=False, description="是否阻止网络访问")
    daytona_api_key: Optional[str] = Field(default=None, description="Daytona API 密钥")
    daytona_base_url: Optional[str] = Field(default=None, description="Daytona API 地址")
    e2b_api_key: Optional[str] = Field(default=None, description="E2B API 密钥")

    sandbox_expire_time: Optional[int] = Field(default=None, description="容器的过期时间")
    # 云沙箱需要的配置
    access_key: Optional[str] = Field(default=None, description="access key")
    secret_key: Optional[str] = Field(default=None, description="secret key")
    region: Optional[str] = Field(default=None, description="region")
    func_id: Optional[str] = Field(default=None, description="云沙箱函数ID")
    sandbox_image_id: Optional[str] = Field(default=None, description="云沙箱镜像ID")
    sandbox_base_url: Optional[str] = Field(default=None,description="沙箱应用的baseurl")

    # 多租配置
    account_id: Optional[str] = Field(default=None, description="账号ID")
    sub_account_id: Optional[str] = Field(default=None, description="子账号ID")
    credential: Optional[str] = Field(default=None, description="临时凭证 JSON 字符串")

    # 需要mount的目录
    tos_mount_points: Optional[list[dict]] = Field(default=None, description="tos mount配置")
    envs: Optional[dict] = Field(default=None, description="沙箱容器的环境变量")
    forbidden_keys: Optional[list] = Field(default=None, description="沙箱不允许获取的key列表")

    @model_validator(mode='after')
    def validate_workspace(self):
        if "local" == self.type and self.workspace_dir:
            os.makedirs(self.workspace_dir, exist_ok=True)
        return self


class CheckpointConfig(BaseModel):
    """checkpoint config"""
    type: Literal["memory", "sqlite", "custom"] = Field(default="memory", description="检查点类型；custom 需注入 checkpointer")
    path: Optional[str] = Field(default=None, description="检查点路径")


class SkillConfig(BaseModel):
    """skills config"""
    directories: List[str] = Field(default_factory=list, description="技能目录列表")
    auto_load: bool = Field(default=True, description="是否自动加载技能")


class SubagentConfig(BaseModel):
    """subagent config"""
    name: str = Field(..., description="子智能体名称")
    description: str = Field(..., description="子智能体描述")
    system_prompt: str = Field(..., description="子智能体系统提示词")
    tools: List[str] = Field(default_factory=list, description="子智能体工具列表")
    model: Optional[ModelConfig] = Field(default=None, description="子智能体专用模型")
    skills_dirs: Optional[List[str]] = Field(default=None, description="子智能体专用技能目录")


class MemoryConfig(BaseModel):
    """memory config"""
    type: str = Field(default="memory", description="memory/sqlite/postgres")
    path: Optional[str] = Field(default=None, description="SQLite 数据库路径")
    thread_id: Optional[str] = Field(default=None, description="会话线程 ID")


class HITLConfig(BaseModel):
    """Human-in-the-Loop config"""
    enabled: bool = Field(default=False, description="是否启用 HITL")
    interrupt_on: Dict[str, bool] = Field(
        default_factory=lambda: {
            "write_file": True,
            "edit_file": True,
            "execute_command": True,
            "read_file": False,
        }
    )


class AgentConfig(BaseModel):
    """Agent config"""
    model: ModelConfig = Field(default_factory=ModelConfig)
    sandbox: SandboxConfig = Field(default_factory=SandboxConfig)
    checkpoint: CheckpointConfig = Field(default_factory=CheckpointConfig)
    skills: SkillConfig = Field(default_factory=SkillConfig)
    subagents: List[Union[SubagentConfig, Dict[str, Any]]] = Field(
        default_factory=list, description="子智能体配置列表"
    )
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    hitl: HITLConfig = Field(default_factory=HITLConfig)
    system_prompt: Optional[str] = Field(default=None, description="自定义系统提示词")
    extra_tools: List[str] = Field(default_factory=list, description="额外工具模块路径")
    tools: List[BaseTool] = Field(default=[], description="工具列表")
    middlewares: List[Any] = Field(default_factory=list, description="中间件列表")
    runnable_config: Optional[RunnableConfig] = Field(default=None, description="运行配置")

    @classmethod
    def from_yaml(cls, path: str) -> "AgentConfig":
        """load config from yaml file"""
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return cls(**data)

    @classmethod
    def from_env(cls) -> "AgentConfig":
        """load config from environment variables"""
        return cls(
            model=ModelConfig(
                api_key=os.environ.get("MODEL_API_KEY", None),
                model=os.environ.get("MODEL_ID", None),
            ),
            sandbox=SandboxConfig(
                daytona_api_key=os.environ.get("DAYTONA_API_KEY", None),
                daytona_base_url=os.environ.get("DAYTONA_BASE_URL", None),
                e2b_api_key=os.environ.get("E2B_API_KEY", None),
                func_id=os.environ.get("VOLCENGINE_SANDBOX_FUNCID", None),
            ),
        )

    @classmethod
    def from_yaml_and_env(cls, path: str) -> "AgentConfig":
        """load config from yaml file and environment variables"""
        config_yaml = cls.from_yaml(path)
        config_env = cls.from_env()
        return _merge_configs(config_yaml, config_env)

    def to_dict(self) -> Dict[str, Any]:
        """convert config to dict"""
        return self.model_dump(exclude_none=True)


def load_agent_default_config() -> AgentConfig:
    """load agent default config"""
    config_dir = Path(__file__).parent.parent / "configs"
    return AgentConfig.from_yaml_and_env(f"{config_dir}/default.yaml")
