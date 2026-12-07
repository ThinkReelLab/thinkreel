# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""本地入口，与 MySQL 复用同一 SQLAlchemy 字段和事务契约。

Local entry point sharing SQLAlchemy fields and transaction contracts with MySQL.
"""
from sqlalchemy import URL

from app.storage.errors import Conflict as Conflict
from app.storage.database.client import Database


class Storage(Database):
    def __init__(self, path):
        self.path = str(path)
        super().__init__(URL.create("sqlite", database=self.path), create_schema=True,
                         connect_args={"timeout": 30})
        with self.engine.connect() as db:
            db.exec_driver_sql("PRAGMA journal_mode=WAL")
