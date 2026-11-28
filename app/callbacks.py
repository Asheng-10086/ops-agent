""""""
from __future__ import annotations

import logging
import time

from langchain_core.callbacks import BaseCallbackHandler

logger = logging.getLogger("agent.trace")


class LoggingCallbackHandler(BaseCallbackHandler):

    def __init__(self) -> None:
        self._tool_start: dict[str, tuple[str, float]] = {}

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
