# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""实体事务组合：SQL 元数据、云端不可变正文及投影/删除 outbox。

Entity transaction composition: SQL metadata, immutable cloud content and projection/deletion
outbox.
"""
import logging
import os
from pathlib import Path

from app.server.service.async_io import run_io
from app.server.service.content_service import BlobService, ContentService, canonical, row_envelope, search_references
from app.storage.database.client import Database
from app.storage.cache.redis_client import RedisClient
from app.storage.errors import Conflict
from app.storage.index_outbox import IndexOutbox
from app.storage.search.opensearch_client import OpenSearchClient
from app.utils.time import now

logger = logging.getLogger(__name__)
CONTENT = {"messages", "memories"}


class Repository:
    def __init__(self, metadata, content=None, cache=None, content_service=None):
        self.metadata, self.content, self.cache = metadata, content, cache
        if content_service is None:
            database_path = metadata.engine.url.database
            root = Path(database_path).parent / "blobs" if metadata.engine.dialect.name == "sqlite" else Path("data/blobs")
            content_service = ContentService(metadata, BlobService(root))
        self.content_service = content_service
        self.outbox = IndexOutbox(metadata, content_service, content)

    async def initialize(self):
        await run_io(self.metadata.query, "sessions", limit=1)
        if self.content_service.search and not await run_io(self.content.client.ping):
            raise ValueError("云端正文存储 OpenSearch 不可用")

    def hydrate(self, collection, documents):
        if collection in CONTENT:
            return self.content_service.hydrate_documents(documents)
        return documents

    async def get(self, collection, id):
        def read():
            return self.hydrate(collection, [self.metadata.get(collection, id)])[0]
        return await run_io(read)

    async def get_many(self, collection, ids, *, user_id=None):
        def read():
            documents = list(self.metadata.get_many(collection, ids).values())
            if user_id is not None:
                documents = [doc for doc in documents if doc.get("user_id") == user_id]
            return {doc["id"]: doc for doc in self.hydrate(collection, documents)}
        return await run_io(read)

    async def list(self, collection):
        return await self.query(collection)

    async def query(self, collection, **options):
        def read():
            return self.hydrate(collection, self.metadata.query(collection, **options))
        return await run_io(read)

    def prepare(self, writes):
        prepared, records = [], []
        for collection, body, expected in writes:
            body = dict(body)
            if collection in CONTENT:
                row, blobs = self.content_service.prepare_document(body)
                records.extend(blobs)
            else:
                row = body
            prepared.append((collection, row, expected))
            if collection in CONTENT and self.content:
                projection = {key: value for key, value in row.items()
                              if key not in {"content_inline", "blob_id", "content_sha256", "content_id", "content_index"}}
                projection["_content_payload"] = row_envelope(row)
                task, blobs = self.outbox.prepare(collection, projection)
                prepared.append(("index_outbox", task, None))
                records.extend(blobs)
        return prepared, records

    async def commit(self, writes):
        def save():
            prepared, records = self.prepare(writes)
            with self.metadata.connect() as db:
                self.content_service.blobs.register(db, records)
                for collection, document, expected in prepared:
                    self.metadata.write(db, collection, document, expected)
        await run_io(save)

    async def append_message(self, session_id, message_id, role, content, metadata):
        def save():
            # 原件上传在 SQL 锁外；SQL 失败后孤立原件由显式回收处理。
            # Upload originals outside SQL locks; explicitly collect orphaned originals after SQL failures.
            base = dict(id=message_id, message_id=message_id, session_id=session_id, role=role,
                        created_at=now(), revision=0, content=content, **metadata)
            row, records = self.content_service.prepare_document(base)
            # Outbox 复用正文引用，锁内只补充序号和租户，不执行对象上传。
            # Outbox reuses content references; add only sequence and tenant under the lock, without object
            # uploads.
            projection = {key: value for key, value in row.items()
                          if key not in {"content_inline", "blob_id", "content_sha256", "content_id", "content_index"}}
            projection["_content_payload"] = row_envelope(row)
            task, task_records = self.outbox.prepare("messages", projection, inline=True) if self.content else (None, [])
            records.extend(task_records)
            with self.metadata.connect() as db:
                session = self.metadata.get("sessions", session_id, db=db, lock=True)
                try:
                    existing = self.metadata.get("messages", message_id, db=db)
                except KeyError:
                    existing = None
                if existing:
                    saved = self.hydrate("messages", [existing])[0]
                    if (saved["session_id"] != session_id or saved["role"] != role
                            or canonical(saved["content"]) != canonical(content)
                            or any(saved.get(key) != value for key, value in metadata.items())):
                        raise Conflict("消息 ID 已用于其他内容")
                    return saved
                index = session["next_message_index"]
                base.update(message_index=index, user_id=session["user_id"])
                row.update(message_index=index, user_id=session["user_id"])
                self.content_service.blobs.register(db, records)
                updated = {**session, "next_message_index": index + 1, "updated_at": now(),
                           "revision": session["revision"] + 1}
                self.metadata.write(db, "sessions", updated, session["revision"])
                self.metadata.write(db, "messages", row, None)
                if self.content:
                    # 只存本次消息的不可变投影，后台完成不更新业务 revision。
                    # Store only the current message's immutable projection; background completion does not update
                    # business revision.
                    # 预先准备的投影较小，可在锁内补全内联任务元数据。
                    # prepared projection is small; inline task metadata can be finalized under the lock.
                    task["payload"]["inline"].update(message_index=index, user_id=session["user_id"])
                    self.metadata.write(db, "index_outbox", task)
                return base
        return await run_io(save)

    async def flush_indexes(self):
        return await run_io(self.outbox.flush)

    def delete_metadata(self, collection, id, expected, *, children=()):
        """删除及清理任务同事务提交；远程删除只能在提交后执行。

        Commit deletion and cleanup tasks together; remote deletion runs only after commit.
        """
        with self.metadata.connect() as db:
            row = self.metadata.get(collection, id, db=db, lock=True)
            references = search_references(row)
            for child in children:
                for item in self.metadata.query(child, filters={"project_id": id}, db=db):
                    references.extend(search_references(item))
                    self.metadata.delete(db, child, item["id"], item["revision"])
                    if self.content and child in {"jobs", "artifacts", "production_notes"}:
                        self.metadata.write(db, "index_outbox", self.outbox.prepare_delete(
                            child, item["id"], item["revision"] + 1, []))
            self.metadata.delete(db, collection, id, expected)
            if self.content:
                task = self.outbox.prepare_delete(collection, id, row["revision"] + 1, references)
                self.metadata.write(db, "index_outbox", task)
        if self.content:
            # 清理失败保留 SQL outbox，由后台重试。
            # Retain the SQL outbox on cleanup failure for background retries.
            self.outbox.flush()

    async def delete(self, collection, id, expected):
        if collection not in CONTENT:
            raise ValueError("此删除入口仅支持消息和记忆")
        await run_io(self.delete_metadata, collection, id, expected)

    async def close(self):
        for adapter in (self.content, self.cache, self.metadata):
            if adapter and hasattr(adapter, "close"):
                await run_io(adapter.close)


def create_repository(settings, local_storage=None):
    config = settings.persistence
    if config.metadata == "rds":
        metadata = Database.from_config(config.database)
    elif local_storage is not None:
        metadata = local_storage
    else:
        from app.storage.local_store import Storage
        metadata = Storage(settings.data_dir / "studio.sqlite3")
    content = (OpenSearchClient(config.opensearch.connection_url(), config.opensearch.index_prefix,
                               config.opensearch.connection_username(),
                               os.getenv(config.opensearch.password_env, ""))
               if config.content == "opensearch" else None)
    cache = RedisClient.from_config(config.redis) if config.cache == "redis" else None
    root = Path(config.media_path or settings.data_dir / "media") / "blobs"
    contents = ContentService(metadata, BlobService(root, config.media), config.inline_content_bytes,
                              search=content if config.metadata == "rds" else None)
    return Repository(metadata, content, cache, contents)
