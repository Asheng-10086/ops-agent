"""存储生命周期清理：checkpoint（会话线程）与 offload（摘要落盘文件）的过期删除。

checkpointer 在 OSS 没有 TTL，只能手动 delete_thread；这里用「最后活跃时间」注册表
判断哪些 thread 超过 N 天没动再删。offload 文件（SummarizationMiddleware 写的
/conversation_history/{session_id}.md）按文件 mtime 删。

用法：
  1. build_agent 里 register(check_pointer, offload_dir)；
  2. invoke_agent 里 touch(thread_id) 记活跃时间；
  3. 定时任务调 cleanup(days=...)（start_maintenance 或自己的 scheduler），或按需调。
"""
from __future__ import annotations

import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

_checkpointer = None                 # 由 register() 注入
_offload_dir: str | None = None
_last_active: dict[str, float] = {}  # thread_id -> 最后活跃时间戳


def register(checkpointer, offload_dir: str) -> None:
    """在 build_agent 里注册 checkpointer 和 offload 目录。"""
    global _checkpointer, _offload_dir
    _checkpointer = checkpointer
    _offload_dir = offload_dir


def touch(thread_id: str) -> None:
    """记录某 thread 的最后活跃时间（在 invoke_agent 开头调用）。"""
    _last_active[thread_id] = time.time()


def cleanup(days: int = 30, exclude_thread_id: str | None = None) -> dict[str, int]:
    """删除 N 天未活跃的 thread 和过期 offload 文件，返回 {"threads": n, "files": m}。

    exclude_thread_id: 永不删除的 thread（比如当前会话）。
    """
    cutoff = time.time() - days * 86400
    stats = {"threads": 0, "files": 0}

    # 1) checkpoint（会话线程）清理
    if _checkpointer is not None:
        for tid, ts in list(_last_active.items()):
            if tid == exclude_thread_id:
                continue
            if ts < cutoff:
                try:
                    _checkpointer.delete_thread(tid)
                except Exception:
                    continue
                _last_active.pop(tid, None)
                stats["threads"] += 1

    # 2) offload（摘要落盘文件）清理
    if _offload_dir and os.path.isdir(_offload_dir):
        for fn in os.listdir(_offload_dir):
            p = os.path.join(_offload_dir, fn)
            if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                try:
                    os.remove(p)
                except OSError:
                    continue
                stats["files"] += 1

    return stats


def start_maintenance(interval_hours: int = 24, days: int = 30) -> None:
    """启动后台线程定时清理（daemon，随进程退出自动停止）。"""
    def _loop() -> None:
        while True:
            time.sleep(interval_hours * 3600)
            stats = cleanup(days=days)
            if stats["threads"] or stats["files"]:
                logger.info("[lifecycle] 清理了 %s", stats)

    threading.Thread(target=_loop, daemon=True, name="lifecycle-maintenance").start()
