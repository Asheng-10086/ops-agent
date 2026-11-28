"""离线检索基准：对比 稠密 / BM25(默认分词) / BM25(bigram分词) / 混合RRF / 混合+重排序。

用 3 篇知识库文档 + 9 条带标注(问题 -> 正确答案所在文档)的查询，
计算 hit@1 / hit@3 / MRR。输出 markdown 表格。
"""
import sys, traceback
from app.rag.loader import DocumentLoader
from app.rag.splitter import TextSplitter
from app.rag.retriever import _tokenize, Retriever
from app.rag.vector_store import VectorStore
from app.rag.reranker import SiliconFlowReranker
from langchain_community.retrievers import BM25Retriever
from langchain_classic.retrievers.ensemble import EnsembleRetriever

# 标注集：问题 -> 正确答案所在文档（title，即文件名 stem）
LABELED = [
    ("web 服务依赖哪些组件？", "01-service-topology"),
    ("order-service 依赖 mysql 还是 elasticsearch？", "01-service-topology"),
    ("各服务的端口分别是什么？", "01-service-topology"),
    ("内存溢出 OutOfMemoryError 怎么处理？", "02-troubleshooting-guide"),
    ("端口未监听 connection refused 怎么排查？", "02-troubleshooting-guide"),
    ("数据库访问被拒绝 Access denied 怎么办？", "02-troubleshooting-guide"),
    ("如何配置 Elasticsearch 连接地址？", "03-deployment-config"),
    ("日志格式约定是什么？", "03-deployment-config"),
    ("数据源连接信息在哪里？", "03-deployment-config"),
]

def title_of(doc):
    if isinstance(doc, dict):
        meta = doc.get("metadata") or {}
    else:
        meta = getattr(doc, "metadata", None) or {}
    t = meta.get("title")
    if t:
        return t
    src = meta.get("source") or ""
    return src.split("/")[-1].rsplit(".", 1)[0]

def metrics(results_per_q):
    """results_per_q: list[list[title]]，每元素是该问题返回的 top-k 标题列表。"""
    hit1 = hit3 = 0
    rr_sum = 0.0
    for (_, gold), titles in zip(LABELED, results_per_q):
        if gold in titles[:1]:
            hit1 += 1
        if gold in titles[:3]:
            hit3 += 1
        for i, t in enumerate(titles, 1):
            if t == gold:
                rr_sum += 1.0 / i
                break
    n = len(LABELED)
    return hit1 / n, hit3 / n, rr_sum / n

def run_variant(name, fetch_fn, top_k=5):
    res = []
    for q, gold in LABELED:
        try:
            docs = fetch_fn(q)
            res.append([title_of(d) for d in docs[:top_k]])
        except Exception as e:
            print(f"  [warn] {name} 在问题「{q}」失败: {e}", file=sys.stderr)
            res.append([])
    h1, h3, mrr = metrics(res)
    return name, h1, h3, mrr

def main():
    loader = DocumentLoader()
    splitter = TextSplitter()
    vs = VectorStore()
    retriever = Retriever(loader=loader, splitter=splitter, vector_store=vs)

    print("=== 入库 ===")
    n = retriever.ingest()
    print(f"入库片段数: {n}")

    chunks = retriever._get_chunks(None)
    print(f"全量片段数: {len(chunks)}")

    rows = []

    # 1) 稠密（语义）
    def dense(q):
        return vs.vector_store.similarity_search(q, k=5)
    rows.append(run_variant("稠密向量 dense", dense))

    # 2) BM25 默认分词（英文按空格，中文整段一个 token）
    def bm25_default(q):
        b = BM25Retriever.from_documents(chunks, k=5, preprocess_func=lambda t: t.split())
        return b.invoke(q)
    rows.append(run_variant("BM25 默认分词(空格)", bm25_default))

    # 3) BM25 中文 bigram 分词
    def bm25_bigram(q):
        b = BM25Retriever.from_documents(chunks, k=5, preprocess_func=_tokenize)
        return b.invoke(q)
    rows.append(run_variant("BM25 中文bigram分词", bm25_bigram))

    # 4) 混合 RRF（无重排序）
    def hybrid(q):
        b = BM25Retriever.from_documents(chunks, k=len(chunks), preprocess_func=_tokenize)
        d = vs.vector_store.as_retriever(search_type="similarity", search_kwargs={"k": 20})
        e = EnsembleRetriever(retrievers=[b, d], weights=[0.5, 0.5])
        return e.invoke(q)
    rows.append(run_variant("混合检索 RRF(无重排)", hybrid))

    # 5) 混合 + 重排序
    reranker = SiliconFlowReranker()
    def hybrid_rerank(q):
        b = BM25Retriever.from_documents(chunks, k=len(chunks), preprocess_func=_tokenize)
        d = vs.vector_store.as_retriever(search_type="similarity", search_kwargs={"k": 20})
        e = EnsembleRetriever(retrievers=[b, d], weights=[0.5, 0.5])
        cands = e.invoke(q)[:20]
        return reranker.compress_documents(cands, q, top_n=5)
    rows.append(run_variant("混合检索+重排序", hybrid_rerank))

    print("\n=== 结果 ===")
    print("| 方案 | hit@1 | hit@3 | MRR |")
    print("| --- | --- | --- | --- |")
    for name, h1, h3, mrr in rows:
        print(f"| {name} | {h1:.2%} | {h3:.2%} | {mrr:.3f} |")

if __name__ == "__main__":
    main()
