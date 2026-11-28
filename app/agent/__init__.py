"""多智能体编排层（基于 create_deep_agent）。

- report.py  最终报告的结构化输出模型
- memory.py  从报告抽取长期记忆的辅助逻辑

编排逻辑已迁移到 app/main.py 的 build_agent()（create_deep_agent）。
"""
from app.agent.report import ReportOutput

__all__ = [
    "ReportOutput",
]
