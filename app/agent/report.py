"""报告输出模型。"""
from __future__ import annotations

from pydantic import BaseModel, Field


class ReportOutput(BaseModel):
    """最终诊断报告的结构化输出。

    Attributes:
        cause: 故障原因。
        steps: 排查步骤。
        solutions: 可能的解决方案。
        next: 下一步建议。
    """

    cause: str = Field(description="故障原因")
    steps: list[str] = Field(description="排查步骤")
    solutions: list[str] = Field(description="可能的解决方案")
    next: list[str] = Field(description="下一步建议")
