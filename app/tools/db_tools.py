"""MySQL 查询工具。

查询表结构、执行只读 SQL、查看慢查询等（仅限只读诊断用途）。
"""
from __future__ import annotations

import logging
from typing import Any

import pymysql

from app.config import get_settings
from langchain_core.tools import tool

logger = logging.getLogger(__name__)


@tool
def list_tables(database: str | None = None) -> list[str]:
    """列出库中的表（database 缺省用配置里的库）。"""
    settings = get_settings()
    database = database or settings.mysql_database

    try:
        conn = pymysql.connect(
            host=settings.mysql_host,
            user=settings.mysql_user,
            password=settings.mysql_password.get_secret_value(),
            port=settings.mysql_port,
            database=database,
            charset="utf8mb4",
            connect_timeout=3,
        )
    except Exception as exc:  # noqa: BLE001 —— 服务不可达时返回错误而非抛出，避免 agent 崩溃
        logger.exception("list_tables 连接 MySQL 失败")
        return {"error": f"无法连接 MySQL: {exc}"}
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cursor:
            cursor.execute("SHOW TABLES")
            rows = cursor.fetchall()
    except Exception as exc:  # noqa: BLE001
        logger.exception("list_tables 查询 MySQL 失败")
        return {"error": f"MySQL 查询失败: {exc}"}
    finally:
        conn.close()

    # DictCursor 下每行形如 {"Tables_in_<db>": 表名}
    return [list(row.values())[0] for row in rows]


@tool
def describe_table(table: str) -> list[dict[str, Any]]:
    """返回表结构（列名/类型/约束）。"""
    settings = get_settings()
    # 标识符加反引号并转义内部反引号，防止拼接造成 SQL 注入
    safe_table = "`" + table.replace("`", "``") + "`"

    try:
        conn = pymysql.connect(
            host=settings.mysql_host,
            user=settings.mysql_user,
            password=settings.mysql_password.get_secret_value(),
            port=settings.mysql_port,
            database=settings.mysql_database,
            charset="utf8mb4",
            connect_timeout=3,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("describe_table 连接 MySQL 失败")
        return {"error": f"无法连接 MySQL: {exc}"}
    try:
        # 1. 查询这个表中的所有字段内容
        with conn.cursor(pymysql.cursors.DictCursor) as cursor:
            cursor.execute(f"DESCRIBE {safe_table}")
            raw_columns = cursor.fetchall()
    except Exception as exc:  # noqa: BLE001
        logger.exception("describe_table 查询 MySQL 失败")
        return {"error": f"MySQL 查询失败: {exc}"}
    finally:
        conn.close()

    # 2. 解析列名、类型、约束；3. 整理成字典列表返回
    columns: list[dict[str, Any]] = []
    for col in raw_columns:
        columns.append({
            "name": col.get("Field"),
            "type": col.get("Type"),
            "nullable": (col.get("Null") or "").upper() == "YES",
            "key": col.get("Key") or "",       # PRI / UNI / MUL
            "default": col.get("Default"),
            "extra": col.get("Extra") or "",   # auto_increment 等
        })
    return columns


_READONLY_LEADING = {"SELECT", "SHOW", "DESCRIBE", "DESC", "EXPLAIN"}


def _leading_keyword(sql: str) -> str:
    """去掉前导空白与注释，返回首句首个关键字（大写）。"""
    s = sql.strip()
    while s:
        if s.startswith("--"):
            nl = s.find("\n")
            s = s[nl + 1:] if nl != -1 else ""
            s = s.lstrip()
        elif s.startswith("/*"):
            end = s.find("*/")
            if end == -1:
                return ""
            s = s[end + 2:].lstrip()
        else:
            break
    if not s:
        return ""
    return s.split(None, 1)[0].upper()


@tool
def query_readonly(sql: str, limit: int = 100) -> list[dict[str, Any]]:
    """执行只读 SQL（仅 SELECT/SHOW/DESCRIBE/EXPLAIN），返回最多 limit 行。"""
    settings = get_settings()

    keyword = _leading_keyword(sql)
    if keyword not in _READONLY_LEADING:
        raise ValueError(
            f"仅允许只读查询（SELECT/SHOW/DESCRIBE/EXPLAIN），拒绝: {keyword or '(空语句)'}"
        )

    stmt = sql.strip().rstrip(";").strip()
    if ";" in stmt:
        raise ValueError("禁止多语句查询")

    if limit is None or limit <= 0:
        limit = 100
    limit = int(limit)

    try:
        conn = pymysql.connect(
            host=settings.mysql_host,
            user=settings.mysql_user,
            password=settings.mysql_password.get_secret_value(),
            port=settings.mysql_port,
            database=settings.mysql_database,
            charset="utf8mb4",
            connect_timeout=3,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("query_readonly 连接 MySQL 失败")
        return {"error": f"无法连接 MySQL: {exc}"}
    try:
        with conn.cursor() as cur:
            cur.execute("START TRANSACTION READ ONLY")
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(stmt)
            rows = cur.fetchall()
        conn.rollback()
    except Exception as exc:  # noqa: BLE001
        logger.exception("query_readonly 查询 MySQL 失败")
        return {"error": f"MySQL 查询失败: {exc}"}
    finally:
        conn.close()

    return rows[:limit]
