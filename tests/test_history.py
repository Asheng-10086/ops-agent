"""history 持久化 + 所有权过滤（越权的数据层）单测。

只依赖 stdlib sqlite，不拖入 LLM。越权保护 = 路由层校验身份 + 数据层按 user_id 过滤，
这里覆盖数据层：list_reports 按 user 过滤、get_report 返回归属。
"""
from __future__ import annotations

import time

import pytest

from app.history import get_report, list_reports, save_feedback, save_report


@pytest.fixture
def db(tmp_path, monkeypatch):
    """把 history 的 sqlite 指到临时目录，隔离真实 data/reports.sqlite。"""
    monkeypatch.setattr("app.history.DB_PATH", tmp_path / "reports.sqlite")


def _save(user_id: str, question: str = "q") -> str:
    return save_report(
        thread_id="t", user_id=user_id, question=question, report={"cause": "c"}
    )


def test_save_and_get_report(db):
    rid = _save("alice")
    r = get_report(rid)
    assert r["user_id"] == "alice"
    assert r["report"] == {"cause": "c"}


def test_get_missing_report_returns_none(db):
    assert get_report("nope") is None


def test_list_reports_filters_by_user(db):
    _save("alice")
    _save("bob")
    rows = list_reports(user_id="alice")
    assert [r["user_id"] for r in rows] == ["alice"]


def test_list_reports_newest_first(db):
    r1 = _save("alice", "first")
    time.sleep(0.02)
    r2 = _save("alice", "second")
    assert [r["id"] for r in list_reports(user_id="alice")] == [r2, r1]


def test_feedback_on_existing_report(db):
    rid = _save("alice")
    assert save_feedback(report_id=rid, thread_id="t", user_id="alice", rating="up")


def test_feedback_on_missing_report_raises(db):
    with pytest.raises(KeyError):
        save_feedback(report_id="nope", thread_id="t", user_id="alice", rating="up")
