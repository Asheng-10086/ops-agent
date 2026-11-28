"""log_tools 纯函数单测（不依赖 LLM / 真实日志服务）。"""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.tools import log_tools

SAMPLE_LOG = """\
2026-11-17 15:37:22 [INFO] order-service started on 0.0.0.0:8081
2026-11-17 16:07:12 [ERROR] Exception in thread "http-nio-8081-exec-3" java.lang.OutOfMemoryError: Java heap space
    at com.acme.order.OrderRepository.loadAll(OrderRepository.java:120)
2026-11-17 16:09:31 [ERROR] java.lang.NullPointerException
    at com.acme.order.PaymentService.charge(PaymentService.java:64)
"""


@pytest.fixture
def patch_log_dir(tmp_path, monkeypatch):
    (tmp_path / "svc.log").write_text(SAMPLE_LOG, encoding="utf-8")
    monkeypatch.setattr(log_tools, "get_settings", lambda: SimpleNamespace(log_dir=str(tmp_path)))
    return str(tmp_path)


def test_parse_window():
    assert log_tools._parse_window("30m") == timedelta(minutes=30)
    assert log_tools._parse_window("2h") == timedelta(hours=2)
    assert log_tools._parse_window("1d") == timedelta(days=1)
    assert log_tools._parse_window("garbage") == timedelta(hours=1)
    assert log_tools._parse_window(None) == timedelta(hours=1)


def test_signature_normalizes():
    sig = log_tools._signature(
        "2026-11-17 16:07:12 [ERROR] Connection to MySQL 127.0.0.1:3306 refused"
    )
    assert "<TS>" in sig
    assert "<IP>" in sig
    assert "3306" not in sig  # 数字被归一化


def test_search_logs_level_filter(patch_log_dir):
    rows = log_tools._search_logs("svc", level="ERROR")
    assert [r["level"] for r in rows] == ["ERROR", "ERROR"]


def test_search_logs_keyword(patch_log_dir):
    rows = log_tools._search_logs("svc", keyword="OutOfMemory")
    assert len(rows) == 1
    assert "OutOfMemoryError" in rows[0]["message"]


def test_search_logs_continuation_folded(patch_log_dir):
    # 续行（堆栈）应折叠进上一条 message
    rows = log_tools._search_logs("svc", keyword="OrderRepository.loadAll")
    assert len(rows) == 1
    assert "OrderRepository.java:120" in rows[0]["message"]


def test_search_logs_missing_service_returns_empty(patch_log_dir):
    assert log_tools._search_logs("nope") == []


def test_search_logs_since_until(patch_log_dir):
    rows = log_tools._search_logs(
        "svc", since="2026-11-17T16:09:00", until="2026-11-17T16:10:00"
    )
    assert [r["line"] for r in rows] == [4]


def test_error_summary_aggregates(monkeypatch):
    fake_logs = [
        {"level": "ERROR", "message": "Connection to MySQL 127.0.0.1:3306 refused", "_dt": None},
        {"level": "ERROR", "message": "Connection to MySQL 10.0.0.5:3306 refused", "_dt": None},
        {"level": "WARN", "message": "slow request", "_dt": None},
        {"level": "INFO", "message": "started", "_dt": None},
    ]
    monkeypatch.setattr(log_tools, "_search_logs", lambda **kw: fake_logs)
    summary = log_tools.error_summary.invoke({"service": "svc", "window": "1h"})
    assert summary["total_errors"] == 2
    assert summary["level_breakdown"] == {"ERROR": 2}
    # 两个 MySQL refused 归一化后同签名
    assert len(summary["top_signatures"]) == 1
    assert summary["top_signatures"][0]["count"] == 2
