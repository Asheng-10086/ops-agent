"""日志查询工具。

从 data/logs 与服务日志中按时间范围、关键字、级别检索，
并支持统计错误频次、定位异常堆栈等。
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta
from typing import Any

from app.config import get_settings
from langchain_core.tools import tool


def _search_logs(
    service: str,
    keyword: str | None = None,
    level: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """search_logs 工具的实现：按条件检索日志，供工具与 error_summary 复用。"""
    def _to_dt(value: str | None) -> datetime | None:
        """把时间字符串解析成不带时区的 datetime（统一按墙钟时间比较）。"""
        if not value:
            return None
        value = value.strip()
        if not value:
            return None
        normalized = value.replace("Z", "+00:00").replace(",", ".")
        try:
            dt = datetime.fromisoformat(normalized)
        except ValueError:
            return None
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)  # 统一墙钟时间，避免 aware/naive 混用比较报错
        return dt

    log_dir = get_settings().log_dir
    file_path = os.path.join(log_dir, f"{service}.log")
    if not os.path.isfile(file_path):
        return []

    since_dt = _to_dt(since)
    until_dt = _to_dt(until)
    keyword_l = keyword.strip().lower() if keyword else None
    level_l = level.strip().upper() if level else None

    ts_re = re.compile(
        r"^\s*(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}"
        r"(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?)"
    )
    level_re = re.compile(r"^\s*\[?([A-Za-z]+)\]?\s*(.*)$", re.DOTALL)
    known_levels = {
        "DEBUG", "INFO", "WARN", "WARNING", "ERROR",
        "FATAL", "CRITICAL", "TRACE",
    }

    records: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        for lineno, raw in enumerate(f, 1):
            line = raw.rstrip("\n")
            m = ts_re.match(line)
            if m:
                ts_text = m.group(1)
                rest = line[m.end():]
                lvl = None
                msg = rest
                lm = level_re.match(rest)
                if lm and lm.group(1).upper() in known_levels:
                    lvl = lm.group(1).upper()
                    msg = lm.group(2)
                current = {
                    "_dt": _to_dt(ts_text),
                    "timestamp": ts_text,
                    "level": lvl,
                    "message": msg.strip(),
                    "line": lineno,
                }
                records.append(current)
            elif current is not None:
                # 续行（堆栈等）折叠进上一条的 message
                current["message"] += "\n" + line.strip()

    matched: list[dict[str, Any]] = []
    for rec in records:
        dt = rec["_dt"]
        if since_dt is not None and (dt is None or dt < since_dt):
            continue
        if until_dt is not None and (dt is None or dt > until_dt):
            continue
        if level_l is not None and (rec["level"] or "") != level_l:
            continue
        if keyword_l is not None and keyword_l not in rec["message"].lower():
            continue
        matched.append(rec)

    # 时间倒序（无法解析时间的排在最后）
    matched.sort(key=lambda r: (r["_dt"] is not None, r["_dt"]), reverse=True)

    if limit and limit > 0:
        matched = matched[:limit]

    result: list[dict[str, Any]] = []
    for rec in matched:
        result.append({
            "service": service,
            "timestamp": rec["timestamp"],
            "level": rec["level"],
            "message": rec["message"],
            "file": os.path.basename(file_path),
            "line": rec["line"],
        })
    return result


@tool
def search_logs(
    service: str,
    keyword: str | None = None,
    level: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """按服务名检索日志，支持 keyword/level/since/until（ISO 时间）过滤，返回时间倒序的日志行。"""
    return _search_logs(
        service=service,
        keyword=keyword,
        level=level,
        since=since,
        until=until,
        limit=limit,
    )


def _parse_window(window: str | None) -> timedelta:
    """把 ``"1h"``/``"30m"``/``"1d"`` 解析成 timedelta，失败时回退 1 小时。"""
    text = (window or "1h").strip().lower()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*([smhdw])$", text)
    if not m:
        return timedelta(hours=1)
    seconds_per_unit = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
    return timedelta(seconds=float(m.group(1)) * seconds_per_unit[m.group(2)])


def _signature(msg: str) -> str:
    """把错误消息首行归一化成「错误签名」：时间戳/UUID/IP/数字 → 占位符。"""
    line = msg.splitlines()[0].strip() if msg else ""
    line = re.sub(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?", "<TS>", line)
    line = re.sub(
        r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
        "<UUID>", line,
    )
    line = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<IP>", line)
    line = re.sub(r"\b\d+(?:\.\d+)?\b", "<N>", line)
    return re.sub(r"\s+", " ", line).strip()


@tool
def error_summary(service: str, window: str = "1h") -> dict[str, Any]:
    """统计某服务时间窗内 ERROR/FATAL/CRITICAL 错误摘要（Top 签名、堆栈线索）。window 如 "1h"/"30m"/"1d"。"""
    window = (window or "1h").strip()
    now = datetime.now()
    since_dt = now - _parse_window(window)

    logs = _search_logs(
        service=service,
        since=since_dt.isoformat(),
        until=now.isoformat(),
        limit=0,  # 0 表示不限制，取时间窗内全部日志
    )

    error_levels = {"ERROR", "FATAL", "CRITICAL"}
    errors = [r for r in logs if (r.get("level") or "") in error_levels]

    # 按错误签名聚合
    sig_counts: dict[str, int] = {}
    sig_examples: dict[str, str] = {}
    level_counts: dict[str, int] = {}
    for r in errors:
        sig = _signature(r["message"]) or "(empty)"
        sig_counts[sig] = sig_counts.get(sig, 0) + 1
        sig_examples.setdefault(sig, r["message"])
        lvl = r["level"] or "UNKNOWN"
        level_counts[lvl] = level_counts.get(lvl, 0) + 1

    top = sorted(sig_counts.items(), key=lambda kv: kv[1], reverse=True)[:10]
    top_signatures = [
        {"signature": sig, "count": cnt, "example": sig_examples[sig][:300]}
        for sig, cnt in top
    ]

    # 堆栈线索（最多取 3 条不同的）
    stack_markers = ("Traceback", "File \"", "Caused by", "\tat ", "Exception in thread")
    sample_stacktraces: list[str] = []
    for r in errors:
        msg = r["message"]
        if any(marker in msg for marker in stack_markers) and msg not in sample_stacktraces:
            sample_stacktraces.append(msg)
            if len(sample_stacktraces) >= 3:
                break

    return {
        "service": service,
        "window": window,
        "since": since_dt.isoformat(),
        "until": now.isoformat(),
        "total_errors": len(errors),
        "level_breakdown": level_counts,
        "top_signatures": top_signatures,
        "sample_stacktraces": sample_stacktraces,
    }
