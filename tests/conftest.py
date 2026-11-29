"""pytest 共享 fixtures：隔离 sqlite 落库路径 + mock 掉真实 agent/LLM。

关键点：TestClient 测试只测「鉴权 / 越权 / 路由接线」，不真正跑 agent（否则要
调 DeepSeek、写真实数据），所以把 invoke_agent / _get_agent / LangSmith 上报全部
mock 掉，同时把历史库 metrics 库指到临时目录。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import reload_settings


@pytest.fixture
def _patch_backends(monkeypatch, tmp_path):
    """历史/指标 sqlite 指到临时目录，agent 调用 mock 成不跑 LLM。"""
    import app.history as history
    monkeypatch.setattr(history, "DB_PATH", tmp_path / "reports.sqlite")

    import app.metrics as metrics
    monkeypatch.setattr(metrics, "DB_PATH", tmp_path / "metrics.sqlite")

    import app.server as server

    def fake_invoke_agent(thread_id, agent, question, user_id="default", callbacks=None, **kw):
        return {
            "structured_response": {
                "cause": "mock 原因",
                "steps": [],
                "solutions": [],
                "next": [],
            }
        }

    monkeypatch.setattr(server, "invoke_agent", fake_invoke_agent)
    monkeypatch.setattr(server, "_get_agent", lambda: object())
    # 反馈上报 LangSmith 是旁路，测试里直接禁掉，避免网络请求
    monkeypatch.setattr(server, "append_feedback_example", lambda **kw: None)


@pytest.fixture
def use_multi_keys(monkeypatch):
    """多用户 key：alice_key:alice, bob_key:bob。"""
    monkeypatch.setenv("WEB_API_KEYS", "alice_key:alice,bob_key:bob")
    monkeypatch.setenv("WEB_API_KEY", "")
    reload_settings()
    yield
    reload_settings()


@pytest.fixture
def no_keys(monkeypatch):
    """清空所有 key，用于测 503。"""
    monkeypatch.setenv("WEB_API_KEYS", "")
    monkeypatch.setenv("WEB_API_KEY", "")
    reload_settings()
    yield
    reload_settings()


@pytest.fixture
def client(_patch_backends, use_multi_keys):
    import app.server as server
    with TestClient(server.app) as c:
        yield c


@pytest.fixture
def client_no_keys(_patch_backends, no_keys):
    import app.server as server
    with TestClient(server.app) as c:
        yield c
