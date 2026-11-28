"""诊断历史与用户反馈的本地持久化。

用独立的 SQLite 文件（data/reports.sqlite）落库：
1. reports  表 —— 每次 /chat 的诊断报告（question/report/thread_id/user_id/evidence/时间戳）；
2. feedback 表 —— 用户对报告的 👍/👎 反馈与可选备注。

刻意独立于 langgraph 的 SqliteStore（data/store.sqlite，带语义索引 + 30 天 TTL）：
历史/反馈是审计与评估语料，需要长期、可查询、不随记忆 TTL 过期，故用最朴素的 SQLite，
方便直接 SQL 查询、导出、重跑评估。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

# 项目根目录（app/history.py 的上上级），让库文件路径不依赖 CWD。
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = _PROJECT_ROOT / "data" / "reports.sqlite"

_lock = threading.Lock()


def _connect() -> sqlite3.Connection:
    """建立连接。check_same_thread=False 适配 FastAPI 线程池的并发访问。"""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _init(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS reports (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            question TEXT NOT NULL,
            report TEXT NOT NULL,
            evidence TEXT,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS feedback (
            id TEXT PRIMARY KEY,
            report_id TEXT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
            thread_id TEXT,
            user_id TEXT,
            rating TEXT NOT NULL,
            comment TEXT,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_reports_created ON reports(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_reports_user ON reports(user_id);
        CREATE INDEX IF NOT EXISTS idx_feedback_report ON feedback(report_id);
        """
    )


def _loads(text: str | None) -> Any:
    """把 JSON 字符串解析回对象；空值/损坏时原样返回，绝不因脏数据中断读取。"""
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------

def save_report(
    *,
    thread_id: str,
    user_id: str,
    question: str,
    report: dict[str, Any],
    evidence: list[dict[str, Any]] | None = None,
) -> str:
    """落库一条诊断报告，返回 report_id。"""
    report_id = uuid.uuid4().hex
    now = time.time()
    with _lock:
        conn = _connect()
        try:
            _init(conn)
            conn.execute(
                "INSERT INTO reports (id, thread_id, user_id, question, report, evidence, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    report_id,
                    thread_id,
                    user_id,
                    question,
                    json.dumps(report, ensure_ascii=False, default=str),
                    json.dumps(evidence or [], ensure_ascii=False, default=str),
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return report_id


def list_reports(*, limit: int = 50, user_id: str | None = None) -> list[dict[str, Any]]:
    """按时间倒序返回报告列表（不含 evidence，evidence 走 get_report 按需取）。"""
    query = (
        "SELECT id, thread_id, user_id, question, report, created_at FROM reports"
    )
    params: list[Any] = []
    if user_id:
        query += " WHERE user_id = ?"
        params.append(user_id)
    query += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)

    with _lock:
        conn = _connect()
        try:
            _init(conn)
            rows = conn.execute(query, params).fetchall()
        finally:
            conn.close()

    return [
        {
            "id": r["id"],
            "thread_id": r["thread_id"],
            "user_id": r["user_id"],
            "question": r["question"],
            "report": _loads(r["report"]),
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def get_report(report_id: str) -> dict[str, Any] | None:
    """返回单条报告的完整内容（含 evidence 与其全部反馈）。"""
    with _lock:
        conn = _connect()
        try:
            _init(conn)
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
            if row is None:
                return None
            fb_rows = conn.execute(
                "SELECT id, rating, comment, created_at FROM feedback"
                " WHERE report_id = ? ORDER BY created_at DESC",
                (report_id,),
            ).fetchall()
        finally:
            conn.close()

    return {
        "id": row["id"],
        "thread_id": row["thread_id"],
        "user_id": row["user_id"],
        "question": row["question"],
        "report": _loads(row["report"]),
        "evidence": _loads(row["evidence"]),
        "created_at": row["created_at"],
        "feedback": [dict(f) for f in fb_rows],
    }


# ---------------------------------------------------------------------------
# 反馈
# ---------------------------------------------------------------------------

def save_feedback(
    *,
    report_id: str,
    thread_id: str,
    user_id: str,
    rating: str,
    comment: str = "",
) -> str:
    """落库一条反馈，返回 feedback_id。report_id 不存在时抛 KeyError。"""
    feedback_id = uuid.uuid4().hex
    now = time.time()
    with _lock:
        conn = _connect()
        try:
            _init(conn)
            exists = conn.execute(
                "SELECT 1 FROM reports WHERE id = ?", (report_id,)
            ).fetchone()
            if exists is None:
                raise KeyError(report_id)
            conn.execute(
                "INSERT INTO feedback (id, report_id, thread_id, user_id, rating, comment, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (feedback_id, report_id, thread_id, user_id, rating, comment, now),
            )
            conn.commit()
        finally:
            conn.close()
    return feedback_id
