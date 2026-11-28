"""向量数据库封装。

默认 Chroma，支持替换为 FAISS / Weaviate / Qdrant。
负责入库与相似度检索。
"""
from __future__ import annotations

from typing import Any
from langchain_core.documents import Document

from langchain_chroma import Chroma
from langchain_openai import OpenAIEmbeddings

from app.args import EMBEDDINGS_BASE_URL, EMBEDDINGS_MODEL_NAME, PERSIST_DIR
from app.config import get_settings

embeddings = OpenAIEmbeddings(
            model=EMBEDDINGS_MODEL_NAME,
            base_url=EMBEDDINGS_BASE_URL,
            api_key=get_settings().embeddings_api_key.get_secret_value() or None,
            timeout=5,
            max_retries=0,
        )



class VectorStore:
    """向量库统一接口。"""

    def __init__(self, backend: str = "chroma", persist_dir: str = PERSIST_DIR) -> None:
        self.backend = backend
        self.persist_dir = persist_dir
        self.vector_store = Chroma(
            persist_directory=self.persist_dir,
            embedding_function=embeddings,
        )


    def add(self, documents: list[Any],ids = None) -> None:
        """写入文档与对应向量。"""

        self.vector_store.add_documents(documents=documents,ids = ids)

    def search(
        self,
        query: str,
        k: int = 5,
        filter: dict[str, Any] | None = None,
    ) -> list[Document]:
        """相似度检索，可选按 metadata 过滤（Chroma where 语法，映射到 filter 参数）。

        Returns:
            形如 [{"content": ..., "metadata": ..., "score": ...}, ...]
        """

        return self.vector_store.similarity_search(query=query, k=k, filter=filter)
        
    
    def delete(self,ids: list[str]|None = None) -> None:
        if ids:
            self.vector_store.delete(ids)

