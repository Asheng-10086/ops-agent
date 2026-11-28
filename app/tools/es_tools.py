"""Elasticsearch 查询工具。

查询索引列表、索引映射、检索文档等。
"""
from __future__ import annotations

import logging
from typing import Any

from elasticsearch import Elasticsearch

from app.config import get_settings
from langchain_core.tools import tool

logger = logging.getLogger(__name__)


def _client() -> Elasticsearch:
    """按配置构造 ES 客户端（带可选 basic_auth）。"""
    settings = get_settings()
    kwargs: dict[str, Any] = {"hosts": settings.es_host}
    if settings.es_user and settings.es_password.get_secret_value():
        kwargs["basic_auth"] = (settings.es_user, settings.es_password.get_secret_value())
    kwargs["request_timeout"] = 3
    return Elasticsearch(**kwargs)


@tool
def list_indices() -> list[str]:
    """列出索引。"""
    try:
        client = _client()
        try:
            rows = client.cat.indices(format="json")
        finally:
            client.close()
        return [row["index"] for row in rows]
    except Exception as exc:  # noqa: BLE001 —— 服务不可达时返回错误而非抛出，避免 agent 崩溃
        logger.exception("list_indices 连接 Elasticsearch 失败")
        return {"error": f"无法连接 Elasticsearch: {exc}"}


@tool
def get_mapping(index: str) -> dict[str, Any]:
    """查看索引映射（字段类型）。"""
    try:
        client = _client()
        try:
            return client.indices.get_mapping(index=index)
        finally:
            client.close()
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_mapping 连接 Elasticsearch 失败")
        return {"error": f"无法连接 Elasticsearch: {exc}"}


@tool
def search_docs(index: str, query: str, size: int = 10) -> list[dict[str, Any]]:
    """在索引中检索文档。"""
    size = size if size and size > 0 else 10
    try:
        client = _client()
        try:
            resp = client.search(
                index=index,
                query={"query_string": {"query": query}},
                size=size,
            )
            hits = resp["hits"]["hits"]
        finally:
            client.close()
        return [
            {"_id": h["_id"], "_score": h.get("_score"), "_source": h.get("_source")}
            for h in hits
        ]
    except Exception as exc:  # noqa: BLE001
        logger.exception("search_docs 连接 Elasticsearch 失败")
        return {"error": f"无法连接 Elasticsearch: {exc}"}
