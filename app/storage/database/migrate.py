# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""显式选择 SQL 真源的状态/升级命令，不回显连接串。

Explicit status/upgrade commands for the SQL source of truth without echoing connection strings.
"""
import argparse
import json
import os
from pathlib import Path

from sqlalchemy import URL, create_engine

from app.storage.database.migrator import Migrator, MigrationError
from app.config.connections import database_config, load_connection_document


def main():
    parser = argparse.ArgumentParser(description="ThinkReel SQL 初始化与版本升级")
    parser.add_argument("action", choices=["status", "upgrade"])
    parser.add_argument("--backend", choices=["sqlite", "rds", "config"], default="sqlite")
    parser.add_argument("--data-dir", type=Path, default=Path(os.getenv("DATA_DIR", "data")))
    parser.add_argument("--url-env", help="默认 DATABASE_URL；config 后端为 CONFIG_DATABASE_URL")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--config", type=Path, help="本地连接配置 YAML；默认 CONFIG 或 studio.yaml")
    args = parser.parse_args()
    database = None
    engine = None
    try:
        if args.backend == "sqlite":
            file = args.data_dir.resolve() / "studio.sqlite3"
            if args.action == "upgrade":
                file.parent.mkdir(parents=True, exist_ok=True)
            engine = create_engine(URL.create("sqlite", database=str(file)), connect_args={"timeout": 30})
            tool = Migrator(engine, "sqlite", args.manifest)
            if args.action == "status" and not file.exists():
                versions = [dict(version=item["version"], applied=False, checksum=item["checksum"])
                            for item in tool.versions]
                print(json.dumps({"backend": args.backend, "initialized": False, "versions": versions}, indent=2))
                return
        else:
            from app.storage.database.client import Database, missing_database
            config = database_config(load_connection_document(args.config),
                                     config_store=args.backend == "config", url_env=args.url_env)
            database = Database.from_config(config, create_schema=False)
            engine = database.engine
            tool = Migrator(engine, manifest=args.manifest)
            if args.action == "upgrade":
                database.ensure_database()
            else:
                try:
                    tool.status()
                except Exception as exc:
                    if not missing_database(exc):
                        raise
                    versions = [dict(version=item["version"], applied=False, checksum=item["checksum"])
                                for item in tool.versions]
                    print(json.dumps({"backend": args.backend, "initialized": False, "versions": versions}, indent=2))
                    return
        completed = tool.upgrade() if args.action == "upgrade" else []
        print(json.dumps({"backend": args.backend, "completed": completed, "versions": tool.status()},
                         ensure_ascii=False, indent=2))
    except MigrationError as exc:
        parser.exit(1, f"SQL {args.action} 失败：{exc}\n")
    except Exception as exc:
        # SQLAlchemy 异常可能带连接信息、SQL 和参数，不输出异常正文。
        # SQLAlchemy exceptions may include connection details, SQL and parameters; do not print their
        # bodies.
        parser.exit(1, f"SQL {args.action} 失败（{type(exc).__name__}）；请检查连接、版本清单及数据库历史。\n")
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    main()
