"""网页端鉴权：X-API-Key -> user_id 的推导与校验。

从 server.py 抽出来独立成模块，便于鉴权逻辑单独单测——不拖入 LLM / 向量库 /
deepagents 等重依赖，测试可以秒级跑完。
"""
from __future__ import annotations

import secrets

from fastapi import Header, HTTPException

from app.config import get_settings


def parse_user_api_keys(raw: str) -> list[tuple[str, str]]:
    """解析 WEB_API_KEYS（"key:user_id,key2:user_id2"）成 [(key, user_id), ...]。

    空项、缺冒号、key 或 user_id 为空的条目会被静默跳过。
    """
    pairs: list[tuple[str, str]] = []
    for entry in (raw or "").split(","):
        key, _, user = entry.partition(":")
        key, user = key.strip(), user.strip()
        if key and user:
            pairs.append((key, user))
    return pairs


def resolve_user_id(x_api_key: str | None) -> str | None:
    """根据 X-API-Key 推导 user_id（服务端身份，客户端不可伪造）。"""
    if not x_api_key:
        return None
    settings = get_settings()
    for key, user in parse_user_api_keys(settings.user_api_keys):
        if secrets.compare_digest(x_api_key, key):
            return user
    # 回退：未配置多用户映射时，单 key WEB_API_KEY -> default_user
    single = settings.api_key.get_secret_value().strip()
    if single and secrets.compare_digest(x_api_key, single):
        return "default_user"
    return None


def require_api_key(x_api_key: str | None = Header(default=None)) -> str:
    """校验 X-API-Key，返回该 key 绑定的 user_id（鉴权 + 身份推导二合一）。

    三种结果：
      503 —— 服务端根本没配置任何 key；
      401 —— 客户端缺 key 或 key 无效；
      正常返回 —— 该 key 对应的 user_id。
    """
    settings = get_settings()
    if not settings.user_api_keys.strip() and not settings.api_key.get_secret_value().strip():
        raise HTTPException(status_code=503, detail="服务端未配置 API Key")
    user_id = resolve_user_id(x_api_key)
    if user_id is None:
        raise HTTPException(status_code=401, detail="无效或缺失的 API Key")
    return user_id
