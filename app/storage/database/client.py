# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""共用 SQLAlchemy 实体适配；业务规范与正文分流在 Service/Repository。

Shared SQLAlchemy entity adapter; Service/Repository handles business normalization and content
routing.
"""
from contextlib import contextmanager
from decimal import Decimal
import re

from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.engine import make_url

from app.storage.errors import Conflict
from app.storage.database.migrator import Migrator, MigrationError
from app.storage.database.schema import ENTITIES, business_key


def missing_database(exc):
    args = getattr(getattr(exc, "orig", None), "args", ())
    return isinstance(exc, OperationalError) and bool(args) and args[0] == 1049


def valid_field(key):
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", key):
        raise ValueError("无效文档字段")
    return key


class Database:
    def __init__(self, url, create_schema=False, **engine_options):
        url = make_url(url)
        if "db_psm" in url.query:
            try:
                from bytedmysql import sqlalchemy_init
            except ImportError as exc:
                raise ImportError("db_psm 模式需要内部 bytedmysql 包；普通 MySQL 使用 mysql+pymysql") from exc
            sqlalchemy_init()
        self._engine_options = {"pool_pre_ping": True, "pool_recycle": 1800, **engine_options}
        self.engine = create_engine(url, **self._engine_options)
        if self.engine.dialect.name not in {"sqlite", "mysql"}:
            self.engine.dispose()
            raise ValueError("仅支持 SQLite/MySQL 8.0")
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def configure_sqlite(connection, record):
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("PRAGMA busy_timeout=30000")
        if create_schema:
            try:
                self.create_schema()
            except BaseException:
                self.engine.dispose()
                raise

    @classmethod
    def from_config(cls, config, *, create_schema=None):
        url = config.connection_url()
        return cls(url, config.create_schema if create_schema is None else create_schema,
                   **config.engine_options(url))

    def create_schema(self):
        self.ensure_database()
        Migrator(self.engine).upgrade()

    def ensure_database(self):
        if self.engine.dialect.name != "mysql":
            return
        url = self.engine.url
        if not url.database:
            raise MigrationError("MySQL 连接必须指定 database")
        try:
            with self.engine.connect():
                pass
        except OperationalError as exc:
            if not missing_database(exc):
                raise
        else:
            return
        if "db_psm" in url.query:
            raise MigrationError("db_psm 连接需先通过数据库平台创建目标库")
        server = create_engine(url._replace(database=None), **self._engine_options)
        try:
            identifier = "`" + url.database.replace("`", "``") + "`"
            with server.begin() as db:
                db.exec_driver_sql(
                    f"CREATE DATABASE IF NOT EXISTS {identifier} DEFAULT CHARACTER SET utf8mb4",
                    execution_options={"no_parameters": True})
        finally:
            server.dispose()

    @contextmanager
    def connect(self, *, write=True):
        with self.engine.connect() as db:
            try:
                if write and self.engine.dialect.name == "sqlite":
                    db.exec_driver_sql("BEGIN IMMEDIATE")
                else:
                    db.begin()
                    if self.engine.dialect.name == "sqlite":
                        db.exec_driver_sql("BEGIN")
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def table(collection):
        try:
            return ENTITIES[collection]
        except KeyError:
            raise ValueError(f"未定义的实体集合：{collection}") from None

    def predicate(self, collection, id=None):
        table = self.table(collection)
        key = business_key(table)
        return key == id if id is not None else key.is_not(None)

    @staticmethod
    def decode(row, table):
        body = {key: (float(value) if isinstance(value, Decimal) else value)
                for key, value in row.items() if key != "id"}
        body["id"] = row[table.info["business_id"]]
        return body

    def get(self, collection, id, *, db=None, lock=False):
        statement = select(self.table(collection)).where(self.predicate(collection, id))
        if lock and self.engine.dialect.name == "mysql":
            statement = statement.with_for_update()
        if db is None:
            with self.connect(write=False) as connection:
                return self._one(connection, statement, id, self.table(collection))
        return self._one(db, statement, id, self.table(collection))

    def _one(self, db, statement, id, table):
        row = db.execute(statement).mappings().first()
        if row is None:
            raise KeyError(id)
        return self.decode(row, table)

    def get_many(self, collection, ids, *, db=None):
        table = self.table(collection)
        ids = list(dict.fromkeys(ids))
        if not ids:
            return {}
        if db is None:
            with self.connect(write=False) as connection:
                return self.get_many(collection, ids, db=connection)
        result = {}
        for start in range(0, len(ids), 200):
            statement = select(table).where(self.predicate(collection), business_key(table).in_(ids[start:start + 200]))
            result.update({row[table.info["business_id"]]: self.decode(row, table)
                           for row in db.execute(statement).mappings()})
        return result

    def field(self, table, key):
        valid_field(key)
        if key == "id":
            return business_key(table)
        if key in table.c:
            return table.c[key]
        raise ValueError(f"{table.name} 未定义字段：{key}")

    def query(self, collection, *, filters=None, prefix=None, after=None, limit=None,
              offset=None, order_by=None, cursor=None, before_index=None, after_index=None,
              index_field="message_index", db=None):
        table = self.table(collection)
        identity = business_key(table)
        statement = select(table).where(self.predicate(collection))
        for key, value in (filters or {}).items():
            expression = self.field(table, key)
            statement = statement.where(expression.is_(None) if value is None else expression == value)
        if prefix is not None:
            statement = statement.where(identity >= prefix, identity < prefix + "\uffff")
        if after is not None:
            statement = statement.where(identity > after)
        order = order_by or [("id", "asc")]
        if cursor is not None:
            if order not in ([("created_at", "desc"), ("id", "desc")],
                             [("updated_at", "desc"), ("id", "desc")]):
                raise ValueError("游标要求时间和 ID 倒序")
            key, _ = order[0]
            time, id = cursor
            statement = statement.where((table.c[key] < time) |
                                        ((table.c[key] == time) & (identity < id)))
        for value, operator in ((after_index, "after"), (before_index, "before")):
            if value is not None:
                expression = self.field(table, index_field)
                statement = statement.where(expression > value if operator == "after" else expression < value)
        for key, direction in order:
            if direction not in {"asc", "desc"}:
                raise ValueError("无效排序方向")
            expression = self.field(table, key)
            statement = statement.order_by(expression.desc() if direction == "desc" else expression.asc())
        if limit is not None:
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                raise ValueError("分页大小必须为正整数")
            statement = statement.limit(limit)
        if offset is not None:
            if not isinstance(offset, int) or offset < 0:
                raise ValueError("分页偏移必须为非负整数")
            statement = statement.offset(offset)
        if db is None:
            with self.connect(write=False) as connection:
                return [self.decode(row, table) for row in connection.execute(statement).mappings()]
        return [self.decode(row, table) for row in db.execute(statement).mappings()]

    def list(self, collection):
        return self.query(collection)

    def write(self, db, collection, body, expected=None):
        table = self.table(collection)
        body = dict(body)
        body.setdefault("revision", 0)
        key = table.info["business_id"]
        if key in body and body[key] != body["id"]:
            raise ValueError("业务标识与 id 不一致")
        body[key] = body["id"]
        unknown = set(body) - set(table.c.keys())
        if unknown:
            raise ValueError(f"{table.name} 未定义字段：{', '.join(sorted(unknown))}")
        values = {name: body[name] for name in table.c.keys() if name != "id" and name in body}
        for column in table.c:
            if column.name in values or column.name == "id":
                continue
            if column.default is not None:
                values[column.name] = (column.default.arg(None) if column.default.is_callable
                                       else column.default.arg)
            elif column.nullable:
                values[column.name] = None
            else:
                raise ValueError(f"{table.name} 缺少字段：{column.name}")
        values[key] = body["id"]
        try:
            if expected is None:
                db.execute(table.insert().values(**values))
            else:
                result = db.execute(table.update().where(
                    self.predicate(collection, body["id"]), table.c.revision == expected).values(**values))
                if result.rowcount != 1:
                    raise Conflict("文档已被修改，请刷新后重试")
        except IntegrityError as exc:
            raise Conflict("实体已存在或关联/唯一性约束不满足") from exc

    def save(self, collection, body, expected=None):
        with self.connect() as db:
            self.write(db, collection, body, expected)

    def delete(self, db, collection, id, expected):
        table = self.table(collection)
        result = db.execute(table.delete().where(self.predicate(collection, id), table.c.revision == expected))
        if result.rowcount != 1:
            raise Conflict("实体已被修改")

    def close(self):
        self.engine.dispose()
