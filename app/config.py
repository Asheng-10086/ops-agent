"""全局配置。

统一从 .env 读取所有配置项（pydantic-settings），向各模块提供 LLM、向量库、
数据源、日志、路径等连接信息。

每个字段都用 ``Field(validation_alias=...)`` 显式声明对应的环境变量名
（UPPER_SNAKE_CASE），并保留默认值作为兜底。字段名与环境变量名一致时是
一一对应关系，不一致的映射如下：
    openai_api_key     -> DEEPSEEK_API_KEY
    embeddings_api_key -> EMBEDDING_API_KEY
    api_key            -> WEB_API_KEY
    user_api_keys      -> WEB_API_KEYS

用法：
    from app.config import get_settings
    s = get_settings()
    s.mysql_host  # 读 MYSQL_HOST
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用配置。字段对应 .env 中的变量，缺失时使用 Field 里的默认值。"""

    @field_validator("mysql_port", "redis_port")
    @classmethod
    def _check_port(cls, v: int) -> int:
        if not 1 <= v <= 65535:
            raise ValueError(f"端口必须在 1-65535 之间，收到 {v}")
        return v

    @field_validator("redis_db")
    @classmethod
    def _check_redis_db(cls, v: int) -> int:
        if v < 0:
            raise ValueError("redis_db 不能为负")
        return v

    @field_validator("llm_base_url", "embeddings_base_url", "es_host")
    @classmethod
    def _check_url(cls, v: str) -> str:
        p = urlparse(v)
        if p.scheme not in ("http", "https") or not p.netloc:
            raise ValueError(f"URL 格式非法: {v}")
        return v

    @field_validator("log_level")
    @classmethod
    def _check_log_level(cls, v: str) -> str:
        if v.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"log_level 非法: {v}")
        return v.upper()

    @field_validator("openai_api_key")
    @classmethod
    def _require_llm_key(cls, v: SecretStr) -> SecretStr:
        val = v.get_secret_value().strip()
        if not val or val.startswith("sk-xxx"):
            raise ValueError("DEEPSEEK_API_KEY 未配置或仍是占位符")
        return v

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- LLM ----
    llm_provider: str = Field(default="openai", validation_alias="LLM_PROVIDER")
    # 实际密钥走 DeepSeek（OpenAI 兼容接口）。字段名沿用 openai_api_key 以兼容旧调用方，
    # 对应的 env 变量是 DEEPSEEK_API_KEY。
    openai_api_key: SecretStr = Field(default="", validation_alias="DEEPSEEK_API_KEY")
    llm_model: str = Field(default="deepseek-chat", validation_alias="LLM_MODEL")
    llm_base_url: str = Field(default="https://api.deepseek.com/v1", validation_alias="LLM_BASE_URL")
    # 成本核算单价：单位「元 / 百万 token」，仅用于指标统计，不影响实际 API 计费。
    llm_input_price: float = Field(default=2.0, validation_alias="LLM_INPUT_PRICE")
    llm_output_price: float = Field(default=8.0, validation_alias="LLM_OUTPUT_PRICE")

    # ---- Embeddings / 重排序 ----
    embeddings_model_name: str = Field(default="BAAI/bge-m3", validation_alias="EMBEDDINGS_MODEL_NAME")
    embeddings_base_url: str = Field(default="https://api.siliconflow.cn/v1", validation_alias="EMBEDDINGS_BASE_URL")
    embeddings_api_key: SecretStr = Field(default="", validation_alias="EMBEDDING_API_KEY")
    rerank_model_name: str = Field(default="BAAI/bge-reranker-v2-m3", validation_alias="RERANK_MODEL_NAME")

    # ---- 向量库 ----
    vector_db_type: str = Field(default="chroma", validation_alias="VECTOR_DB_TYPE")
    chroma_persist_dir: str = Field(default="./data/vector_store", validation_alias="CHROMA_PERSIST_DIR")

    # ---- MySQL ----
    mysql_host: str = Field(default="127.0.0.1", validation_alias="MYSQL_HOST")
    mysql_port: int = Field(default=3306, validation_alias="MYSQL_PORT")
    mysql_user: str = Field(default="root", validation_alias="MYSQL_USER")
    mysql_password: SecretStr = Field(default="", validation_alias="MYSQL_PASSWORD")
    mysql_database: str = Field(default="", validation_alias="MYSQL_DATABASE")

    # ---- Redis ----
    redis_host: str = Field(default="127.0.0.1", validation_alias="REDIS_HOST")
    redis_port: int = Field(default=6379, validation_alias="REDIS_PORT")
    redis_password: SecretStr = Field(default="", validation_alias="REDIS_PASSWORD")
    redis_db: int = Field(default=0, validation_alias="REDIS_DB")

    # ---- Elasticsearch ----
    es_host: str = Field(default="http://127.0.0.1:9200", validation_alias="ES_HOST")
    es_user: str = Field(default="", validation_alias="ES_USER")
    es_password: SecretStr = Field(default="", validation_alias="ES_PASSWORD")

    # ---- 日志 / Docker / 路径 ----
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")  # 应用自身日志级别（DEBUG/INFO/WARNING/ERROR）
    log_dir: str = Field(default="./data/logs", validation_alias="LOG_DIR")  # 诊断 Agent 读的样例日志（保持不动）
    app_log_dir: str = Field(default="./logs", validation_alias="APP_LOG_DIR")  # 应用自身日志输出目录（与样例日志分离）
    docker_compose_file: str = Field(default="./docker-compose.yml", validation_alias="DOCKER_COMPOSE_FILE")
    docs_dir: str = Field(default="./data/docs", validation_alias="DOCS_DIR")
    backend_root_dir: str = Field(default="./app", validation_alias="BACKEND_ROOT_DIR")

    # ---- 网页端鉴权 ----
    api_key: SecretStr = Field(default="", validation_alias="WEB_API_KEY")  # 单 key 回退：未配 user_api_keys 时，此 key 对应 default_user
    # 多用户映射："key:user_id,key2:user_id2"。配置后服务端按 key 推导 user_id，客户端不再自行传 user_id。
    user_api_keys: str = Field(default="", validation_alias="WEB_API_KEYS")


