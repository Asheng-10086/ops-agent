"""文档加载。

支持 Markdown / PDF / Word，从 data/docs 读取并解析为统一文本结构。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from docx import Document as DocxDocument
from pypdf import PdfReader
from langchain_core.documents import Document

from app.args import DOCS_DIR

# 支持入库的文档类型（上传接口与增量扫描共用这套白名单）。
SUPPORTED_SUFFIXES = {".md", ".pdf", ".docx"}





class DocumentLoader:
    """从目录加载并解析各类文档。"""

    def __init__(self, docs_dir: str = DOCS_DIR) -> None:
        self.docs_dir = Path(docs_dir)

    def load(self) -> list[Document]:
        """遍历目录，按扩展名分发给对应解析器；跳过不支持的文件（如 .txt/.DS_Store）。

        Returns:
            Document 列表。
        """
        documents: list[Document] = []

        for path in self.docs_dir.glob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            documents.append(self.load_path(path))

        return documents

    def load_path(self, path: Path) -> Document:
        """按扩展名解析单个文件为 Document；不支持的类型抛 ValueError。"""
        suffix = path.suffix.lower()
        if suffix == ".md":
            return self._load_markdown(path)
        if suffix == ".pdf":
            return self._load_pdf(path)
        if suffix == ".docx":
            return self._load_docx(path)
        raise ValueError(f"不支持的文件类型: {path}")

    def _load_markdown(self, path: Path) -> Document:
        """读取 Markdown 文件为纯文本。"""
        content = path.read_text(encoding="utf-8")
        metadata = {"source": str(path), "title": path.stem}
        return Document(page_content=content, metadata=metadata)

    def _load_pdf(self, path: Path) -> Document:
        """用 pypdf 逐页抽取 PDF 文本。"""
        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
        content = "\n".join(pages)
        metadata = {"source": str(path), "title": path.stem}
        return Document(page_content=content, metadata=metadata)

    def _load_docx(self, path: Path) -> Document:
        """用 python-docx 抽取 Word 段落文本。"""
        doc = DocxDocument(str(path))
        content = "\n".join(paragraph.text for paragraph in doc.paragraphs)
        metadata = {"source": str(path), "title": path.stem}
        return Document(page_content=content, metadata=metadata)
