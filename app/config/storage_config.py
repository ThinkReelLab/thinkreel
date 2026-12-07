# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""数据库、正文、缓存、媒体与图检查点配置；密钥仅从环境变量读取。

Database, content, cache, media and graph checkpoint settings; read secrets only from
environment variables.
"""
import os
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, model_validator

from app.domain import Schema
from app.config.connections import ConnectionConfig, DatabaseConfig, RedisConfig, integer


class SearchConfig(ConnectionConfig):
    url_env: str = "OPENSEARCH_URL"
    env_prefix: str = "OPENSEARCH"
    host: str = ""
    port: int = Field(default=9200, ge=1, le=65535)
    scheme: Literal["https", "http"] = "https"
    username: str = ""
    user_env: str = "OPENSEARCH_USER"
    password_env: str = "OPENSEARCH_PASSWORD"
    index_prefix: str = Field(default="thinkreel", pattern=r"^[a-z][a-z0-9_-]{0,40}$")

    def connection_url(self):
        url = os.getenv(self.url_env)
        if not url:
            host = self.setting("host")
            if not host:
                raise ValueError(f"OpenSearch 需要 {self.env_prefix}_HOST 或 {self.url_env}")
            authority = f"[{host}]" if ":" in host and not host.startswith("[") else host
            parsed_host = urlparse(f"//{authority}")
            if (not parsed_host.hostname or any(char.isspace() for char in host)
                    or parsed_host.port is not None or parsed_host.username
                    or parsed_host.password or parsed_host.path or parsed_host.query or parsed_host.fragment):
                raise ValueError("OpenSearch host 仅填写主机名或 IP；端口请单独配置")
            scheme = self.setting("scheme")
            port = integer(self.setting("port"), "OpenSearch port", high=65535)
            url = f"{scheme}://{authority}:{port}"
        parsed = urlparse(url)
        if (parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("OpenSearch URL 必须为无凭证 HTTP/HTTPS 地址")
        if parsed.port is not None:
            integer(parsed.port, "OpenSearch port", high=65535)
        return url

    def connection_username(self):
        if "username" in self._bindings:
            return self.setting("username")
        return os.getenv(self.user_env) or self.setting("username")


class ObjectMediaConfig(Schema):
    provider: Literal["local", "oss", "cos", "tos"] = "local"
    bucket: str = ""
    endpoint: str = ""
    region: str = ""
    prefix: str = Field(default="thinkreel/media", pattern=r"^[a-zA-Z0-9/_-]+$")
    access_key_env: str = "OBJECT_ACCESS_KEY"
    secret_key_env: str = "OBJECT_SECRET_KEY"
    session_token_env: str = "OBJECT_SESSION_TOKEN"

    @model_validator(mode="after")
    def check(self):
        if self.provider == "local":
            return self
        from urllib.parse import urlparse
        if not self.bucket:
            raise ValueError("对象存储需要 bucket")
        if self.provider in {"oss", "tos"}:
            url = urlparse(self.endpoint)
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise ValueError("对象存储 endpoint 必须为无凭证 HTTPS 地址")
        if self.provider in {"cos", "tos"} and not self.region:
            raise ValueError("COS/TOS 需要 region")
        for env in (self.access_key_env, self.secret_key_env):
            if not os.getenv(env):
                raise ValueError(f"对象存储配置需要环境变量 {env}")
        return self


class StorageConfig(Schema):
    metadata: Literal["sqlite", "rds"] = "sqlite"
    content: Literal["sqlite", "opensearch"] = "sqlite"
    cache: Literal["local", "redis"] = "local"
    database_url_env: str = "DATABASE_URL"
    redis_url_env: str = "REDIS_URL"
    opensearch_url_env: str = "OPENSEARCH_URL"
    opensearch_user_env: str = "OPENSEARCH_USER"
    opensearch_password_env: str = "OPENSEARCH_PASSWORD"
    index_prefix: str = Field(default="thinkreel", pattern=r"^[a-z][a-z0-9_-]{0,40}$")
    cache_ttl: int = Field(default=300, ge=1, le=86400)
    create_schema: bool = False
    checkpoint_path: str = ""
    media_path: str = Field(default="", description="媒体持久目录；空值为 DATA_DIR/media，可用共享磁盘")
    inline_content_bytes: int = Field(default=256 * 1024, ge=1024, le=16 * 1024 * 1024,
                                      description="正文 UTF-8 字节分流阈值，超限写不可变原件")
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)
    opensearch: SearchConfig = Field(default_factory=SearchConfig)
    media: ObjectMediaConfig = Field(default_factory=ObjectMediaConfig)

    @model_validator(mode="before")
    @classmethod
    def nested_connections(cls, value):
        value = dict(value or {})
        if "rds" in value:
            value.setdefault("database", value.pop("rds"))
        for section, names in {
            "database": {"url_env": "database_url_env", "create_schema": "create_schema"},
            "redis": {"url_env": "redis_url_env", "ttl": "cache_ttl"},
            "opensearch": {"url_env": "opensearch_url_env", "user_env": "opensearch_user_env",
                           "password_env": "opensearch_password_env", "index_prefix": "index_prefix"},
        }.items():
            for key, target in names.items():
                if key in value.get(section, {}):
                    value[target] = value[section][key]
                elif target in value:
                    value.setdefault(section, {})[key] = value[target]
        return value

    @model_validator(mode="after")
    def validate_connections(self):
        if self.metadata == "rds":
            if self.content != "opensearch" or self.media.provider == "local":
                raise ValueError("云端 RDS 必须同时配置 OpenSearch 正文存储和 OSS/COS/TOS 对象存储")
            self.database.connection_url()
        if self.cache == "redis":
            self.redis.connection_options()
        if self.content == "opensearch":
            self.opensearch.connection_url()
        return self
