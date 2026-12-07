# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""云端不可变正文与本地内联/原件分流；通用 SQL 适配不处理正文。

Immutable cloud content and local inline/original routing; the generic SQL adapter does not
handle content.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import tempfile

from sqlalchemy import select

from app.config.storage_config import ObjectMediaConfig
from app.storage.database.schema import blobs
from app.storage.object_storage import ObjectStore
from app.utils.time import now


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def object_config(record):
    return ObjectMediaConfig.model_validate(
        {key: record[key] for key in ObjectMediaConfig.model_fields})


class BlobService:
    def __init__(self, root, config=None, store_factory=ObjectStore):
        self.root = Path(root).resolve()
        self.config = config or ObjectMediaConfig()
        self.store_factory = store_factory

    def put_immutable(self, data, *, mime="application/json", schema_version=1):
        checksum = hashlib.sha256(data).hexdigest()
        key = f"{self.config.prefix.strip('/')}/blobs/{checksum[:2]}/{checksum}"
        location = self.config.model_dump()
        if self.config.provider == "local":
            location["root"] = str(self.root)
        description = {"location": location, "object_key": key, "sha256": checksum,
                       "schema_version": schema_version}
        id = hashlib.sha256(canonical(description)).hexdigest()
        path = self.root / checksum[:2] / checksum
        path.parent.mkdir(parents=True, exist_ok=True)
        # 相同内容不覆盖既有原件；临时文件位于同一文件系统。
        # Identical content does not overwrite existing originals; temporary files stay on the same
        # filesystem.
        if path.exists():
            if path.stat().st_size != len(data) or hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
                raise ValueError("不可变原件校验失败")
        else:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                    temporary.replace(path)
                    descriptor = os.open(path.parent, os.O_RDONLY)
                    try:
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
                finally:
                    temporary.unlink(missing_ok=True)
        if self.config.provider != "local":
            store = self.store_factory(self.config)
            store.put(key, path)
            # 上传确认不能只依赖本地副本；核对远端可恢复的原件。
            # Upload confirmation requires checking remotely recoverable originals, not just local copies.
            with tempfile.TemporaryDirectory(dir=self.root) as temp:
                verified = Path(temp) / "verify"
                store.get(key, verified)
                if verified.stat().st_size != len(data) or hashlib.sha256(verified.read_bytes()).hexdigest() != checksum:
                    raise ValueError("云原件上传校验失败")
        return {"id": id, **location, "object_key": key, "sha256": checksum,
                "schema_version": schema_version,
                "byte_size": len(data), "mime": mime, "created_at": now()}

    @staticmethod
    def register(db, records):
        for record in {record["id"]: record for record in records}.values():
            values = {key: value for key, value in record.items() if key != "id"}
            values["blob_id"] = record["id"]
            if db.dialect.name == "mysql":
                from sqlalchemy.dialects.mysql import insert
                statement = insert(blobs).values(**values).on_duplicate_key_update(blob_id=record["id"])
            else:
                from sqlalchemy.dialects.sqlite import insert
                statement = insert(blobs).values(**values).on_conflict_do_nothing(index_elements=["blob_id"])
            db.execute(statement)
            existing = db.execute(select(blobs).where(blobs.c.blob_id == record["id"])).mappings().first()
            if existing is None or any(existing[key] != values[key] for key in values if key != "created_at"):
                raise ValueError("不可变原件身份冲突")

    def read_verified(self, record):
        checksum = record["sha256"]
        # 从原存储位置恢复，不跟随当前配置变更。
        # Restore from the original storage location regardless of current configuration changes.
        root = Path(record.get("root") or self.root).resolve()
        path = root / checksum[:2] / checksum
        if not path.exists():
            if record["provider"] == "local":
                raise ValueError("本地不可变原件不存在")
            config = object_config(record)
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
            try:
                self.store_factory(config).get(record["object_key"], temporary)
                self._verify(temporary.read_bytes(), record)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        data = path.read_bytes()
        self._verify(data, record)
        return data

    @staticmethod
    def _verify(data, record):
        if len(data) != record["byte_size"] or hashlib.sha256(data).hexdigest() != record["sha256"]:
            raise ValueError("不可变原件大小/哈希校验失败")


