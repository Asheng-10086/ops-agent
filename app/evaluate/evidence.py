"""证据采集：抓取 agent 运行过程中真实调用过的工具及其返回结果。

这是幻觉检测的地基。评判模型要判断报告里的结论是「有据可依」还是「编造的」，
就必须先拿到 ground truth——agent 到底查到了什么（日志 / MySQL / Redis / ES /
配置 / 文档的真实返回），而不是子 Agent 回来后的二手总结。

关键实现点：
    deepagents 的子 Agent 通过 task 工具运行，父 config 里的 callbacks 会自动
    传播到子 Agent，所以把 EvidenceCollector 挂到顶层 invoke 的 config 上，
    就能抓到子 Agent 内部对 search_logs / query_readonly 等工具的真实调用。
"""
from __future__ import annotations

import json
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import ToolMessage

# 这些工具是编排 / 记忆 / 上下文压缩用的元工具，返回值不是「数据证据」，不能拿来证明结论真伪。
# task 的返回值是子 Agent 的最终总结（本身可能已被子 Agent 篡改/编造），尤其要排除。
NON_EVIDENCE_TOOLS = {
    "task",                  # 子 Agent 调度元工具，返回值是二手总结
    "compact_conversation",  # 上下文压缩中间件挂的元工具
    "recall_memory",
    "save_memory",
    "extract_memories",
    "update_memory",
    "delete_memory",
}

# 单条工具结果进入评判 prompt 前的字符上限，防止证据过长撑爆上下文。
_MAX_RESULT_CHARS = 4500
# 工具入参若是字符串形式（而非解析后的 dict），截断到该长度。
_MAX_ARGS_CHARS = 500
# 最多保留的证据条数，进一步兜底上下文长度。
_MAX_EVENTS = 100


def _safe_json(value: Any) -> str:
    """把任意工具返回值序列化成字符串（失败时退化为 str）。"""
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001 —— 序列化兜底，绝不因证据不可序列化而中断评估
        return str(value)


def _truncate(value: Any, limit: int = _MAX_RESULT_CHARS) -> str:
    text = _safe_json(value)
    if len(text) > limit:
        return text[:limit] + "…(截断)"
    return text


def _parse_input_str(input_str: str | None) -> Any:
    """把 on_tool_start 的 input_str（JSON 字符串）解析成 dict，失败则原样返回。"""
    if input_str is None:
        return None
    if isinstance(input_str, dict):
        return input_str
    try:
        return json.loads(input_str)
    except (TypeError, ValueError):
        return input_str


class EvidenceCollector(BaseCallbackHandler):
    """记录每个工具调用（名称 + 入参）与返回结果（证据）。

    用 run_id 把 on_tool_start / on_tool_end 配对，最后 evidence() 输出
    ``[{tool, args, result}, ...]``，排除 task / 记忆等非数据证据工具。
    """

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self._in_flight: dict[str, dict[str, Any]] = {}  # run_id -> 进行中的调用

    def on_tool_start(
        self,
        serialized: dict[str, Any],
        input_str: str,
        *args: Any,
        run_id: str | None = None,
        parent_run_id: str | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        # @tool 装饰的工具 serialized 里带 name；StructuredTool 也带。取不到就用 inputs 兜底。
        name = (serialized or {}).get("name") or "?"
        if run_id is not None:
            self._in_flight[run_id] = {
                "tool": name,
                "args": inputs if inputs is not None else _parse_input_str(input_str),
            }

    def on_tool_end(
        self,
        output: Any,
        *args: Any,
        run_id: str | None = None,
        parent_run_id: str | None = None,
        tags: list[str] | None = None,
        **kwargs: Any,
    ) -> None:
        if run_id is None:
            return
        call = self._in_flight.pop(run_id, None)
        if call is None:
            return
        self.events.append({**call, "result": output})

    def evidence(self) -> list[dict[str, Any]]:
        """返回「数据证据」列表（排除 task / 记忆等元工具），供幻觉评判使用。

        args 保留解析后的 dict（工具入参通常很小，结构化后让评判模型读得更清楚）；
        result 截断成字符串（这是证据主体，日志/查询结果可能很长，必须限长）。
        """
        evidence: list[dict[str, Any]] = []
        for e in self.events:
            if e["tool"] in NON_EVIDENCE_TOOLS:
                continue
            args = e.get("args")
            if isinstance(args, str) and len(args) > _MAX_ARGS_CHARS:
                args = args[:_MAX_ARGS_CHARS] + "…(截断)"
            evidence.append(
                {
                    "tool": e["tool"],
                    "args": args,
                    "result": _truncate(e.get("result")),
                }
            )
            if len(evidence) >= _MAX_EVENTS:
                break
        return evidence


def render_evidence(evidence: list[dict[str, Any]]) -> str:
    """把证据渲染成人类可读文本（调试 / 日志用；评判走结构化 JSON）。"""
    if not evidence:
        return "（没有任何工具调用记录）"
    lines: list[str] = []
    for i, e in enumerate(evidence, 1):
        lines.append(
            f"[{i}] 工具={e['tool']} 入参={e.get('args')} 返回={e.get('result')}"
        )
    return "\n".join(lines)


def evidence_to_contexts(evidence: list[dict[str, Any]]) -> list[str]:
    """把证据转成 RAGAS 的 retrieved_contexts（一证据一条字符串）。

    RAGAS 的 Faithfulness / ContextRecall 等指标需要 ``retrieved_contexts: list[str]``，
    这里把每条证据（工具名 + 入参 + 返回）拼成一条自包含文本。
    """
    contexts: list[str] = []
    for e in evidence:
        args = e.get("args")
        args_text = _safe_json(args) if isinstance(args, (dict, list)) else str(args)
        contexts.append(
            f"工具 {e['tool']} 调用入参: {args_text}\n返回结果: {e.get('result')}"
        )
    return contexts


def extract_evidence_from_messages(messages: list[Any]) -> list[dict[str, Any]]:
    """从消息列表里兜底提取证据（主编排器直接调用工具的场景）。

    deepagents 的子 Agent 工具调用不在主 messages 里（要靠 EvidenceCollector 抓），
    但主编排器本身也挂了 diagnosis / data_source 工具，它直接调用时会在 messages 里
    留下 AIMessage.tool_calls + ToolMessage。此函数作为 callback 的兜底，防止
    callback 因传播问题没抓到、导致 evidence 为空。
    """
    if not messages:
        return []

    # 先用 AIMessage.tool_calls 建 tool_call_id -> (tool, args) 映射
    call_args: dict[str, tuple[str, Any]] = {}
    for msg in messages:
        for tc in getattr(msg, "tool_calls", None) or []:
            call_args[tc.get("id")] = (tc.get("name"), tc.get("args"))

    evidence: list[dict[str, Any]] = []
    for msg in messages:
        if not isinstance(msg, ToolMessage):
            continue
        name = msg.name
        if name in NON_EVIDENCE_TOOLS:
            continue
        tool, args = call_args.get(msg.tool_call_id, (name, None))
        evidence.append({"tool": tool, "args": args, "result": msg.content})
        if len(evidence) >= _MAX_EVENTS:
            break
    return evidence
