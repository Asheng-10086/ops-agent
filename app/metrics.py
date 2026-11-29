"""
用户调用模型记录本地持久化
用独立的sqlite文件(data/metrics.sqlite)落库

意在存储每次调用模型，模型的记录等等。
"""

from __future__ import annotations


import sqlite3
import threading
import time
from pathlib import Path


_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = _PROJECT_ROOT / "data" / "metrics.sqlite"

_lock = threading.Lock()

#用于连接到数据库
def _connect() -> sqlite3.Connection:
    """建立连接。check_same_thread=False 适配 FastAPI 线程池的并发访问。"""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


    
#初始化表的结构
def init(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS llm_metrics (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id     TEXT,
            user_id       TEXT,
            model         TEXT,
            stage         TEXT,                 
            input_tokens  INTEGER,
            output_tokens INTEGER,
            cost          REAL,                 
            latency_ms    REAL,
            error         TEXT,
            created_at    REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_llm_metrics_created ON llm_metrics(created_at DESC);
        """
    )

#存储拿到的若干模型调用结果
def save_metrics(records, *, thread_id, user_id):
    if not records:
        return
    now = time.time()
    with _lock:
        conn = _connect()
        try:
            init(conn= conn)
            conn.executemany(
                "INSERT INTO llm_metrics (thread_id, user_id, model, stage, "
                "input_tokens, output_tokens, cost, latency_ms, error, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                [ (thread_id, user_id, r["model"], "unknown",
                   r["input_tokens"], r["output_tokens"], r["cost"],
                   r["latency_ms"], r["error"], now) for r in records ]
            )
        finally:
            conn.close()



