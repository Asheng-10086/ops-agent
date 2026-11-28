"""检索器。

把 loader/splitter/embeddings/vector_store 串成一条检索链路，
对外暴露 `retrieve(query)`：稠密向量（语义）+ BM25（关键词）混合检索，
用 RRF（Reciprocal Rank Fusion）融合排序。
"""
from __future__ import annotations

import logging
import re
from typing import Any

from langchain_classic.retrievers.ensemble import EnsembleRetriever
from langchain_community.retrievers import BM25Retriever
from langchain_core.documents import Document

from app.rag.reranker import SiliconFlowReranker

logger = logging.getLogger(__name__)

# 英文/数字按整体单词；中文按相邻两字（bigram）切分，避免无空格导致整段成一个 token
_ASCII_TOKEN = re.compile(r"[A-Za-z0-9_]+")
_CJK = re.compile(r"[一-鿿]")


def _bigrams(chars: list[str]) -> list[str]:
    """连续中文串切成 bigram（单字串原样返回）。"""
    if len(chars) == 1:
        return chars[:]
    return [chars[i] + chars[i + 1] for i in range(len(chars) - 1)]


def _tokenize(text: str) -> list[str]:
    """中英混合分词，供 BM25Retriever 的 preprocess_func 使用。

    LangChain 的 BM25Retriever 默认 preprocess_func 是 ``text.split()``，中文没有
    空格会被当成单个 token，导致关键词检索失效。这里改为：
      - ASCII 单词/数字（OutOfMemoryError、8080、es_host、mysql）按整体保留；
      - 连续中文按字符 bigram 切分，无需额外分词依赖也能正常召回。
    如需更精准的中文分词，可替换成 ``preprocess_func=jieba.lcut``。
    """
    tokens: list[str] = [m.group(0).lower() for m in _ASCII_TOKEN.finditer(text)]

    cjk_run: list[str] = []
    for ch in text:
        if _CJK.match(ch):
            cjk_run.append(ch)
        else:
            tokens.extend(_bigrams(cjk_run))
            cjk_run = []
    tokens.extend(_bigrams(cjk_run))
    return tokens


class Retriever:
    """RAG 检索器：语义 + 关键词混合检索，RRF 融合。"""

    def __init__(
        self,
        loader: Any,
        splitter: Any,
        vector_store: Any,
    ) -> None:
        self.loader = loader
        self.splitter = splitter
        self.vector_store = vector_store
        self._chunks: list[Document] | None = None  # 全量片段缓存（无过滤时）
        self._bm25: BM25Retriever | None = None     # 全量 BM25 索引缓存
        self.reranker = SiliconFlowReranker()       # 重排序器（bge-reranker-v2-m3）

    @staticmethod
    def _ids_for_chunks(chunks: list[Document]) -> list[str]:
        """稳定 id：来源文件 + 片内序号，重复入库时按 id 覆盖而非追加。"""
        ids: list[str] = []
        seen: dict[str, int] = {}
        for chunk in chunks:
            source = str(chunk.metadata.get("source", "doc"))
            idx = seen.get(source, 0)
            seen[source] = idx + 1
            ids.append(f"{source}#{idx}")
        return ids

    def ingest(self) -> int:
        """全量加载 docs_dir -> 分块 -> 向量化 -> 入库（幂等，按 id 覆盖）。

        Returns:
            入库片段数量。
        """
        docs = self.loader.load()
        if not docs:
            return 0
        chunks = self.splitter.split_documents(docs)
        self.vector_store.add(chunks, ids=self._ids_for_chunks(chunks))
        self._chunks = chunks
        self._bm25 = None
        return len(chunks)

    def ingest_paths(self, paths: list) -> int:
        """只入库指定文件（增量：新文件或改动文件）。按稳定 id 覆盖旧片段。

        Args:
            paths: Path 列表。

        Returns:
            入库片段数量。
        """
        docs = [self.loader.load_path(p) for p in paths]
        docs = [d for d in docs if d is not None]
        if not docs:
            return 0
        chunks = self.splitter.split_documents(docs)
        self.vector_store.add(chunks, ids=self._ids_for_chunks(chunks))
        # 增量变更后让全量缓存失效，下次检索从 Chroma 重读最新语料
        self._chunks = None
        self._bm25 = None
        return len(chunks)

    def delete_source(self, source: str) -> int:
        """删除某个来源文件对应的全部片段，返回删除的片段数。"""
        data = self.vector_store.vector_store.get(where={"source": source})
        ids = list(data.get("ids") or [])
        if ids:
            self.vector_store.delete(ids)
        self._chunks = None
        self._bm25 = None
        return len(ids)

    def _get_chunks(self, filter: dict[str, Any] | None) -> list[Document]:
        """从向量库取片段；带 filter 时由 Chroma 原生 where 过滤（与稠密侧同一语义）。"""
        if filter is None and self._chunks is not None:
            return self._chunks

        data = self.vector_store.vector_store.get(
            where=filter,
            include=["documents", "metadatas"],
        )
        chunks = [
            Document(page_content=text, metadata=meta or {})
            for text, meta in zip(data.get("documents") or [], data.get("metadatas") or [])
        ]
        if filter is None:
            self._chunks = chunks
        return chunks

    def _build_bm25(self, chunks: list[Document]) -> BM25Retriever | None:
        """由片段建 BM25 索引；空片段返回 None。"""
        if not chunks:
            return None
        # k=len(chunks)：让 BM25 返回全部片段，最终交给 RRF 统一融合排序
        return BM25Retriever.from_documents(chunks, k=len(chunks), preprocess_func=_tokenize)

    def retrieve(
        self,
        query: str,
        top_k: int = 5,
        filter: dict[str, Any] | None = None,
        weights: list[float] | None = None,
        rerank: bool = True,
    ) -> list[Document]:
        """混合检索 + 重排序。

        流程：稠密向量（Chroma）+ 关键词（BM25）→ RRF 融合成候选池 → 重排序精排。

        Args:
            query: 查询文本。
            top_k: 最终返回片段数。
            filter: 可选，Chroma where 语法，同时作用于稠密与 BM25 两侧。
            weights: 可选，[bm25, dense] 的融合权重，默认 [0.5, 0.5]。
            rerank: 是否对融合结果重排序（默认开；失败时自动降级为未重排结果）。
        """
        # 稠密侧多召回一些候选，给 RRF 留出融合空间
        fetch_k = max(top_k * 4, 20)
        dense_kwargs: dict[str, Any] = {"k": fetch_k}
        if filter:
            dense_kwargs["filter"] = filter
        dense = self.vector_store.vector_store.as_retriever(
            search_type="similarity",
            search_kwargs=dense_kwargs,
        )

        if filter:
            bm25 = self._build_bm25(self._get_chunks(filter))
        else:
            if self._bm25 is None:
                self._bm25 = self._build_bm25(self._get_chunks(None))
            bm25 = self._bm25

        if bm25 is None:
            candidates = dense.invoke(query)
        else:
            ensemble = EnsembleRetriever(
                retrievers=[bm25, dense],
                weights=weights or [0.5, 0.5],
            )
            candidates = ensemble.invoke(query)

        # 截取候选池，只把排名靠前的候选送进重排序，控制请求大小
        candidates = candidates[:fetch_k]

        if rerank and len(candidates) > top_k:
            try:
                reranked = self.reranker.compress_documents(candidates, query, top_n=top_k)
                if reranked:
                    return reranked
            except Exception as exc:  # noqa: BLE001 —— 重排不可用时降级，不阻断检索
                logger.warning("重排序失败，降级为混合检索结果: %s", exc)

        return candidates[:top_k]