def row_envelope(row, *, inline="content_inline", blob="blob_id", prefix=""):
    if row.get(prefix + "content_id"):
        return {"content_id": row[prefix + "content_id"], "content_index": row[prefix + "content_index"]}
    return {"blob_id": row[blob]} if row.get(blob) else {"inline": row[inline]}


def search_references(value):
    """提取正文引用用于实体删除；重复引用只清理一次。

    Extract content references for entity deletion; clean duplicate references only once.
    """
    found = {}
    def visit(item):
        if isinstance(item, dict):
            for prefix in ("", "source_"):
                if item.get(prefix + "content_id") and item.get(prefix + "content_index"):
                    reference = {"content_id": item[prefix + "content_id"],
                                 "content_index": item[prefix + "content_index"]}
                    found[(reference["content_index"], reference["content_id"])] = reference
            for child in item.values():
                visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)
    visit(value)
    return list(found.values())


class ContentService:
    def __init__(self, metadata, blob_service, threshold=256 * 1024, search=None):
        self.metadata, self.blobs, self.threshold = metadata, blob_service, threshold
        self.search = search

    def pack(self, value, *, force=False):
        data = canonical(value)
        if self.search:
            return self.search.put_content(data), []
        if len(data) <= self.threshold and not force:
            return {"inline": value}, []
        record = self.blobs.put_immutable(data)
        return {"blob_id": record["id"]}, [record]

    def unpack_many(self, envelopes):
        references = list(dict.fromkeys((item["content_index"], item["content_id"])
                                       for item in envelopes if item.get("content_id")))
        if references and not self.search:
            raise ValueError("OpenSearch 正文需要已配置的正文服务")
        searched = self.search.get_contents(references) if references else {}
        ids = list({item["blob_id"] for item in envelopes if item.get("blob_id")})
        records = {}
        if ids:
            with self.metadata.connect(write=False) as db:
                for start in range(0, len(ids), 200):
                    records.update({row["blob_id"]: dict(row) for row in db.execute(
                        select(blobs).where(blobs.c.blob_id.in_(ids[start:start + 200]))).mappings()})
            missing = set(ids) - set(records)
            if missing:
                raise ValueError("正文引用不存在")
        with ThreadPoolExecutor(max_workers=4) as pool:
            values = list(pool.map(lambda id: json.loads(self.blobs.read_verified(records[id])), ids))
        loaded = dict(zip(ids, values, strict=True))
        return [searched[(item["content_index"], item["content_id"])] if item.get("content_id") else
                loaded[item["blob_id"]] if item.get("blob_id") else item["inline"] for item in envelopes]

    def unpack(self, envelope):
        return self.unpack_many([envelope])[0]

    def prepare_document(self, document):
        document = dict(document)
        content = document.pop("content")
        envelope, records = self.pack(content)
        document.update(content_inline=envelope.get("inline"), blob_id=envelope.get("blob_id"),
                        content_id=envelope.get("content_id"), content_index=envelope.get("content_index"),
                        content_sha256=hashlib.sha256(canonical(content)).hexdigest())
        # JSON null 正文同样有效，需区别 SQL NULL。
        # JSON null is valid content and must be distinguished from SQL NULL.
        if content is None and not self.search:
            envelope, records = self.pack(content, force=True)
            document.update(content_inline=None, blob_id=envelope["blob_id"])
        return document, records

    def hydrate_documents(self, documents):
        envelopes = [row_envelope(d) for d in documents]
        contents = self.unpack_many(envelopes)
        result = []
        for document, content in zip(documents, contents, strict=True):
            if hashlib.sha256(canonical(content)).hexdigest() != document["content_sha256"]:
                raise ValueError("正文哈希不匹配")
            clean = {key: value for key, value in document.items()
                     if key not in {"blob_id", "content_inline", "content_sha256", "content_id", "content_index"}}
            result.append({**clean, "content": content})
        return result
