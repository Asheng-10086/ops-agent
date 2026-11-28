"""知识库管理：文档上传 / 按路径手动入库 / 删除 / 列表。

增量方式改为「手动指定路径」：用户改完文件后，把新增 / 改动的源路径提交给
ingest_paths()，只入库这些文件（按稳定 id 覆盖旧片段）。不再自动按 mtime 扫描。
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from app.rag import loader, retriever
from app.rag.loader import SUPPORTED_SUFFIXES

logger = logging.getLogger(__name__)

# 入库会读写共享的 retriever 单例，串行化避免竞态。
_ingest_lock = threading.Lock()


def _sanitize_name(filename: str) -> str:
    """取文件名、去目录成分、校验扩展名，拒绝路径穿越与不支持的类型。"""
    name = Path(filename).name.strip()
    if not name or name in {".", ".."}:
        raise ValueError("文件名无效")
    if Path(name).suffix.lower() not in SUPPORTED_SUFFIXES:
        raise ValueError(f"不支持的文件类型，仅支持 {', '.join(sorted(SUPPORTED_SUFFIXES))}")
    return name


def _resolve_path(raw: str) -> Path:
    """把用户填的路径解析成文件 Path。

    - 绝对路径直接用；
    - 相对路径先按 docs_dir 下解析（用户填文件名或相对 docs_dir 的路径），
      否则按 CWD 解析（用户填了 data/docs/xxx.md 这类完整相对路径）。
    """
    raw = raw.strip()
    if not raw:
        raise ValueError("路径为空")
    p = Path(raw)
    if p.is_absolute():
        return p
    under_docs = loader.docs_dir / p
    if under_docs.is_file():
        return under_docs
    return p


def ingest_paths(paths: list[str]) -> dict[str, Any]:
    """手动增量：只入库指定路径的文件（新增/改动均可，按稳定 id 覆盖）。

    返回 {ingested, chunks, errors}；全部路径无效时抛 ValueError。
    """
    resolved: list[Path] = []
    errors: list[str] = []
    for raw in paths:
        try:
            p = _resolve_path(raw)
            if not p.is_file():
                raise ValueError(f"文件不存在: {raw}")
            if p.suffix.lower() not in SUPPORTED_SUFFIXES:
                raise ValueError(f"不支持的文件类型: {raw}")
            resolved.append(p)
        except ValueError as exc:
            errors.append(str(exc))

    if not resolved:
        raise ValueError("；".join(errors) or "未指定任何有效路径")

    with _ingest_lock:
        chunks = retriever.ingest_paths(resolved)
    return {"ingested": [str(p) for p in resolved], "chunks": chunks, "errors": errors}


def upload_document(filename: str, content: bytes) -> dict[str, Any]:
    """上传（校验 + 落盘）并入库单个新文档。"""
    with _ingest_lock:
        name = _sanitize_name(filename)
        loader.docs_dir.mkdir(parents=True, exist_ok=True)
        target = loader.docs_dir / name
        target.write_bytes(content)
        chunks = retriever.ingest_paths([target])
    return {"filename": target.name, "chunks": chunks}


def remove_file(name: str) -> int:
    """删除文档文件并清掉其全部向量片段，返回清除的片段数。"""
    safe = Path(name).name
    if safe != name or safe in {".", ".."}:
        raise ValueError("文件名无效")

    with _ingest_lock:
        target = loader.docs_dir / safe
        if not target.is_file():
            raise FileNotFoundError(name)
        removed = retriever.delete_source(str(target))
        target.unlink(missing_ok=True)
        return removed


def list_docs() -> list[dict[str, Any]]:
    """列出 docs_dir 下的受支持文档（含 source 路径，便于用户复制到「更新」输入框）。"""
    docs_dir = loader.docs_dir
    out: list[dict[str, Any]] = []
    if not docs_dir.is_dir():
        return out

    for p in sorted(docs_dir.glob("*")):
        if not p.is_file() or p.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        stat = p.stat()
        out.append({
            "filename": p.name,
            "source": str(p),
            "size": stat.st_size,
            "mtime": stat.st_mtime,
        })
    return out
