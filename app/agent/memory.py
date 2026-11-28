"""长期记忆工具集。

把长期记忆闭环的每一步封装成工具，交给编排 agent 自行执行：

    recall_memory    —— 诊断开始前：召回与该用户相关的历史记忆
    save_memory      —— 诊断进行中：发现一条值得长期记住的内容时立即保存
    extract_memories —— 诊断收尾时：拿到最终报告后批量抽取并落库（内部调用专用抽取 LLM）
    update_memory    —— 发现旧记忆过时/错误时：纠正而不是新增
    delete_memory    —— 明确过时/错误且不再有用时：删除

所有工具都：
1. 按 user_id（取自 runtime.context，即 context_schema 注入的运行期上下文，缺省 "default"）做命名空间隔离，
   不同用户/租户互不污染；
2. 写库前按 content 去重，重复内容覆盖旧条目，避免记忆库无限膨胀；
3. recall 优先走语义检索（需要 build_agent 里给 SqliteStore 配 index），
   未配 index 时退化为「字符重叠 + 重要度」打分，保证中文召回至少可用。
"""
from __future__ import annotations

import time
import uuid

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from langchain.tools import ToolRuntime
from langgraph.config import get_store
from pydantic import BaseModel, Field

_DEFAULT_USER = "default"


# ---------------------------------------------------------------------------
# 底层逻辑（非工具）
# ---------------------------------------------------------------------------

def _user_id(runtime) -> str:
    """从 runtime.context（context_schema 注入的运行期上下文）取 user_id，实现按用户隔离。"""
    ctx = getattr(runtime, "context", None)
    if isinstance(ctx, dict):
        return str(ctx.get("user_id", _DEFAULT_USER))
    if ctx is not None:
        return str(getattr(ctx, "user_id", _DEFAULT_USER))
    return _DEFAULT_USER


def _ns(user_id: str) -> tuple[str, str]:
    """命名空间：("mem", user_id)。recall 用该前缀即可覆盖该用户全部记忆。"""
    return ("mem", user_id)


def _find_by_content(store, ns: tuple[str, str], content: str):
    """按 content 精确匹配已有记忆，命中返回 SearchItem，否则 None。"""
    hits = store.search(ns, filter={"content": content}, limit=1)
    return hits[0] if hits else None


def _put(store, user_id: str, content: str, memory_type: str, importance: float) -> tuple[str, bool]:
    """写入一条记忆（去重后），返回 (key, 是否新增)。"""
    ns = _ns(user_id)
    dup = _find_by_content(store, ns, content)
    key = dup.key if dup else uuid.uuid4().hex
    store.put(ns, key, {
        "content": content,
        "memory_type": memory_type,
        "importance": float(importance),
        "created_at": time.time(),
    })
    return key, dup is None


def _recall(store, user_id: str, query: str, limit: int) -> list[dict]:
    """召回相关记忆：语义检索优先，无 index 时退化为字符重叠打分。"""
    ns = _ns(user_id)

    # 1) 语义检索（依赖 SqliteStore 配置了 index + embed；未配时走兜底）
    try:
        items = store.search(ns, query=query, limit=limit * 2)
        if items:
            return [it.value for it in items[:limit]]
    except Exception:
        pass

    # 2) 兜底：字符重叠（中文友好）+ 重要度排序
    q = set(query.replace(" ", ""))
    scored: list[tuple[int, dict]] = []
    for it in store.search(ns, limit=100):
        value = it.value
        overlap = sum(1 for ch in q if ch in str(value.get("content", "")))
        scored.append((overlap, value))
    scored.sort(key=lambda x: (-x[0], -float(x[1].get("importance", 0.5))))
    return [v for o, v in scored if o > 0][:limit]


# ---------------------------------------------------------------------------
# 抽取用的结构化输出模型（extract_memories 内部使用）
# ---------------------------------------------------------------------------

class _MemoryItem(BaseModel):
    content: str = Field(description="一句话、自包含的记忆内容")
    memory_type: str = Field(description="fact / preference / event")
    importance: float = Field(default=0.5, description="0~1 重要度")


class _MemoryExtraction(BaseModel):
    items: list[_MemoryItem] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 工具定义
# ---------------------------------------------------------------------------

@tool
def recall_memory(query: str, limit: int = 5, runtime: ToolRuntime = None) -> str:
    """【开始排查一个问题之前调用】按语义召回与该用户相关的历史长期记忆，避免重复踩坑。

    何时调用：
    - 每次开始排查一个新问题之前，用当前问题原文作为 query 调用一次；
    - 召回的可能是过去的故障根因、服务拓扑、有效修复手段，用于指导后续排查方向。

    何时不调用：
    - 与历史无任何关联的纯闲聊、不需要经验的简单问答。

    参数：
    - query: 召回关键词，直接用当前问题原文即可。
    - limit: 返回条数，默认 5。

    返回：命中的记忆列表（含类型与重要度）；没有命中返回说明。
    """
    rows = _recall(get_store(), _user_id(runtime), query, limit)
    if not rows:
        return "（没有找到相关的长期记忆）"
    return "\n".join(
        f"- [{r.get('memory_type', 'fact')} | 重要度 {r.get('importance', 0.5)}] {r.get('content', '')}"
        for r in rows
    )


