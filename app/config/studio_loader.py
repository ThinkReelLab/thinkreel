# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""统一配置加载；数据库保存无明文密钥的模型目录和存储配置。

Load unified configuration; store the model catalog and persistence settings without plaintext
secrets.
"""
from app.config.yaml_config_loader import YamlConfigLoader
from app.config.connections import database_config


def load_studio(path):
    document = YamlConfigLoader(path.parent).load(path.name)
    store = document.get("config_store", {})
    source = store.get("source", "yaml")
    if source == "yaml":
        return document
    if source != "database":
        raise ValueError("config_store.source 必须是 yaml 或 database")
    from app.storage.database.client import Database
    database = Database.from_config(database_config(document, config_store=True), create_schema=False)
    try:
        row = database.get("model_configs", store.get("document_id", "active"))
        saved = {key: row[key] for key in ("models", "default_models", "persistence")
                 if row[key] is not None}
        if not isinstance(saved, dict) or not isinstance(saved.get("models"), dict):
            raise ValueError("数据库配置必须包含 models 对象")
        return {**document, **saved,
                # 旧数据库目录没有新模型时，保持其原有最低价规则。
                # Retain the legacy minimum-price rule when an old database catalog lacks new models.
                "default_models": saved.get("default_models", {})}
    finally:
        database.close()
