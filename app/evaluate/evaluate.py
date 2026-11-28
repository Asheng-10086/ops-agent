"""用 LangSmith + LLM-as-judge + RAGAS 评估整个多智能体诊断系统。

流程：
    1. target() 接收数据集里的问题，调用整个 ops-agent（主编排器 + 子 agent + 工具），
       返回结构化诊断报告 + evidence（本次真实调用工具得到的日志/查询/配置/文档返回）；
    2. correctness_evaluator 用 LLM-as-judge 对比「agent 报告」与「golden 参考报告」，
       给 correctness 打分；
    3. hallucination_evaluator 用 RAGAS Faithfulness 把报告拆成原子断言，逐条对照
       「evidence」，判断结论是引用真实日志/查询结果，还是编的（幻觉）；
    4. RAG 检索质量单独用 python -m app.evaluate.ragas_eval 评估（ContextRecall 等）；
    5. client.evaluate 跑完整个数据集，结果可在 LangSmith 网页查看。

用法（先确保数据集已创建）：
    python -m app.evaluate.dataset   # 首次：建数据集 + 样例
    python -m app.evaluate.evaluate  # 跑评估
"""
from __future__ import annotations

import os
import shutil
import tempfile
from uuid import uuid4

from dotenv import load_dotenv

load_dotenv()

from langsmith import Client
from openevals.llm import create_llm_as_judge
from openevals.prompts import CORRECTNESS_PROMPT

from app.llm import get_llm
from app.main import _to_report, build_agent, invoke_agent

from app.evaluate.evidence import EvidenceCollector, extract_evidence_from_messages
from app.evaluate.ragas_eval import build_faithfulness_evaluator, build_tool_routing_evaluator



DATASET_NAME = "企业多智能体诊断助手数据集"


def target(inputs: dict) -> dict:
    """被评估对象：整个多智能体诊断系统。

    输入是数据集里的 inputs（{"question": "..."}），输出是结构化诊断报告
    （cause/steps/solutions/next，与 reference_outputs 对齐），外加一个
    ``evidence`` 字段——本次运行真实调用工具得到的日志/查询/配置/文档返回，
    供幻觉检测评估器判断结论是否有据可依（而非编造）。

    每个样例用独立的临时 checkpoint/store，避免长期记忆/会话状态跨样例泄漏。
    """
    question = inputs["question"]
    tmp = tempfile.mkdtemp(prefix="ops-eval-")
    collector = EvidenceCollector()
    try:
        agent = build_agent(
            checkpoint_path=os.path.join(tmp, "checkpoints.sqlite"),
            store_path=os.path.join(tmp, "store.sqlite"),
        )
        result = invoke_agent(
            f"eval-{uuid4().hex}", agent, question, callbacks=[collector]
        )
        report = _to_report(result)
        # callback 抓不到时（传播失败），兜底从主 messages 里提取工具调用
        evidence = collector.evidence() or extract_evidence_from_messages(
            result.get("messages") or []
        )
        return {**report, "evidence": evidence}
    except Exception as exc:  # noqa: BLE001 —— 评估里报错也算一个可打分的输出
        return {
            "cause": f"执行失败: {exc}",
            "steps": [],
            "solutions": [],
            "next": [],
            "evidence": collector.evidence(),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# 评估器：LLM-as-judge。用项目自己的 DeepSeek（get_llm）当评判模型，
# 对比 agent 输出与 golden 参考，返回 correctness 分数（0~1）。
correctness_evaluator = create_llm_as_judge(
    prompt=CORRECTNESS_PROMPT,
    feedback_key="correctness",
    judge=get_llm(),
    # DeepSeek 不支持 response_format（json_schema/json_object），
    # 强制走 function_calling（tools），这是 DeepSeek 支持的路径
    structured_output_kwargs={"method": "function_calling"},
)

# 幻觉检测评估器（RAGAS Faithfulness）：把报告拆成原子断言，逐条对照真实日志/查询
# 结果（evidence），判断结论是引用还是编的。依赖 target() 输出里的 evidence 字段。
hallucination_evaluator = build_faithfulness_evaluator()

# 工具/路由正确性（RAGAS ToolCallF1）：对比实际调用的工具名与 golden 期望工具名，
# 判断该查日志时有没有误去查 MySQL。依赖 reference_outputs.reference_tool_calls。
tool_routing_evaluator = build_tool_routing_evaluator()


def main():
    client = Client()
    results = client.evaluate(
        target,
        data=DATASET_NAME,
        evaluators=[
            correctness_evaluator,
            hallucination_evaluator,
            tool_routing_evaluator,
            # 可以继续加评估器，例如「步骤可执行性 / 事实 vs 推测」等
        ],
        experiment_prefix="ops-agent-eval",
        max_concurrency=1,  # SQLite checkpointer/store 不适合并发写，串行最稳
    )
    print(results)


if __name__ == "__main__":
    main()