@tool
def save_memory(content: str, memory_type: str = "fact", importance: float = 0.5, runtime: ToolRuntime = None) -> str:
    """【发现值得长期记住的内容时，立即调用】把一条事实/偏好/事件写入长期记忆。

    何时调用：
    - 排查中发现通用、可复用的知识（服务依赖关系、已知故障模式、有效修复命令）时当场保存；
    - 用户表达长期偏好（如「以后都用 X」）或纠正你时；
    - 内容必须一句话说清、脱离本次对话也能看懂。

    何时不调用：
    - 只对本次会话有意义的一次性细节（某次查询的临时返回值）；
    - 简单问答、寒暄、临时状态。

    参数：
    - content: 一条自包含的记忆内容（一句话）。
    - memory_type: fact(事实) / preference(偏好) / event(事件)，默认 fact。
    - importance: 0~1 重要度，越重要召回越靠前，默认 0.5。

    返回：保存结果（新增 or 更新已有记忆）。
    """
    key, is_new = _put(get_store(), _user_id(runtime), content, memory_type, importance)
    return f"{'已保存新记忆' if is_new else '已更新已有记忆'}（key={key[:8]}…）"


@tool
def extract_memories(report_text: str, runtime: ToolRuntime = None) -> str:
    """【诊断收尾、拿到最终报告后调用】从整份报告中批量抽取值得长期记住的内容并落库。

    何时调用：
    - 完成一次诊断、已经得出最终报告/结论时调用一次，把可复用的根因、修复手段沉淀下来；
    - 与 save_memory（逐条即时保存）互补：save_memory 记中途发现，本工具在收尾时对整份报告
      做一次系统抽取，避免遗漏。

    何时不调用：
    - 诊断还没结束、报告还没定稿时（会抽到半成品）。

    参数：
    - report_text: 本次诊断的最终报告全文（cause/steps/solutions/next 拼成一段文字）。

    返回：抽取并保存了几条，以及各自内容；无可记内容时说明为空。
    """
    from app.llm import get_llm
    from app.prompts.orchestrator import MEMORY_EXTRACTION_SYSTEM

    try:
        result = get_llm().with_structured_output(_MemoryExtraction).invoke([
            SystemMessage(content=MEMORY_EXTRACTION_SYSTEM),
            HumanMessage(content=f"诊断报告：\n{report_text}"),
        ])
    except Exception as exc:  # noqa: BLE001
        return f"抽取失败：{exc}"

    if not result.items:
        return "没有值得长期记住的内容（items 为空）。"

    store = get_store()
    user_id = _user_id(runtime)
    saved: list[str] = []
    for it in result.items:
        _, is_new = _put(store, user_id, it.content, it.memory_type, it.importance)
        saved.append(f"- {'新增' if is_new else '更新'} [{it.memory_type}|{it.importance:.2f}] {it.content}")
    return f"已抽取并保存 {len(saved)} 条：\n" + "\n".join(saved)


@tool
def update_memory(old_content: str, new_content: str, memory_type: str | None = None, importance: float | None = None, runtime: ToolRuntime = None) -> str:
    """【发现旧记忆过时/错误时调用】用新内容纠正一条已有记忆，而不是新增一条。

    何时调用：
    - 召回的记忆与实际不符、或服务拓扑/修复手段已经变更时，更新它，避免记忆库新旧矛盾；
    - old_content 尽量用 recall_memory 返回的原文片段，以便精确定位。

    参数：
    - old_content: 要纠正的旧记忆内容（原文，或能唯一定位它的关键词）。
    - new_content: 纠正后的新内容。
    - memory_type / importance: 可选，一并更新；不传则保留原值。

    返回：更新结果；未命中时提示改用 save_memory。
    """
    store = get_store()
    ns = _ns(_user_id(runtime))
    target = _find_by_content(store, ns, old_content)
    if target is None:
        for it in store.search(ns, limit=100):
            if old_content in str(it.value.get("content", "")):
                target = it
                break
    if target is None:
        return "没有找到要更新的记忆（old_content 未命中）；如需新增请用 save_memory。"

    value = dict(target.value)
    value["content"] = new_content
    if memory_type is not None:
        value["memory_type"] = memory_type
    if importance is not None:
        value["importance"] = float(importance)
    value["updated_at"] = time.time()
    store.put(ns, target.key, value)
    return "已更新记忆。"


@tool
def delete_memory(content: str, runtime: ToolRuntime = None) -> str:
    """【明确过时/错误且不再有用时调用】删除一条长期记忆。

    何时调用：
    - 记忆已被证实完全错误、或对应服务已下线/不再存在，留着会误导未来诊断时。

    何时不调用：
    - 只是部分过时请用 update_memory 纠正，而不是删除。

    参数：
    - content: 要删除的记忆内容（原文，或能唯一定位它的关键词）。

    返回：删除结果；未命中时说明。
    """
    store = get_store()
    ns = _ns(_user_id(runtime))
    target = _find_by_content(store, ns, content)
    if target is None:
        for it in store.search(ns, limit=100):
            if content in str(it.value.get("content", "")):
                target = it
                break
    if target is None:
        return "没有找到要删除的记忆。"
    store.delete(ns, target.key)
    return "已删除记忆。"


# ---------------------------------------------------------------------------
# 汇总：方便在 main.py 里一次性注册（main.py 目前只注册了 save_memory / recall_memory）
# ---------------------------------------------------------------------------

MEMORY_TOOLS = [
    recall_memory,
    save_memory,
    extract_memories,
    update_memory,
    delete_memory,
]
