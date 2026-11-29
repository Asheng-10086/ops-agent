""""""
from __future__ import annotations

import logging
import time

from langchain_core.callbacks import BaseCallbackHandler

from app.config import get_settings


logger = logging.getLogger("agent.trace")

class LoggingCallbackHandler(BaseCallbackHandler):

    def __init__(self) -> None:
        self._tool_start: dict[str, tuple[str, float]] = {}
        self._llm_start: dict[str,tuple[str, float, dict]] = {}
        self.metrics: list[dict] = []

    def on_tool_start(self, serialized, input_str, *, run_id, parent_run_id=None, tags=None, metadata=None, inputs=None, **kwargs):
        name = (serialized or {}).get("name") or "unknown"
        self._tool_start[run_id] = (name, time.time())
        logger.info("工具开始执行：名字：%s 开始时间：%.2f", name, time.time())

    def on_tool_end(self, output, *, run_id, parent_run_id=None, **kwargs):
        meta = self._tool_start.pop(run_id, None)
        name, t0 = meta if meta else ("unknown", None)
        elapsed = f"{time.time() - t0:.3f}s" if t0 else "-"
        logger.info("工具调用结束：名字：%s 调用用时：%s", name, elapsed)

    def on_tool_error(self, error, *, run_id, parent_run_id=None, **kwargs):
        meta = self._tool_start.pop(run_id, None)
        name, t0 = meta if meta else ("unknown", None)
        elapsed = f"{time.time() - t0:.3f}s" if t0 else "-"
        logger.error("工具调用出错：名字：%s 调用用时：%s 错误信息：%s", name, elapsed, error)

    def on_llm_start(self, serialized, prompts, *, run_id, parent_run_id = None, tags = None, metadata = None, **kwargs):
        model = ((serialized or {}).get("kwargs") or {}).get("model") \
            or (serialized or {}).get("name") or "unknown"
        self._llm_start[run_id] = (model, time.time(), metadata or {})
        logger.info("模型调用已经启动：模型名字：%s, 模型调用时间：%.2f", model,time.time())

    def on_llm_end(self, response, *, run_id, parent_run_id = None, tags = None, **kwargs):
        
        model_meta = self._llm_start.pop(run_id,None)
        model, t0, meta = model_meta if model_meta else ("unknown",None,None)
        elapsed = f"{time.time() - t0:.3f}s" if t0 else "-"
        
        # 算消耗的 token（输入 + 输出），两个来源防御式兜底
        usage: dict = {}
        if response.generations and response.generations[0]:
            gen = response.generations[0][0]
            usage = getattr(gen.message, "usage_metadata", None) or {}
        input_tokens = usage.get("input_tokens", 0)
        output_tokens = usage.get("output_tokens", 0)

        # 标准字段没有时，退回 OpenAI 原生的 llm_output
        if not input_tokens and not output_tokens:
            tok = (response.llm_output or {}).get("token_usage") or \
                  (response.llm_output or {}).get("usage") or {}
            input_tokens = tok.get("prompt_tokens", 0) or tok.get("input_tokens", 0)
            output_tokens = tok.get("completion_tokens", 0) or tok.get("output_tokens", 0)

        settings = get_settings()
        cost = input_tokens / 1_000_000 * settings.llm_input_price + \
               output_tokens / 1_000_000 * settings.llm_output_price
        
        latency_ms = (time.time() - t0) * 1000.0 #将耗时转化为整数存储到建立好的数据表中
        self.metrics.append({
            "model": model, "input_tokens": input_tokens, "output_tokens": output_tokens,
            "cost": cost, "latency_ms": latency_ms, "error": None,
        })

        logger.info(
            "模型调用结束：模型=%s 耗时=%ss 输入token=%d 输出token=%d 成本=%.6f元",
            model, elapsed, input_tokens, output_tokens, cost,
        )

    def on_llm_error(self, error, *, run_id, parent_run_id = None, tags = None, **kwargs):
        model_meta = self._llm_start.pop(run_id,None)
        model, t0, meta = model_meta if model_meta else ("unknown",None,None)
        elapsed = f"{time.time() - t0:.3f}s" if t0 else "-"
        latency_ms = (time.time() - t0) * 1000.0
        self.metrics.append({
            "model": model, "input_tokens": 0, "output_tokens": 0,
            "cost": 0, "latency_ms": latency_ms, "error": error,
        })
        logger.error("模型调用出错，调用失败：模型名字：%s, 调用用时：%s, error：%s",model,elapsed,error)
        