"""基于 RAGAS 的评估器。

1. Faithfulness（幻觉检测）：把「agent 报告」当作 response、「真实工具返回（evidence）」
   当作 retrieved_contexts，让 RAGAS 把报告拆成原子断言、逐条对照证据，判断结论是
   引用真实日志/查询结果还是编的。这是诊断 agent 最致命的失败，所以单列一个评估器。
2. RAG 检索质量：直接调 retrieve_docs，用 ContextRecall / ContextPrecisionWithReference
   评估「检索到的片段能否支撑 golden 答案」。
3. 工具/路由正确性：用 ToolCallF1（规则型、非 LLM）对比「实际调用过的工具名」与
   「golden 期望的工具名」，判断该查日志时有没有误去查 MySQL。路由维度只看工具名，
   不看入参——入参对不对属于 correctness 的范畴。

RAGAS 0.4.x 用 instructor 做结构化输出，需要一个 OpenAI 兼容客户端。
项目里的 DeepSeek 不支持 response_format(json_object)，所以用 instructor.Mode.TOOLS
（function calling）—— 与 correctness 评估器里的 function_calling 路径一致。

关键实现点：用**同步** OpenAI 客户端。InstructorLLM.agenerate 检测到同步客户端时会走
``asyncio.to_thread`` 把同步 HTTP 调用丢进线程池，而不是绑定 event loop；这样 per-example
反复 ``asyncio.run(metric.score(...))`` 才不会踩「async client 绑定已关闭 loop」的坑。
"""
from __future__ import annotations

import json
from typing import Any

import instructor
from openai import OpenAI
from ragas.llms import llm_factory
from ragas.messages import AIMessage, HumanMessage, ToolCall
from ragas.metrics.collections import (
    ContextPrecisionWithReference,
    ContextRecall,
    Faithfulness,
    ToolCallF1,
)

from app.config import get_settings
from app.evaluate.evidence import evidence_to_contexts
from app.rag import retrieve_docs

_ragas_llm = None


def get_ragas_llm():
    """惰性构建 RAGAS 用的结构化输出 LLM（DeepSeek，走 function calling）。"""
    global _ragas_llm
    if _ragas_llm is None:
        settings = get_settings()
        client = OpenAI(
            api_key=settings.openai_api_key.get_secret_value() or None,
            base_url=settings.llm_base_url or None,
        )
        _ragas_llm = llm_factory(
            settings.llm_model,
            provider="openai",
            client=client,
            # DeepSeek 不支持 response_format(json_object)，用 tools 路径；
            # 若 DeepSeek 对 tools 结构化输出报错，退回 instructor.Mode.MD_JSON（对任意后端可用）。
            mode=instructor.Mode.TOOLS,
            # 关键：llm_factory 的默认 max_tokens 只有 1024，Faithfulness 拆断言 + NLI
            # 的结构化输出轻松超限，会触发 IncompleteOutputException。DeepSeek 上限 8192。
            max_tokens=8192,
        )
    return _ragas_llm


def _report_to_text(report: dict[str, Any]) -> str:
    """把结构化报告（cause/steps/solutions/next）拼成一段文本，作为 RAGAS 的 response。"""
    parts: list[str] = []
    cause = report.get("cause")
    if cause:
        parts.append(f"故障原因：{cause}")
    for key, label in (
        ("steps", "排查步骤"),
        ("solutions", "解决方案"),
        ("next", "下一步建议"),
    ):
        value = report.get(key)
        if value:
            text = "；".join(value) if isinstance(value, list) else str(value)
            parts.append(f"{label}：{text}")
    return "\n".join(parts)


def _facts_to_text(report: dict[str, Any]) -> str:
    """只把事实性字段（cause/steps）拼成文本，作为 Faithfulness 的 response。

    Faithfulness（幻觉检测）只应校验「事实断言」是否被 evidence 支撑；
    solutions（解决方案）/ next（下一步建议）是行动建议而非事实，天生不该有证据，
    混入会被 RAGAS 拆成断言后判为 unsupported，把分数压成假性低分，故只取 cause + steps。
    """
    parts: list[str] = []
    cause = report.get("cause")
    if cause:
        parts.append(f"故障原因：{cause}")
    steps = report.get("steps")
    if steps:
        text = "；".join(steps) if isinstance(steps, list) else str(steps)
        parts.append(f"排查步骤：{text}")
    return "\n".join(parts)


