"""Function Calling 工具层。

每个工具函数用 @tool 装饰，按职责分成诊断组与数据源组，
供 create_deep_agent 的对应子 Agent 使用。
"""
from __future__ import annotations

from app.tools import config_tools, db_tools, es_tools, log_tools, redis_tools

# 诊断组（日志 + 配置）
diagnosis_tools = [
    log_tools.search_logs,
    log_tools.error_summary,
    config_tools.read_compose,
    config_tools.check_port,
    config_tools.check_dependency_status,
]

# 数据源组（MySQL + Redis + ES）
data_source_tools = [
    db_tools.list_tables,
    db_tools.describe_table,
    db_tools.query_readonly,
    redis_tools.get_key,
    redis_tools.scan_keys,
    redis_tools.get_info,
    es_tools.list_indices,
    es_tools.get_mapping,
    es_tools.search_docs,
]

__all__ = ["diagnosis_tools", "data_source_tools"]
