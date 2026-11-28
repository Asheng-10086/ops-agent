"""LLM-as-judge 评估器集合（openevals 那一套自定义 rubric）。

注意：幻觉检测、工具/路由正确性都已改用 RAGAS（见 app/evaluate/ragas_eval.py），
这里不再重复实现。

后续要新增的评估维度统一加在这里，用 create_llm_as_judge 封装——
   1. 步骤可执行性：solutions 是真实命令，还是「优化一下配置」这类空话；
   2. 事实 vs 推测区分：编排器 prompt 明确要求区分，但 report 输出没有该字段，需要先改 ReportOutput。
"""
from __future__ import annotations

# 占位：未来评估器从 app.llm import get_llm、from openevals.llm import create_llm_as_judge
# 在此定义 build_xxx_evaluator() 并到 app/evaluate/evaluate.py 的 evaluators 列表里注册。
