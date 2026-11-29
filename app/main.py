"""应用入口。

用 create_deep_agent 装配编排好的 DeepAgent，并提供 CLI 交互入口。
"""
from __future__ import annotations

import time
import json
import logging
import os
import sqlite3
import sys
from dataclasses import dataclass, field
from typing import Any

from dotenv import load_dotenv

from app.callbacks import LoggingCallbackHandler
from app.metrics import save_metrics

# 关键：把 .env 里的 LANGSMITH_* 注入 os.environ。
# langsmith SDK 只读 os.environ，而 pydantic-settings 读 .env 不会回写 os.environ，
# 缺这一步 tracing 会静默关闭。
load_dotenv()

from deepagents import create_deep_agent
from langchain_core.messages import HumanMessage

from app.agent.report import ReportOutput
from app.llm import get_llm

from app.prompts.data_source import DATA_SOURCE_SYSTEM
from app.prompts.diagnosis import DIAGNOSIS_SYSTEM
from app.prompts.orchestrator import MAIN_AGENT_SYSTEM
from app.prompts.rag import RAG_SYSTEM
from app.rag import retrieve_docs
from app.rag.vector_store import embeddings as _embeddings
from app.tools import data_source_tools, diagnosis_tools
from langgraph.checkpoint.memory import InMemorySaver
from deepagents.backends import FilesystemBackend
from deepagents.middleware.summarization import (
    SummarizationMiddleware,
    create_summarization_tool_middleware,
)
from app.args import BACKEND_ROOT_DIR
from langgraph.store.memory import InMemoryStore
from app.agent.memory import MEMORY_TOOLS
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.sqlite import SqliteStore
from langgraph.store.base import TTLConfig
from app.lifecycle import register, touch
from app.logging_config import setup_logging

logger = logging.getLogger(__name__)

@dataclass
class RuntimeContext:
    """运行期上下文：跨一次 invoke 不变的静态配置，通过 context_schema 注入。

    Tools / middleware 里用 ToolRuntime.context 读取；区别于 config（图执行参数）
    和 store（长期记忆），这一层放 user_id、权限、环境等运行时依赖。
    """
    user_id: str = "default"
    permissions: list[str] = field(default_factory=list)


def _embed_texts(texts: list[str]) -> list[list[float]]:
    """langgraph store index 需要的 embed 签名：list[str] -> list[list[float]]。

    复用 RAG 的 bge-m3 embedder，让记忆召回与文档检索处在同一向量空间。
    """
    return _embeddings.embed_documents(texts)


