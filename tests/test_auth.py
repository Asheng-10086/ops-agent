"""鉴权纯逻辑单测：X-API-Key -> user_id 推导，以及 503/401 边界。

不依赖 LLM / 向量库，秒级跑完，安全关键逻辑尽量穷举。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.auth import parse_user_api_keys, require_api_key, resolve_user_id
from app.config import reload_settings


def _set_keys(monkeypatch, multi: str, single: str) -> None:
    monkeypatch.setenv("WEB_API_KEYS", multi)
    monkeypatch.setenv("WEB_API_KEY", single)
    reload_settings()


# ---- 解析 WEB_API_KEYS ----

def test_parse_user_api_keys_empty():
    assert parse_user_api_keys("") == []


def test_parse_user_api_keys_skips_malformed():
    # 空项、缺冒号、只有 key 没 user 的都要被跳过
    assert parse_user_api_keys("alice_key:alice,,:x, bob_key:bob, nocolon") == [
        ("alice_key", "alice"),
        ("bob_key", "bob"),
    ]


def test_parse_user_api_keys_strips_whitespace():
    assert parse_user_api_keys(" k1 : alice , k2 : bob ") == [("k1", "alice"), ("k2", "bob")]


# ---- require_api_key 三态 ----

def test_no_key_configured_returns_503(monkeypatch):
    _set_keys(monkeypatch, "", "")
    with pytest.raises(HTTPException) as exc:
        require_api_key("whatever")
    assert exc.value.status_code == 503


def test_missing_key_returns_401(monkeypatch):
    _set_keys(monkeypatch, "k:alice", "")
    with pytest.raises(HTTPException) as exc:
        require_api_key(None)
    assert exc.value.status_code == 401


def test_wrong_key_returns_401(monkeypatch):
    _set_keys(monkeypatch, "k:alice", "")
    with pytest.raises(HTTPException) as exc:
        require_api_key("wrong")
    assert exc.value.status_code == 401


def test_multi_key_maps_to_correct_user(monkeypatch):
    _set_keys(monkeypatch, "alice_key:alice,bob_key:bob", "")
    assert require_api_key("alice_key") == "alice"
    assert require_api_key("bob_key") == "bob"


def test_single_key_falls_back_to_default_user(monkeypatch):
    _set_keys(monkeypatch, "", "secret123")
    assert require_api_key("secret123") == "default_user"
    with pytest.raises(HTTPException) as exc:
        require_api_key("wrong")
    assert exc.value.status_code == 401


# ---- resolve_user_id 边界 ----

def test_resolve_user_id_none_for_empty_key(monkeypatch):
    _set_keys(monkeypatch, "k:alice", "")
    assert resolve_user_id(None) is None
    assert resolve_user_id("") is None
