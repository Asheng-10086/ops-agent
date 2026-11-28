"""兼容性再导出层（已废弃）。

所有配置项已统一收敛到 app/config.py 的 Settings，从 .env 读取。
这里只保留向后兼容的模块级常量，让旧代码 `from app.args import X` 仍能工作。

新代码请直接：
    from app.config import get_settings
    s = get_settings()
    s.embeddings_model_name   # 取代 EMBEDDINGS_MODEL_NAME
    s.chroma_persist_dir      # 取代 PERSIST_DIR
    s.backend_root_dir        # 取代 BACKEND_ROOT_DIR
"""
from __future__ import annotations

from app.config import get_settings

_settings = get_settings()

DOCS_DIR = _settings.docs_dir
EMBEDDINGS_MODEL_NAME = _settings.embeddings_model_name
EMBEDDINGS_BASE_URL = _settings.embeddings_base_url
RERANK_MODEL_NAME = _settings.rerank_model_name
PERSIST_DIR = _settings.chroma_persist_dir
BACKEND_ROOT_DIR = _settings.backend_root_dir
MYSQL_DATABASE = _settings.mysql_database

# 非配置常量（长期记忆入库时保留的元信息字段）
LONG_TERM_RESERVED_META = {"id", "memory_type", "importance", "created_at"}
