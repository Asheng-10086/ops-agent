"""文本分块。

将长文档切分为适合向量化与检索的片段，保持语义完整性与上下文重叠。
"""
from __future__ import annotations

from typing import Any

from langchain_text_splitters import RecursiveCharacterTextSplitter


class TextSplitter:
    """分块器。"""

    def __init__(self, chunk_size: int = 500, chunk_overlap: int = 50) -> None:
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    def split_documents(self, documents: list[Any]) -> list[Any]:
        """把文档切成带元信息的片段。

        Returns:
            分块后的 langchain Document 列表（保留原元信息）。
        """
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
        )
        return splitter.split_documents(documents)