_faithfulness = None


def _get_faithfulness() -> Faithfulness:
    global _faithfulness
    if _faithfulness is None:
        _faithfulness = Faithfulness(llm=get_ragas_llm())
    return _faithfulness


def faithfulness_evaluator(
    inputs: dict[str, Any],
    outputs: dict[str, Any],
    reference_outputs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """LangSmith 兼容的幻觉评估器：报告 vs 真实证据的 Faithfulness（0~1）。

    返回 ``{"key", "score", "comment"}``，由 client.evaluate 收集。
    依赖 target() 输出里的 evidence 字段（见 app/evaluate/evidence.py）。
    """
    question = (inputs or {}).get("question", "")
    report_text = _facts_to_text(outputs or {})
    contexts = evidence_to_contexts((outputs or {}).get("evidence") or [])

    result = _get_faithfulness().score(
        user_input=question,
        response=report_text,
        retrieved_contexts=contexts,
    )
    comment = result.reason or f"报告结论在 {len(contexts)} 条真实工具证据上的支撑程度"
    return {
        "key": "faithfulness",
        "score": float(result.value),
        "comment": comment,
    }


def build_faithfulness_evaluator():
    """返回 LangSmith 评估器函数（与 openevals 评估器同形态，可直接放进 evaluators 列表）。"""
    return faithfulness_evaluator


def _evidence_tool_names(evidence: list[dict[str, Any]]) -> list[str]:
    """从证据里取实际调用过的工具名（去重、保序）。"""
    names: list[str] = []
    seen: set[str] = set()
    for e in evidence:
        name = e.get("tool")
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


# 路由评估只关心「派到了哪个能力 / 子 agent」：diagnosis / data_source / knowledge。
# 这三族与 build_agent 里的三个子 Agent 一一对应：
#   - diagnosis：日志 + 配置 + 依赖（search_logs/error_summary/read_compose/check_port/check_dependency_status）
#   - data_source：MySQL / Redis / ES 数据查询
#   - knowledge：知识库文档检索
# 记忆、上下文压缩（compact_conversation）等元工具不参与路由判定，未收录的工具名直接忽略，
# 否则会把这些元工具当成「一个错误的族」把 F1 分母撑大、分数拉到 0.1 级别。
ROUTING_FAMILY: dict[str, str] = {
    "search_logs": "diagnosis",
    "error_summary": "diagnosis",
    "read_compose": "diagnosis",
    "check_port": "diagnosis",
    "check_dependency_status": "diagnosis",
    "list_tables": "data_source",
    "describe_table": "data_source",
    "query_readonly": "data_source",
    "get_key": "data_source",
    "scan_keys": "data_source",
    "get_info": "data_source",
    "list_indices": "data_source",
    "get_mapping": "data_source",
    "search_docs": "data_source",
    "retrieve_docs": "knowledge",
}

_ROUTING_FAMILY_NAMES = {"diagnosis", "data_source", "knowledge"}


def _routing_families(names: list[str]) -> list[str]:
    """把工具名映射到路由族（去重、保序）。

    - 已知叶子工具 -> 对应族；
    - 已经是族名 -> 原样保留（兼容 reference 直接给族名的情况）；
    - 未收录的元工具（记忆 / 压缩等）-> 忽略，不参与路由判定。
    """
    families: list[str] = []
    seen: set[str] = set()
    for name in names:
        fam = ROUTING_FAMILY.get(name)
        if fam is None and name in _ROUTING_FAMILY_NAMES:
            fam = name
        if fam and fam not in seen:
            seen.add(fam)
            families.append(fam)
    return families


def tool_routing_evaluator(
    inputs: dict[str, Any],
    outputs: dict[str, Any],
    reference_outputs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """LangSmith 兼容的工具/路由正确性评估器（RAGAS ToolCallF1，规则型、非 LLM）。

    对比「实际调用过的工具名」与 golden 期望的工具名（reference_outputs.reference_tool_calls），
    判断该查日志时有没有误去查 MySQL。路由维度只看工具名、忽略入参。

    返回 ``{"key", "score", "comment"}``。
    """
    question = (inputs or {}).get("question", "")
    evidence = (outputs or {}).get("evidence") or []
    reference_names = list(
        (reference_outputs or {}).get("reference_tool_calls") or []
    )

    actual_names = _evidence_tool_names(evidence)

    if not reference_names:
        return {
            "key": "tool_routing",
            "score": 0.0,
            "comment": "缺少 reference_tool_calls 参考，跳过工具/路由评估",
        }

    # 归一到「能力族」再比对：search_logs / read_compose 都是 diagnosis 族，
    # 避免「同一能力下用了不同工具」被误判成错误路由；记忆/压缩等元工具被忽略。
    actual_families = _routing_families(actual_names)
    reference_families = _routing_families(reference_names)

    user_input = [
        HumanMessage(content=question),
        AIMessage(
            content="",
            tool_calls=[ToolCall(name=n, args={}) for n in actual_families],
        ),
    ]
    reference_calls = [ToolCall(name=n, args={}) for n in reference_families]

    result = ToolCallF1().score(
        user_input=user_input, reference_tool_calls=reference_calls
    )
    comment = (
        f"实际调用: {actual_names or '无'}（族 {actual_families or '无'}）；"
        f"期望: {reference_names}（族 {reference_families}）"
    )
    return {
        "key": "tool_routing",
        "score": float(result.value),
        "comment": comment,
    }


def build_tool_routing_evaluator():
    """返回 LangSmith 工具/路由评估器函数。"""
    return tool_routing_evaluator


def evaluate_rag(samples: list[dict[str, str]]) -> list[dict[str, Any]]:
    """评估 RAG 检索质量：直接调 retrieve_docs，看检索片段能否支撑 golden 答案。

    Args:
        samples: [{"question": str, "reference": str}, ...]

    Returns:
        每条一个 dict，含 context_recall / context_precision_with_reference 两个 0~1 分数。
    """
    recall = ContextRecall(llm=get_ragas_llm())
    precision = ContextPrecisionWithReference(llm=get_ragas_llm())

    results: list[dict[str, Any]] = []
    for s in samples:
        question = s["question"]
        reference = s["reference"]
        docs = retrieve_docs.invoke({"query": question, "top_k": 5}) or []
        contexts = [
            f"{d.get('source', '未知来源')}：{d.get('content', '')}" for d in docs
        ]
        r = recall.score(
            user_input=question, retrieved_contexts=contexts, reference=reference
        )
        p = precision.score(
            user_input=question, reference=reference, retrieved_contexts=contexts
        )
        results.append(
            {
                "question": question,
                "context_recall": float(r.value),
                "context_precision_with_reference": float(p.value),
                "n_contexts": len(contexts),
            }
        )
    return results


# 默认 RAG 评测样例（golden 答案来自 data/docs 的知识库文档）。
# 只覆盖知识库里有据可查的问题；日志/依赖诊断类问题请走上面的 Faithfulness 评估。
DEFAULT_RAG_SAMPLES: list[dict[str, str]] = [
    {
        "question": "如何配置 Elasticsearch 连接地址",
        "reference": "按部署配置文档设置 es_host 为正确的 ES 地址，并确认 es_user/es_password。",
    },
    {
        "question": "内存溢出 OutOfMemoryError 怎么处理",
        "reference": "增大堆内存（-Xmx），排查内存泄漏，检查大结果集查询。",
    },
    {
        "question": "端口未监听 connection refused 怎么排查",
        "reference": "启动服务，确认监听 0.0.0.0 而非仅 127.0.0.1。",
    },
    {
        "question": "API 超时怎么排查",
        "reference": "检查端口监听、依赖可用性，按 timeout/refused 关键字过滤日志。",
    },
]


def main() -> None:
    """独立跑 RAG 检索质量评估。"""
    results = evaluate_rag(DEFAULT_RAG_SAMPLES)
    for r in results:
        print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()
