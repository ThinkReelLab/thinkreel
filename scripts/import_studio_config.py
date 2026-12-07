# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""将统一配置的模型目录写入 SQL，凭证仅从环境变量读取。

Write the unified model catalog to SQL; read credentials only from environment variables.
"""
import argparse
from pathlib import Path

from app.config.yaml_config_loader import YamlConfigLoader
from app.storage.database.client import Database
from app.config.connections import database_config, persistence_connections


def main():
    parser = argparse.ArgumentParser(description="初始化或更新 ThinkReel 数据库配置目录")
    parser.add_argument("--config", type=Path, default=Path("config/studio.yaml"))
    parser.add_argument("--url-env", help="覆盖配置数据库 URL 环境变量名")
    parser.add_argument("--id", default="active")
    parser.add_argument("--create-schema", action="store_true")
    parser.add_argument("--include-persistence", action="store_true")
    args = parser.parse_args()
    path = args.config.resolve()
    document = YamlConfigLoader(path.parent).load(path.name)
    if any("endpoint_id" in model or "endpoint_id_env" in model for model in document["models"].values()):
        raise ValueError("请先将每个模型的旧接入点别名改为直接配置 base_url、key_env，再导入数据库")
    fields = ("models", "default_models")
    if args.include_persistence:
        fields += ("persistence",)
    content = {key: document[key] for key in fields if key in document}
    # 保留数据库基线中的旧列；新目录的连接信息均内联在 models 中。
    # Retain legacy baseline columns; new catalog connection details are inline in models.
    content["endpoints"] = {}
    if args.include_persistence:
        content["persistence"] = persistence_connections(document)
    database = Database.from_config(database_config(document, config_store=True, url_env=args.url_env),
                                          create_schema=args.create_schema)
    try:
        try:
            previous = database.get("model_configs", args.id)
        except KeyError:
            previous = None
        revision = previous["revision"] + 1 if previous else 0
        database.save("model_configs", {"id": args.id, "revision": revision, **content},
                      previous["revision"] if previous else None)
        print(f"已保存模型目录：{args.id}，版本 {revision}；重启服务生效")
    finally:
        database.close()


if __name__ == "__main__":
    main()
