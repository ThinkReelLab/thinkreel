# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""显式只读原件盘点；不自动删除注册原件、未注册文件或云对象。

Explicit read-only original-file audit; never automatically delete registered originals,
unregistered files or cloud objects.
"""
import argparse
import json
from pathlib import Path

from sqlalchemy import URL, select

from app.config.settings import Settings
from app.storage.database.client import Database
from app.storage.database.schema import blobs, metadata


def audit(client, root):
    referenced, records = set(), {}

    def visit(value):
        if isinstance(value, dict):
            for key in ("blob_id", "source_blob_id"):
                if value.get(key):
                    referenced.add(value[key])
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    # 包括项目、操作、历史产物和失败 outbox，避免只看当前正文。
    # Include projects, operations, historical artifacts and failed outbox entries, not just current
    # content.
    with client.connect(write=False) as db:
        for table in metadata.sorted_tables:
            if table is blobs:
                records = {row["blob_id"]: dict(row) for row in db.execute(select(table)).mappings()}
            else:
                for row in db.execute(select(table)).mappings():
                    visit(dict(row))
    checksums = {record["sha256"] for record in records.values()}
    files = [path for path in Path(root).glob("*/*") if path.is_file()]
    return {"registered": len(records), "referenced": len(referenced),
            "missing_registration": sorted(referenced - records.keys()),
            "unreferenced_registration": sorted(records.keys() - referenced),
            "unregistered_local_files": [str(path) for path in files if path.name not in checksums],
            "missing_local_copy": [id for id, record in records.items()
                                   if not (Path(record.get("root") or root) /
                                           record["sha256"][:2] / record["sha256"]).is_file()],
            "local_bytes": sum(path.stat().st_size for path in files),
            "registered_bytes": sum(record["byte_size"] for record in records.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    settings = Settings(data_dir=args.data_dir, config=args.config)
    config = settings.persistence
    if config.metadata == "rds":
        client = Database.from_config(config.database, create_schema=False)
    else:
        file = settings.data_dir / "studio.sqlite3"
        if not file.is_file():
            raise ValueError("数据库尚未初始化")
        client = Database(URL.create("sqlite", database=str(file)))
    try:
        root = Path(config.media_path or settings.data_dir / "media") / "blobs"
        print(json.dumps(audit(client, root), ensure_ascii=False, indent=2))
    finally:
        client.close()


if __name__ == "__main__":
    main()
