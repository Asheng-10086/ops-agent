"""RAG 检索模块。

流水线：loader -> splitter -> embeddings -> vector_store -> retriever。
对外提供 retrieve_docs 工具，供 knowledge 子 Agent 调用。
"""
from __future__ import annotations

from langchain_core.tools import tool

from app.rag.loader import DocumentLoader
from app.rag.retriever import Retriever
from app.rag.splitter import TextSplitter
from app.rag.vector_store import VectorStore

loader = DocumentLoader()
splitter = TextSplitter()
vector_store = VectorStore()
retriever = Retriever(loader=loader, splitter=splitter, vector_store=vector_store)


def _extract(doc) -> tuple[str, str]:
    """从检索结果（Document / dict / str）里拆出正文与来源。"""
    if isinstance(doc, str):
        return doc, "未知来源"
    if isinstance(doc, dict):
        content = doc.get("page_content") or doc.get("content") or str(doc)
        meta = doc.get("metadata") or {}
    else:
        content = getattr(doc, "page_content", None) or str(doc)
        meta = getattr(doc, "metadata", None) or {}
    source = meta.get("source") or meta.get("title") or meta.get("file") or "未知来源"
    return str(content), str(source)


@tool
def retrieve_docs(query: str, top_k: int = 5, filter: dict | None = None) -> list[dict]:
    """从企业知识库检索与 query 相关的文档片段，返回带来源的片段列表。

    filter: 可选，按片段 metadata 过滤，使用 Chroma where 语法（即 LangChain 官方
    as_retriever(search_kwargs={"filter": ...}) 的写法）。片段 metadata 只有两个字段：
      - title: 文件名（不含扩展名），如 "03-deployment-config"
      - source: 文档完整路径，如 "data/docs/03-deployment-config.md"
    示例：
      {"title": "03-deployment-config"}                          # 只看这一篇文档
      {"title": {"$in": ["01-service-topology", "02-troubleshooting-guide"]}}  # 任一匹配
    推荐按 title 过滤（source 是完整路径，精确匹配易写错）。不确定时省略 filter，返回全局最相关片段。
    """
    docs = retriever.retrieve(query, top_k=top_k, filter=filter) or []
    results: list[dict] = []
    for doc in docs:
        content, source = _extract(doc)
        results.append({"content": content, "source": source})
    return results
