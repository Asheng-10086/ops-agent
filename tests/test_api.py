"""核心 HTTP 链路 + 越权测试（TestClient，agent 已 mock）。

重点覆盖「越权」：A 用户能不能碰到 B 用户的历史 / 反馈。身份全部由 X-API-Key 在
服务端推导，客户端无法伪造。
"""
from __future__ import annotations


def _chat(client, key: str, question: str = "hello"):
    return client.post(
        "/chat",
        json={"question": question, "thread_id": "t1"},
        headers={"X-API-Key": key},
    )


# ---- 鉴权门 ----

def test_chat_missing_key_401(client):
    assert client.post("/chat", json={"question": "hi"}).status_code == 401


def test_chat_wrong_key_401(client):
    assert _chat(client, "wrong_key").status_code == 401


def test_chat_no_key_configured_503(client_no_keys):
    assert client_no_keys.post("/chat", json={"question": "hi"}).status_code == 503


def test_chat_ok_with_valid_key(client):
    resp = _chat(client, "alice_key")
    assert resp.status_code == 200
    data = resp.json()
    assert data["report_id"]
    assert data["report"]["cause"] == "mock 原因"


# ---- 越权：历史 ----

def test_history_cross_user_404(client):
    rid = _chat(client, "alice_key").json()["report_id"]
    # Bob 访问 Alice 的报告 → 404，且不泄露「报告是否存在」
    assert client.get(f"/api/history/{rid}", headers={"X-API-Key": "bob_key"}).status_code == 404
    # Alice 自己能看
    assert client.get(f"/api/history/{rid}", headers={"X-API-Key": "alice_key"}).status_code == 200


def test_history_list_isolated(client):
    _chat(client, "alice_key", "alice question")
    _chat(client, "bob_key", "bob question")

    alice = client.get("/api/history", headers={"X-API-Key": "alice_key"}).json()["reports"]
    bob = client.get("/api/history", headers={"X-API-Key": "bob_key"}).json()["reports"]

    assert alice and bob  # 各自都有报告
    assert all(r["user_id"] == "alice" for r in alice)
    assert all(r["user_id"] == "bob" for r in bob)


# ---- 越权：反馈 ----

def test_feedback_cross_user_404(client):
    rid = _chat(client, "alice_key").json()["report_id"]
    # Bob 不能给 Alice 的报告点赞
    assert client.post(
        "/api/feedback",
        json={"report_id": rid, "rating": "up"},
        headers={"X-API-Key": "bob_key"},
    ).status_code == 404
    # Alice 自己可以
    assert client.post(
        "/api/feedback",
        json={"report_id": rid, "rating": "up"},
        headers={"X-API-Key": "alice_key"},
    ).status_code == 200
