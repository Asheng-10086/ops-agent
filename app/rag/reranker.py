"""重排序器。

对混合检索召回的候选片段做精排，提升 top-k 精度。
基于 SiliconFlow 的 BAAI/bge-reranker-v2-m3（与 bge-m3 embedding 同一端点、同一 API key）。
用法对齐 LangChain 的 CohereRerank：``compress_documents(docs, query)``。
"""
from __future__ import annotations

import httpx
from langchain_core.documents import Document

from app.args import EMBEDDINGS_BASE_URL, RERANK_MODEL_NAME
from app.config import get_settings


class SiliconFlowReranker:
    """调用 SiliconFlow /rerank 端点，把候选文档按相关度重排。

    返回结果按 relevance_score 降序，并在每个文档的 metadata 里写入 ``rerank_score``。
    """

    def __init__(
        self,
        model: str = RERANK_MODEL_NAME,
        base_url: str = EMBEDDINGS_BASE_URL,
        top_n: int = 5,
        timeout: float = 30.0,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.top_n = top_n
        self.timeout = timeout
        self._api_key = get_settings().embeddings_api_key.get_secret_value() or None

    def compress_documents(
        self,
        documents: list[Document],
        query: str,
        top_n: int | None = None,
    ) -> list[Document]:
        """返回按相关度降序的前 top_n 个文档（并写入 rerank_score）。"""
        if not documents:
            return []

        n = top_n or self.top_n
        texts = [d.page_content for d in documents]

        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        resp = httpx.post(
            f"{self.base_url}/rerank",
            headers=headers,
            json={
                "model": self.model,
                "query": query,
                "documents": texts,
                "top_n": min(n, len(texts)),
                "return_documents": False,
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()

        reranked: list[Document] = []
        for item in resp.json().get("results", []):
            idx = item.get("index")
            score = item.get("relevance_score")
            if idx is None or idx >= len(documents):
                continue
            doc = documents[idx]
            doc.metadata = {**(doc.metadata or {}), "rerank_score": score}
            reranked.append(doc)
        return reranked[:n]
