"""Redis 查询工具。

查询键、类型、TTL、缓存策略相关配置等。
"""
from __future__ import annotations

import logging
from typing import Any
import redis 

from app.config import get_settings
from langchain_core.tools import tool

logger = logging.getLogger(__name__)


@tool
def get_key(key: str) -> dict[str, Any]:
    """读取某个键的值、类型与剩余 TTL。"""
    #获取到redis连接对象
    settings = get_settings()
    try:
        conn_redis = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password.get_secret_value(),
            db=settings.redis_db,
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        # 先读类型（顺带判断键是否存在）
        key_type = conn_redis.type(key)
    except Exception as exc:  # noqa: BLE001 —— 服务不可达时返回错误而非抛出，避免 agent 崩溃
        logger.exception("get_key 连接 Redis 失败")
        return {"error": f"无法连接 Redis: {exc}"}
    if key_type == "none":
        return {"key": key, "exists": False, "type": "none"}

    ttl = conn_redis.ttl(key)
    if ttl == -2:  # 竞态：type 判断之后键刚好过期
        return {"key": key, "exists": False, "type": key_type}

    # 按类型读取值
    if key_type == "string":
        value = conn_redis.get(key)
    elif key_type == "list":
        value = conn_redis.lrange(key, 0, -1)
    elif key_type == "set":
        value = sorted(conn_redis.smembers(key))
    elif key_type == "zset":
        value = conn_redis.zrange(key, 0, -1, withscores=True)
    elif key_type == "hash":
        value = conn_redis.hgetall(key)
    elif key_type == "stream":
        value = conn_redis.xrevrange(key, count=1)  # 只取最新一条，避免拉全量
    else:
        value = None

    return {
        "key": key,
        "exists": True,
        "type": key_type,
        "ttl_seconds": ttl,                              # -1 表示永久
        "ttl": "永久" if ttl == -1 else f"{ttl} 秒",
        "value": value,
    }


@tool
def scan_keys(pattern: str = "*", count: int = 100) -> list[str]:
    """按模式扫描键。"""
    #获取到redis连接对象
    settings = get_settings()
    try:
        conn_redis = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password.get_secret_value(),
            db=settings.redis_db,
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        key_list: list[str] = []
        for key in conn_redis.scan_iter(match=pattern, count=count):
            key_list.append(key)
        return key_list
    except Exception as exc:  # noqa: BLE001
        logger.exception("scan_keys 连接 Redis 失败")
        return {"error": f"无法连接 Redis: {exc}"}


@tool
def get_info(section: str | None = None) -> dict[str, Any]:
    """读取 Redis INFO，section 可选（memory/stats/clients 等），省略返回全部。"""
    settings = get_settings()
    try:
        conn_redis = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password.get_secret_value(),
            db=settings.redis_db,
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        return conn_redis.info(section)
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_info 连接 Redis 失败")
        return {"error": f"无法连接 Redis: {exc}"}
