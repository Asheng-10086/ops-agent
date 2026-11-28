"""知识库入库入口。

用法：
    python -m app.rag.ingest                       # 全量入库 docs_dir 下所有文档
    python -m app.rag.ingest <路径1> <路径2> ...      # 只入库指定路径的文件（手动增量）

手动增量见 app/rag/manage.py 的 ingest_paths：只处理用户给出的路径（新文件/改动文件），
按稳定 id 覆盖旧片段，不再自动按 mtime 扫描。
"""
from __future__ import annotations

import sys

from app.rag import retriever
from app.rag.manage import ingest_paths


def main() -> int:
    args = sys.argv[1:]
    if args:
        result = ingest_paths(args)
        print(f"入库完成：{len(result['ingested'])} 个文件，共 {result['chunks']} 个片段")
        for err in result["errors"]:
            print(f"  [跳过] {err}")
        return result["chunks"]

    count = retriever.ingest()
    if count == 0:
        print("未找到可入库的文档：请把 Markdown/PDF/Word 放到 data/docs/ 下。")
    else:
        print(f"全量入库完成：共 {count} 个片段")
    return count


if __name__ == "__main__":
    raise SystemExit(main())