def build_agent(
    checkpoint_path: str = "data/checkpoints.sqlite",
    store_path: str = "data/store.sqlite",
    backend_root_dir: str = BACKEND_ROOT_DIR,
):
    """装配并返回编排好的 DeepAgent（create_deep_agent 编译后的图）。

    checkpoint/store 路径与后端根目录可注入，便于评测时按 case 隔离状态。
    """
    llm = get_llm()
    # 主 Agent 只保留记忆工具；diagnosis/data_source 的叶子工具已配在对应子 Agent 上，
    # 主 Agent 通过 task 路由派活，不再直接持有叶子工具，避免工具上下文冗余稀释注意力。
    tool_list = list(MEMORY_TOOLS)

    for path in (checkpoint_path, store_path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    check_pointer = SqliteSaver(
        sqlite3.connect(checkpoint_path, check_same_thread=False, isolation_level=None)
    )
    store = SqliteStore(
        sqlite3.connect(store_path, check_same_thread=False, isolation_level=None),
        index={"dims": 1024, "embed": _embed_texts, "fields": ["content"]},  # bge-m3 1024 维语义索引
        ttl=TTLConfig(
            default_ttl=60 * 24 * 30,    # 默认 30 天过期（分钟）
            refresh_on_read=True,        # 被召回时续期
            omit_expired=True,           # 过期项不出现在 search/get 结果
            sweep_interval_minutes=60,   # 每小时物理清扫
        ),
    )
        
    backend = FilesystemBackend(root_dir=backend_root_dir)
    register(check_pointer,os.path.join(backend_root_dir, "conversation_history"))

    subagents = [
        {
            "name": "knowledge",
            "description": "企业知识库/文档检索。当问题需要查文档、找配置说明、问「怎么/是什么/如何」时使用。",
            "system_prompt": RAG_SYSTEM,
            "tools": [retrieve_docs],
            "middleware": [SummarizationMiddleware(model=llm, backend=backend, trigger=("tokens", 48_000))]
        },
        {
            "name": "diagnosis",
            "description": "日志/配置/依赖故障诊断。当问题涉及报错、超时、端口、依赖、启动失败时使用。",
            "system_prompt": DIAGNOSIS_SYSTEM,
            "tools": diagnosis_tools,
            "middleware": [SummarizationMiddleware(model=llm, backend=backend, trigger=("tokens", 48_000))]
        },
        {
            "name": "data_source",
            "description": "MySQL/Redis/Elasticsearch 数据查询。当问题需要查表、查键、查索引时使用。",
            "system_prompt": DATA_SOURCE_SYSTEM,
            "tools": data_source_tools,
            "middleware": [SummarizationMiddleware(model=llm, backend=backend, trigger=("tokens", 48_000))]
        },
    ]

    

    # 上下文压缩：覆盖 deepagents 自动挂载的默认 SummarizationMiddleware。
    # 默认 trigger=("tokens", 170000) 对 DeepSeek（64K/128K）形同虚设——
    # 摘要还没触发上下文就先溢出了。这里按真实窗口约 75% 提前触发。
    summarization = SummarizationMiddleware(
        model=llm,
        backend=backend,
        trigger=("tokens", 48_000),   # 按你的 DeepSeek 实际上下文窗口调整
        keep=("messages", 10),         # 摘要后保留最近 10 条消息不被压缩
    )
    # 可选：给 agent 一个 compact_conversation 工具，对话变长时可主动压缩
    compact = create_summarization_tool_middleware(llm, backend)

    return create_deep_agent(
        model=llm,
        system_prompt=MAIN_AGENT_SYSTEM,
        subagents=subagents,
        response_format=ReportOutput,
        tools=tool_list,
        checkpointer=check_pointer,
        middleware=[summarization, compact],
        skills=["/skills/"],
        backend=backend,
        store=store,
        context_schema=RuntimeContext,
    )


def _to_report(result: dict[str, Any]) -> dict[str, Any]:
    """从图执行结果里取出结构化报告（缺省时回退到最后一条消息）。"""
    structured = result.get("structured_response")
    if structured is not None:
        if hasattr(structured, "model_dump"):
            return structured.model_dump()
        if isinstance(structured, dict):
            return structured

    messages = result.get("messages") or []
    for msg in reversed(messages):
        content = getattr(msg, "content", None)
        if content:
            return {"cause": str(content), "steps": [], "solutions": [], "next": []}
    return {"cause": "未生成报告", "steps": [], "solutions": [], "next": []}


def invoke_agent(
    thread_id: str,
    agent,
    question: str,
    case_id: str | None = None,
    callbacks: list | None = None,
    user_id: str = "default",
):
    """执行一次问答，返回图执行结果。

    链路追踪：LangSmith 由环境变量自动开启（LANGSMITH_TRACING=true），
    这里只把业务上下文塞进 config 的 metadata/tags，让 trace 可检索、可按 tag 过滤。

    callbacks：可选的回调处理器列表（如评估时的 EvidenceCollector），
    会随 config 传播到子 Agent，从而采集到子 Agent 内部真实调用过的工具及其返回。
    """
    touch(thread_id=thread_id)#记录最后活跃的时间戳
    config = {
        "configurable": {"thread_id": thread_id},
        # LangSmith 可检索的元数据（等价于 @traceable 的 metadata 参数）
        "metadata": {
            "case_id": case_id,
            "thread_id": thread_id,
            "question": question[:200],
        },
        # 用 tag 区分评测跑 vs 线上跑，LangSmith 里可一键过滤
        "tags": ["eval"] if case_id else ["prod"],
    }

    handler = LoggingCallbackHandler()
    config["callbacks"] = [handler]

    if callbacks:
        config["callbacks"].extend(callbacks)

    start = time.time()
    logger.info("调用agent开始；线程id = %s 用户文本：%s",thread_id,question)

    try:
        return agent.invoke(
            {"messages": [HumanMessage(content=question)]},
            config=config,
            context=RuntimeContext(user_id=user_id),
        )
    except Exception:
        logger.exception("调用智能体异常；线程id = %s 用户文本：%s",thread_id,question)
        raise
    finally:
        logger.info("调用智能体结束：线程id：%s 用时：%.2f s",thread_id,time.time() - start)
        save_metrics(handler.metrics, thread_id=thread_id, user_id=user_id)   # 放在 finally，成败都落


def main() -> None:
    """CLI 入口：交互式问答循环。"""
    setup_logging()
    agent = build_agent()
    llm = get_llm()
    
    # 隔离的关键：user_id 从外部传入，不同人/不同用途用不同 id 就天然隔离
    user_id = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("OPS_USER_ID", "default")
    thread_id = f"cli-{user_id}"  # 每个用户一个对话线程，避免串台
    logger.info("ops-agent 已启动 user=%s（输入 exit / quit 退出）", user_id)
    while True:
        try:
            question = input(">> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not question:
            continue
        if question.lower() in {"exit", "quit", "q"}:
            break

        try:
            result = invoke_agent(thread_id, agent=agent, question=question, user_id=user_id)
        except Exception as exc:
            logger.exception("invoke 失败 user=%s question=%.200s", user_id, question)
            print(f"执行失败：{exc}")
            continue

        report = _to_report(result)
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
