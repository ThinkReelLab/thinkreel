# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""新库基线与后续增量；校验定义、逐版本记录并串行执行。

New-database baseline and subsequent increments; validate definitions, record each version and
execute serially.
"""
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Boolean, Column, Integer, MetaData, String, Table, UniqueConstraint, inspect, select, text
from sqlalchemy.schema import CreateIndex

history = Table(
    "thinkreel_schema_migrations", MetaData(),
    Column("app_name", String(64), primary_key=True),
    Column("profile", String(16), primary_key=True),
    Column("version", String(32), primary_key=True),
    Column("checksum", String(64), nullable=False),
    Column("applied_at", String(40), nullable=False),
)


class MigrationError(ValueError):
    """可安全展示的升级清单/历史校验错误。

    Upgrade-plan and history-validation errors safe for public display.
    """


def default_manifest():
    source = Path(__file__).resolve().parents[3] / "sql/init.json"
    return source if source.is_file() else Path(sys.prefix) / "sql/init.json"


def split_sql(script):
    """分割普通 DDL/DML，忽略引号内分号和 SQL 注释；不支持存储过程。

    Split ordinary DDL/DML, ignoring semicolons inside quotes and SQL comments; stored procedures
    are unsupported.
    """
    if re.search(r"(?im)^\s*DELIMITER\b", script):
        raise MigrationError("升级脚本不支持 DELIMITER/存储过程")
    statements, buffer, quote, index = [], [], None, 0
    while index < len(script):
        char = script[index]
        if quote:
            buffer.append(char)
            if char == "\\" and index + 1 < len(script):
                index += 1
                buffer.append(script[index])
            elif char == quote:
                if index + 1 < len(script) and script[index + 1] == quote:
                    index += 1
                    buffer.append(script[index])
                else:
                    quote = None
        elif script.startswith("/*", index):
            end = script.find("*/", index + 2)
            if end < 0:
                raise MigrationError("SQL 注释未闭合")
            if script.startswith(("/*!", "/*+"), index):
                raise MigrationError("升级脚本不支持可执行注释")
            buffer.append(" ")
            index = end + 1
        elif char == "#" or (script.startswith("--", index)
                             and (index + 2 == len(script) or script[index + 2].isspace())):
            end = script.find("\n", index)
            index = len(script) if end < 0 else end
            buffer.append("\n")
        elif char in "'\"`":
            quote = char
            buffer.append(char)
        elif char == ";":
            if value := "".join(buffer).strip():
                statements.append(value)
            buffer = []
        else:
            buffer.append(char)
        index += 1
    if quote:
        raise MigrationError("SQL 字符串未闭合")
    if value := "".join(buffer).strip():
        statements.append(value)
    return statements


class Migrator:
    def __init__(self, engine, profile=None, manifest=None):
        self.engine = engine
        self.profile = profile or engine.dialect.name
        if self.profile not in {"sqlite", "mysql"}:
            raise MigrationError("仅支持 SQLite/MySQL 8.0 升级")
        if engine.dialect.name != self.profile:
            raise MigrationError("SQL profile 与数据库类型不一致")
        path = Path(manifest) if manifest else default_manifest()
        self.native_schema = manifest is None
        config = json.loads(path.read_text(encoding="utf-8"))
        self.app_name = config["app_name"]
        if not isinstance(self.app_name, str) or not 1 <= len(self.app_name) <= 64:
            raise MigrationError("app_name 长度必须为 1..64")
        self.versions = []
        previous = None
        for entry in config["versions"]:
            version = entry["version"]
            if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version) or len(version) > 32:
                raise MigrationError("版本必须使用 major.minor.patch")
            key = tuple(map(int, version.split(".")))
            if previous is not None and key <= previous:
                raise MigrationError("版本清单必须按数值递增，且不可重复")
            previous = key
            scripts = entry["scripts"][self.profile]
            if not isinstance(scripts, list) or not all(isinstance(item, str) for item in scripts):
                raise MigrationError("scripts 必须为路径数组")
            checksum = hashlib.sha256(json.dumps(
                {"version": version, "transaction": entry["transaction"], "scripts": scripts},
                sort_keys=True).encode())
            statements = []
            for name in scripts:
                file = (path.parent / name).resolve()
                if not file.is_relative_to(path.parent.resolve()):
                    raise MigrationError("SQL 路径必须位于清单目录内")
                content = file.read_bytes()
                checksum.update(name.encode() + b"\0" + content + b"\0")
                statements.extend(split_sql(content.decode("utf-8")))
            if entry["transaction"] is not True:
                raise MigrationError("当前工具要求 transaction=true；MySQL DDL 仍可能隐式提交")
            if any(re.match(r"(?i)^(BEGIN|COMMIT|ROLLBACK|END|START\s+TRANSACTION)\b", sql)
                   for sql in statements):
                raise MigrationError("升级脚本不能手工控制事务")
            self.versions.append(dict(version=version, checksum=checksum.hexdigest(), statements=statements))

    def _applied(self, db):
        if not inspect(db).has_table(history.name):
            return {}
        return {row.version: row for row in db.execute(select(history).where(
            history.c.app_name == self.app_name, history.c.profile == self.profile))}

    def _validate(self, applied):
        expected = {item["version"]: item for item in self.versions}
        if set(applied) - set(expected):
            raise MigrationError("数据库包含当前代码未知的版本，拒绝降级")
        pending_seen = False
        for item in self.versions:
            row = applied.get(item["version"])
            if row is None:
                pending_seen = True
            elif pending_seen:
                raise MigrationError("数据库升级历史不连续")
            elif row.checksum != item["checksum"]:
                raise MigrationError(f"已执行 SQL 被修改：{item['version']}")

    def status(self):
        with self.engine.connect() as db:
            applied = self._applied(db)
            self._validate(applied)
            return [dict(version=item["version"], applied=item["version"] in applied,
                         checksum=item["checksum"]) for item in self.versions]

    def _check_schema(self, db, *, complete=False):
        if not self.native_schema:
            return
        from app.storage.database.schema import metadata
        inspector = inspect(db)
        names = set(inspector.get_table_names())
        for table in metadata.sorted_tables:
            if table.name not in names:
                if complete:
                    raise MigrationError(f"缺少表 {table.name}")
                continue
            actual = {column["name"]: column for column in inspector.get_columns(table.name)}
            optional_pending = {"delivery", "content_language"} if not complete and table.name in {
                "thinkreel_sessions", "thinkreel_projects"} else set()
            if not complete and table.name == "thinkreel_sessions":
                optional_pending.add("pinned")
            if set(actual) - set(table.c.keys()) or set(table.c.keys()) - set(actual) - optional_pending:
                raise MigrationError(f"表 {table.name} 字段不符；请使用新空库")
            for column in table.c:
                if column.name not in actual and column.name in optional_pending:
                    continue
                observed = actual[column.name]
                expected = column.type.dialect_impl(db.dialect)
                boolean_storage = (db.dialect.name == "mysql" and isinstance(expected, Boolean)
                                   and isinstance(observed["type"], Integer))
                if ((observed["type"]._type_affinity is not expected._type_affinity and not boolean_storage)
                        or getattr(observed["type"], "length", None) != getattr(expected, "length", None)
                        or getattr(observed["type"], "precision", None) != getattr(expected, "precision", None)
                        or getattr(observed["type"], "scale", None) != getattr(expected, "scale", None)
                        or (not column.primary_key and observed["nullable"] != column.nullable)):
                    raise MigrationError(f"字段 {table.name}.{column.name} 定义不符")
            if inspector.get_pk_constraint(table.name)["constrained_columns"] != [
                    column.name for column in table.primary_key.columns]:
                raise MigrationError(f"表 {table.name} 主键不符")
            if table.info.get("business_id"):
                if db.dialect.name == "mysql":
                    auto_increment = actual["id"].get("autoincrement")
                else:
                    definition = db.execute(text(
                        "SELECT sql FROM sqlite_master WHERE type='table' AND name=:name"),
                        {"name": table.name}).scalar_one()
                    auto_increment = bool(re.search(r"\bAUTOINCREMENT\b", definition, re.I))
                if not auto_increment:
                    raise MigrationError(f"表 {table.name} 缺少自增主键")
            unique = {tuple(item["column_names"]) for item in inspector.get_unique_constraints(table.name)}
            for constraint in table.constraints:
                if isinstance(constraint, UniqueConstraint) and tuple(
                        column.name for column in constraint.columns) not in unique:
                    raise MigrationError(f"表 {table.name} 唯一约束不符")
            foreign_keys = inspector.get_foreign_keys(table.name)
            for constraint in table.foreign_key_constraints:
                expected = ([column.name for column in constraint.columns],
                            [element.column.name for element in constraint.elements],
                            next(iter(constraint.elements)).column.table.name)
                if not any((item["constrained_columns"], item["referred_columns"], item["referred_table"]) == expected
                           for item in foreign_keys):
                    raise MigrationError(f"表 {table.name} 外键不符")
            indexes = {index["name"]: index for index in inspector.get_indexes(table.name)}
            for index in table.indexes:
                observed = indexes.get(index.name)
                columns = [expression.name if hasattr(expression, "name") else expression.element.name
                           for expression in index.expressions]
                if observed and (observed["column_names"] != columns
                                 or bool(observed["unique"]) != index.unique):
                    raise MigrationError(f"索引 {index.name} 定义不符")
                if complete and not observed:
                    raise MigrationError(f"缺少索引 {index.name}")

    def upgrade(self):
        completed = []
        with self.engine.connect() as db:
            lock_name = None
            try:
                if self.profile == "mysql":
                    version = db.dialect.server_version_info
                    if db.dialect.is_mariadb or version < (8, 0, 16):
                        raise MigrationError("需要 MySQL 8.0.16+（执行 CHECK 约束），不支持 MySQL 5.7/MariaDB")
                    database = db.execute(text("SELECT DATABASE()")).scalar_one()
                    if not database:
                        raise MigrationError("MySQL 升级前必须选择目标数据库")
                    lock_name = "thinkreel-sql:" + hashlib.sha256(str(database).encode()).hexdigest()[:48]
                    if db.execute(text("SELECT GET_LOCK(:name, 30)"), {"name": lock_name}).scalar_one() != 1:
                        raise TimeoutError("数据库升级锁获取失败")
                    db.commit()
                # 历史表的创建也受写锁保护；status 从不创建表。
                # History table creation also requires the write lock; status never creates tables.
                self._begin(db)
                self._validate(self._applied(db))
                self._check_schema(db)
                history.create(db, checkfirst=True)
                db.commit()
                for item in self.versions:
                    self._begin(db)
                    applied = self._applied(db)
                    self._validate(applied)
                    if item["version"] not in applied:
                        for statement in item["statements"]:
                            # 新空库/中断的 MySQL DDL 可能已包含增量字段；最终严格校验定义。
                            # Empty databases or interrupted MySQL DDL may already contain incremental fields; strictly
                            # validate final definitions.
                            addition = re.match(r"(?i)^ALTER TABLE (\w+) ADD COLUMN (\w+)", statement)
                            if addition and addition.group(2) in {
                                    c["name"] for c in inspect(db).get_columns(addition.group(1))}:
                                continue
                            # MySQL DDL 隐式提交，失败重试时只跳过已存在且定义相符的索引。
                            # MySQL DDL commits implicitly; retries skip only existing indexes with matching definitions.
                            match = re.match(r"(?i)^CREATE INDEX (\w+) ON (\w+)", statement)
                            if match:
                                index_name, table_name = match.groups()
                                existing = inspect(db).get_indexes(table_name)
                                observed = next((index for index in existing if index["name"] == index_name), None)
                                if observed:
                                    columns = re.search(r"\((.+)\)", statement).group(1)
                                    expected = [part.strip().split()[0].strip('`"') for part in columns.split(",")]
                                    if observed["column_names"] != expected or observed["unique"]:
                                        raise MigrationError(f"索引 {index_name} 定义不符")
                                    continue
                            db.exec_driver_sql(statement, execution_options={"no_parameters": True})
                        # MySQL 表已存在时，表内 INDEX 不会随 IF NOT EXISTS 补建。
                        # Table-level INDEX declarations are not added by IF NOT EXISTS when a MySQL table already exists.
                        # 在受锁保护的基线恢复中补齐缺失索引；错误定义由前置结构校验拒绝。
                        # Restore missing indexes under the baseline recovery lock; prior structural checks reject
                        # incorrect definitions.
                        if self.native_schema and self.profile == "mysql":
                            from app.storage.database.schema import metadata
                            for table in metadata.sorted_tables:
                                existing = {index["name"] for index in inspect(db).get_indexes(table.name)}
                                for index in sorted(table.indexes, key=lambda item: item.name):
                                    if index.name not in existing:
                                        db.execute(CreateIndex(index))
                        self._check_schema(db, complete=item == self.versions[-1])
                        db.execute(history.insert().values(
                            app_name=self.app_name, profile=self.profile, version=item["version"],
                            checksum=item["checksum"], applied_at=datetime.now(timezone.utc).isoformat()))
                        db.commit()
                        completed.append(item["version"])
                    else:
                        db.commit()
                self._begin(db)
                self._check_schema(db, complete=True)
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                if lock_name:
                    db.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": lock_name})
                    db.commit()
        return completed

    def _begin(self, db):
        if self.profile != "mysql":
            db.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            db.begin()
