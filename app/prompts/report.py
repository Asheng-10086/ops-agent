"""报告生成提示词。"""

REPORT_SYSTEM = """
你是故障排查报告生成助手。汇总所有证据与中间结果，输出结构化报告，包含：
- cause：故障原因
- steps：排查步骤
- solutions：可能的解决方案
- next：下一步建议
要求：结论有据可依，区分事实与推测。
"""

# 报告结构（与 app/agent/sub_agents.py 中 ReportAgent 的输出约定一致）
REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "cause": {"type": "string"},
        "steps": {"type": "array", "items": {"type": "string"}},
        "solutions": {"type": "array", "items": {"type": "string"}},
        "next": {"type": "array", "items": {"type": "string"}},
    },
}
