"""RAG 分块器单测。"""
from langchain_core.documents import Document

from app.rag.splitter import TextSplitter


def test_split_preserves_metadata_and_splits():
    splitter = TextSplitter(chunk_size=100, chunk_overlap=10)
    doc = Document(page_content="word " * 500, metadata={"source": "a.md", "title": "A"})
    chunks = splitter.split_documents([doc])
    assert len(chunks) > 1
    for c in chunks:
        assert c.metadata["source"] == "a.md"
        assert c.metadata["title"] == "A"


def test_split_short_doc_single_chunk():
    splitter = TextSplitter(chunk_size=1000, chunk_overlap=50)
    doc = Document(page_content="hello world", metadata={"source": "b.md"})
    chunks = splitter.split_documents([doc])
    assert len(chunks) == 1
    assert chunks[0].page_content == "hello world"
