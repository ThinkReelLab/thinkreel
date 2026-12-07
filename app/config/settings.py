# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import os
import re
import sys
from pathlib import Path

from app.model.spec import ModelSpec as ModelSpec
from app.model.catalog import ModelCatalog
from app.config.storage_config import StorageConfig
from app.config.connections import persistence_connections
from app.config.env_placeholders import ENV_PLACEHOLDER, resolve_placeholder

ROOT = Path(__file__).resolve().parents[2]


class Settings(ModelCatalog):
    def __init__(self, data_dir=None, mode=None, config=None, persistence=None):
        self.mode = mode or os.getenv("MODE", "mock")
        if self.mode not in {"mock", "real"}:
            raise ValueError("MODE 必须为 mock 或 real")
        default_data = ROOT / "data" if (ROOT / "pyproject.toml").exists() else Path.cwd() / "data"
        self.data_dir = Path(data_dir or os.getenv("DATA_DIR", default_data)).resolve()
        default_config = ROOT / "config/studio.yaml"
        if not default_config.exists():
            default_config = Path(sys.prefix) / "config/studio.yaml"
        config = Path(config or os.getenv("CONFIG", os.getenv("MODEL_CONFIG", default_config))).resolve()
        from app.config.studio_loader import load_studio
        document = load_studio(config)
        self.models = {}
        for key, value in document["models"].items():
            value = dict(value)
            if "endpoint_id" in value or "endpoint_id_env" in value:
                raise ValueError(
                    f"模型 {key} 仍使用旧接入点别名配置；请在模型中直接填写 base_url、key_env，"
                    "并将方舟 ep-* ID 填入 model。数据库配置源请重新导入更新后的 YAML。")
            env_prefix = re.sub(r"[^A-Z0-9_]", "_", key.upper())
            env = value.get("model_env") or f"{env_prefix}_MODEL"
            value["model_env"] = env
            configured = value.get("model")
            if isinstance(configured, str) and "${" in configured:
                value["model"] = resolve_placeholder(configured)
                value["model_env"] = ENV_PLACEHOLDER.fullmatch(configured).group(1)
            elif os.getenv(env):
                value["model"] = os.environ[env]
            for field in ("base_url", "key_env"):
                if field in value:
                    value[field] = resolve_placeholder(value[field])
            self.models[key] = ModelSpec.model_validate(value)
        super().__init__(self.models, self.mode, document.get("default_models"))
        self.persistence = StorageConfig.model_validate(
            persistence if persistence is not None else persistence_connections(document))
        self.api_token = os.getenv("API_TOKEN", "")
        self.max_inflight_projects = int(os.getenv("MAX_INFLIGHT_PROJECTS", "2"))
        if not 1 <= self.max_inflight_projects <= 4:
            raise ValueError("项目并发任务上限必须在 1–4 之间")
        self.max_inflight_images = int(os.getenv("MAX_INFLIGHT_IMAGES", "3"))
        if not 1 <= self.max_inflight_images <= 8:
            raise ValueError("图片并发任务上限必须在 1–8 之间")
        self.max_inflight_videos = int(os.getenv("MAX_INFLIGHT_VIDEOS", "4"))
        if not 1 <= self.max_inflight_videos <= 20:
            raise ValueError("视频并发任务上限必须在 1–20 之间")
        self.chat_recursion_limit = int(os.getenv("CHAT_RECURSION_LIMIT") or "1000")
        if not 60 <= self.chat_recursion_limit <= 1000:
            raise ValueError("对话步骤上限必须在 60–1000 之间")