# ---- 运行时覆盖（前端「设置」页写入，叠加在 .env 之上） ----

# 允许在前端编辑、通过运行时覆盖生效的路径类字段；其余字段仍需改 .env。
EDITABLE_PATH_FIELDS: tuple[str, ...] = (
    "log_dir",
    "docs_dir",
    "app_log_dir",
    "chroma_persist_dir",
    "docker_compose_file",
    "backend_root_dir",
)

# 这些字段在 import / 启动时被固化成常量或单例，保存后需重启服务才生效。
RESTART_REQUIRED_FIELDS: frozenset[str] = frozenset({
    "docs_dir",            # DocumentLoader 在 import 时用 DOCS_DIR 快照构建
    "app_log_dir",         # setup_logging 在启动时按此目录落盘
    "chroma_persist_dir",  # VectorStore 在 import 时用 PERSIST_DIR 快照构建
    "backend_root_dir",    # build_agent 在启动时按 BACKEND_ROOT_DIR 构建后端
})

# 项目根目录（app/config.py 的上上级），让运行时配置文件路径不依赖 CWD。
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_SETTINGS_FILE = _PROJECT_ROOT / "data" / "runtime_settings.json"


def _load_runtime_overrides() -> dict[str, str]:
    """读取前端保存的运行时覆盖（仅 EDITABLE_PATH_FIELDS），失败时返回空。"""
    try:
        if RUNTIME_SETTINGS_FILE.is_file():
            data = json.loads(RUNTIME_SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {k: str(v) for k, v in data.items() if k in EDITABLE_PATH_FIELDS}
    except (OSError, ValueError):
        pass
    return {}


def save_runtime_overrides(overrides: dict[str, str]) -> None:
    """把前端提交的路径覆盖写入运行时配置文件。"""
    RUNTIME_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    RUNTIME_SETTINGS_FILE.write_text(
        json.dumps(overrides, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _build_settings() -> Settings:
    """构造 Settings：先读 .env，再叠加运行时覆盖（覆盖优先）。"""
    settings = Settings()
    overrides = _load_runtime_overrides()
    if overrides:
        settings = settings.model_copy(update=overrides)
    return settings


# 全局单例（惰性初始化，避免 import 时强制读取 .env）
_settings: Settings | None = None


def get_settings() -> Settings:
    """获取全局配置单例（含 .env 默认值 + 前端运行时覆盖）。"""
    global _settings
    if _settings is None:
        _settings = _build_settings()
    return _settings


def reload_settings() -> None:
    """丢弃缓存单例，下次 get_settings() 时重新读取 .env 与运行时覆盖。"""
    global _settings
    _settings = None
