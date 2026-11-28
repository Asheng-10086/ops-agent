"""RAG 检索器入库稳定 id 逻辑单测。"""
from langchain_core.documents import Document

from app.rag.retriever import Retriever


class FakeLoader:
    def load(self):
        return [
            Document(page_content="a1", metadata={"source": "a.md"}),
            Document(page_content="a2", metadata={"source": "a.md"}),
            Document(page_content="b1", metadata={"source": "b.md"}),
        ]


class FakeSplitter:
    def split_documents(self, docs):
        # 每个 doc 拆两片，模拟分块
        chunks = []
        for d in docs:
            chunks.append(Document(page_content=d.page_content + "-0", metadata=d.metadata))
            chunks.append(Document(page_content=d.page_content + "-1", metadata=d.metadata))
        return chunks


class FakeVectorStore:
    def __init__(self):
        self.ids = []
        self.chunks = []

    def add(self, chunks, ids=None):
        self.chunks.extend(chunks)
        self.ids.extend(ids or [])


def test_ingest_stable_ids_dedup_per_source():
    vs = FakeVectorStore()
    retriever = Retriever(loader=FakeLoader(), splitter=FakeSplitter(), vector_store=vs)
    n = retriever.ingest()
    assert n == 6
    assert vs.ids == ["a.md#0", "a.md#1", "a.md#2", "a.md#3", "b.md#0", "b.md#1"]
