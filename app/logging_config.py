"""统一日志初始化：console + 滚动文件，进程内只初始化一次。

用法：
    from app.logging_config import setup_logging
    setup_logging()

在 CLI（app/main.py 的 main()）和 Web（app/server.py 模块加载）两个入口最早处调用。
之后各模块只需 logging.getLogger(__name__) 打日志即可，无需再管 handler / 格式。

日志文件落在 ``settings.app_log_dir/ops-agent.log``，超过 maxBytes 自动滚动，
保留 backupCount 份历史。应用日志目录与 ``settings.log_dir``（给诊断 Agent 读的
样例日志）刻意分离，避免 Agent 把自己的运行日志当业务日志分析。
"""
from __future__ import annotations

import logging
import logging.handlers
import re
import os

from app.config import get_settings

_configured = False

class SecretRedactFilter(logging.Filter):

    _KV_RE = re.compile(
        r"(?i)(\b(?:api[_-]?key|apikey|password|passwd|secret|token|authorization)\b)"
        r"[\"']?\s*[:=]\s*[\"']?[^\"'\s,;]+"
    )
    _SK_RE = re.compile(r"(?i)\bsk-[A-Za-z0-9_-]+\b")

    def filter(self, record: logging.LogRecord):
        try:
            msg = record.getMessage()
        except Exception:
            return True
        
        msg = self._KV_RE.sub("\1=xxxxx",msg)
        msg = self._SK_RE.sub("sk-xxxxx",msg)
        record.msg = msg
        record.args = None
        return True


def setup_logging(force: bool = False) -> None:
    """配置根 logger（console + 滚动文件）并降噪第三方库。幂等，重复调用无副作用。

    Args:
        force: 为 True 时清空根 logger 已有 handler 后重新配置（通常无需）。
    """
    global _configured
    if _configured and not force:
        return

    settings = get_settings()
    level = getattr(logging, (settings.log_level or "INFO").upper(), logging.INFO)

    os.makedirs(settings.app_log_dir, exist_ok=True)
    file_path = os.path.join(settings.app_log_dir, "ops-agent.log")

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console = logging.StreamHandler()
    console.setFormatter(formatter)

    # 按大小滚动，避免日志无限增长；10MB 一份，保留 5 份历史
    file_handler = logging.handlers.RotatingFileHandler(
        file_path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    root = logging.getLogger()
    if force:
        for h in list(root.handlers):
            root.removeHandler(h)
    root.setLevel(level)

    redact_filter = SecretRedactFilter()
    console.addFilter(redact_filter)
    file_handler.addFilter(redact_filter)
    root.addHandler(console)
    root.addHandler(file_handler)

    # 降噪：这些库默认 DEBUG 会刷屏
    for noisy in ("httpx", "chromadb", "urllib3", "openai", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _configured = True
