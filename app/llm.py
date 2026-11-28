"""LLM 客户端工厂。

提供全局单例 get_llm()，统一从 Settings 读取模型/密钥/基地址，
避免每个模块各自 new 一个客户端。
"""
from __future__ import annotations

from langchain_openai import ChatOpenAI
import logging
from app.config import get_settings
logger = logging.getLogger(__name__)
_llm: ChatOpenAI | None = None


def get_llm() -> ChatOpenAI:
    """获取全局 LLM 单例（惰性初始化）。

    默认走 OpenAI 兼容接口（可通过 llm_base_url 指向 DeepSeek 等兼容端点）。
    若 llm_provider 未来要支持其它厂商，在此处扩展即可。
    """
    global _llm
    if _llm is None:
        settings = get_settings()
        _llm = ChatOpenAI(
            model=settings.llm_model,
            api_key=settings.openai_api_key.get_secret_value() or None,
            base_url=settings.llm_base_url or None,
            temperature=0,
            timeout=30,
            max_retries=2,
        )
        logger.info("初始化 LLM model=%s base_url=%s", settings.llm_model, settings.llm_base_url)
    return _llm
