"""FastAPI Web 服务。

把 ops-agent 暴露成 HTTP 接口，并提供一个聊天式前端页面。
复用 app.main 的 build_agent() / _to_report()，与 CLI 共用同一套编排逻辑。
"""
from __future__ import annotations

import logging
import secrets
import threading
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.config import (
    EDITABLE_PATH_FIELDS,
    RESTART_REQUIRED_FIELDS,
    get_settings,
    reload_settings,
    save_runtime_overrides,
)
from app.evaluate.dataset import append_feedback_example
from app.evaluate.evidence import EvidenceCollector
from app.history import get_report, list_reports, save_feedback, save_report
from app.logging_config import setup_logging
from app.main import _to_report, build_agent, invoke_agent
from app.rag.manage import ingest_paths, list_docs, remove_file, upload_document

load_dotenv()
setup_logging()

logger = logging.getLogger(__name__)

app = FastAPI(title="ops-agent", description="企业知识 + 运维诊断多智能体助手")


def _parse_user_api_keys(raw: str) -> list[tuple[str, str]]:
    """解析 WEB_API_KEYS（"key:user_id,key2:user_id2"）成 [(key, user_id), ...]。"""
    pairs: list[tuple[str, str]] = []
    for entry in raw.split(","):
        key, _, user = entry.partition(":")
        key, user = key.strip(), user.strip()
        if key and user:
            pairs.append((key, user))
    return pairs


def _resolve_user_id(x_api_key: str | None) -> str | None:
    """根据 X-API-Key 推导 user_id（服务端身份，客户端不可伪造）。"""
    if not x_api_key:
        return None
    settings = get_settings()
    for key, user in _parse_user_api_keys(settings.user_api_keys):
        if secrets.compare_digest(x_api_key, key):
            return user
    # 回退：未配置多用户映射时，单 key WEB_API_KEY -> default_user
    single = settings.api_key.get_secret_value().strip()
    if single and secrets.compare_digest(x_api_key, single):
        return "default_user"
    return None


def _require_api_key(x_api_key: str | None = Header(default=None)) -> str:
    """校验 X-API-Key，返回该 key 绑定的 user_id（鉴权 + 身份推导二合一）。"""
    settings = get_settings()
    if not settings.user_api_keys.strip() and not settings.api_key.get_secret_value().strip():
        raise HTTPException(status_code=503, detail="服务端未配置 API Key")
    user_id = _resolve_user_id(x_api_key)
    if user_id is None:
        raise HTTPException(status_code=401, detail="无效或缺失的 API Key")
    return user_id


def _get_owned_report(report_id: str, user_id: str) -> dict[str, Any]:
    """按鉴权身份取报告：不存在或不属于当前用户时一律 404（不泄露他人报告存在性）。"""
    report = get_report(report_id)
    if report is None or report["user_id"] != user_id:
        raise HTTPException(status_code=404, detail="报告不存在")
    return report

_agent = None
_lock = threading.Lock()
_INDEX = Path(__file__).parent / "static" / "index.html"


def _get_agent():
    """惰性构建 agent（首次请求时编译图，之后复用）。"""
    global _agent
    if _agent is None:
        _agent = build_agent()
    return _agent


class ChatRequest(BaseModel):
    question: str
    thread_id: str = "default"


class ChatResponse(BaseModel):
    thread_id: str
    report_id: str
    report: dict[str, Any]


class FeedbackRequest(BaseModel):
    report_id: str
    rating: Literal["up", "down"]
    comment: str = ""


class IngestRequest(BaseModel):
    paths: list[str]


class SettingsUpdate(BaseModel):
    log_dir: str
    docs_dir: str
    app_log_dir: str
    chroma_persist_dir: str
    docker_compose_file: str
    backend_root_dir: str


@app.get("/")
def index() -> FileResponse:
    """返回前端页面。"""
    return FileResponse(_INDEX)


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest, user_id: str = Depends(_require_api_key)) -> ChatResponse:
    """处理一次问答：调用 agent，返回结构化诊断报告。

    user_id 由服务端从 X-API-Key 推导（见 _require_api_key），不再信任客户端传入。
    """
    question = req.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")

    logger.info("chat 请求 thread=%s user=%s question=%.200s", req.thread_id, user_id, question)
    collector = EvidenceCollector()
    try:
        with _lock:
            result = invoke_agent(
                req.thread_id,
                _get_agent(),
                question,
                user_id=user_id,
                callbacks=[collector],
            )
    except Exception as exc:  # noqa: BLE001
        logger.exception("chat 执行失败 thread=%s question=%.200s", req.thread_id, question)
        raise HTTPException(status_code=500, detail=f"执行失败：详情请见日志文件") from exc

    report = _to_report(result)
    # 闭环断点补上：报告落库沉淀，刷新/重启后仍可查历史诊断。
    report_id = save_report(
        thread_id=req.thread_id,
        user_id=user_id,
        question=question,
        report=report,
        evidence=collector.evidence(),
    )
    return ChatResponse(thread_id=req.thread_id, report_id=report_id, report=report)


@app.get("/api/settings", dependencies=[Depends(_require_api_key)])
def get_runtime_settings() -> dict[str, Any]:
    """返回当前生效的路径类配置（.env 默认值 + 前端运行时覆盖）。"""
    settings = get_settings()
    return {field: getattr(settings, field) for field in EDITABLE_PATH_FIELDS}


@app.post("/api/settings", dependencies=[Depends(_require_api_key)])
def update_runtime_settings(req: SettingsUpdate) -> dict[str, Any]:
    """保存路径类配置到运行时配置文件，并刷新内存中的配置单例。"""
    overrides: dict[str, str] = {}
    for field in EDITABLE_PATH_FIELDS:
        value = getattr(req, field).strip()
        if not value:
            raise HTTPException(status_code=400, detail=f"{field} 不能为空")
        overrides[field] = value

    save_runtime_overrides(overrides)
    reload_settings()

    live = [f for f in EDITABLE_PATH_FIELDS if f not in RESTART_REQUIRED_FIELDS]
    restart = [f for f in EDITABLE_PATH_FIELDS if f in RESTART_REQUIRED_FIELDS]
    return {"saved": overrides, "live_fields": live, "restart_fields": restart}


@app.get("/api/history")
def history(limit: int = 50, user_id: str = Depends(_require_api_key)) -> dict[str, Any]:
    """返回当前用户的历史诊断报告列表（倒序，不含 evidence）。

    按鉴权身份自动过滤，客户端无法用任何参数越权查别人的历史。
    """
    limit = max(1, min(limit, 200))
    return {"reports": list_reports(limit=limit, user_id=user_id)}


@app.get("/api/history/{report_id}")
def history_detail(report_id: str, user_id: str = Depends(_require_api_key)) -> dict[str, Any]:
    """返回单条报告的完整内容（含 evidence 与反馈），仅限本人。"""
    return _get_owned_report(report_id, user_id)


@app.post("/api/feedback")
def feedback(req: FeedbackRequest, user_id: str = Depends(_require_api_key)) -> dict[str, Any]:
    """接收用户对某次诊断的 👍/👎 反馈：落库，并追加到 LangSmith 反馈数据集。

    只允许对本人名下的报告反馈；user_id 取鉴权身份而非客户端/存储值。
    """
    report = _get_owned_report(req.report_id, user_id)

    feedback_id = save_feedback(
        report_id=req.report_id,
        thread_id=report["thread_id"],
        user_id=user_id,
        rating=req.rating,
        comment=req.comment.strip(),
    )

    # 追加到 LangSmith（攒批后回灌评估）。失败只记日志，不阻断反馈落库。
    try:
        append_feedback_example(
            question=report["question"],
            report=report["report"],
            rating=req.rating,
            comment=req.comment.strip(),
            feedback_id=feedback_id,
            thread_id=report["thread_id"],
            user_id=user_id,
        )
    except Exception as exc:  # noqa: BLE001 —— 无 LangSmith 配置时不应让接口报错
        logger.warning("反馈已落库，但追加到 LangSmith 数据集失败：%s", exc)

    return {"id": feedback_id, "status": "ok"}


# ---------------------------------------------------------------------------
# 知识库管理：上传 / 列表 / 删除 / 增量入库
# ---------------------------------------------------------------------------

_MAX_DOC_BYTES = 20 * 1024 * 1024  # 单文件上传上限 20MB


@app.post("/api/docs", dependencies=[Depends(_require_api_key)])
def upload_doc(file: UploadFile = File(...)) -> dict[str, Any]:
    """上传文档并增量入库（支持 .md / .pdf / .docx）。"""
    content = file.file.read()
    if not content:
        raise HTTPException(status_code=400, detail="文件为空")
    if len(content) > _MAX_DOC_BYTES:
        raise HTTPException(status_code=413, detail="文件过大（>20MB）")

    try:
        result = upload_document(file.filename or "", content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 —— 解析/向量化失败，文件保留可重试
        logger.exception("文档上传后入库失败 filename=%.200s", file.filename)
        raise HTTPException(status_code=500, detail=f"入库失败：{exc}") from exc
    return result


@app.get("/api/docs", dependencies=[Depends(_require_api_key)])
def list_documents() -> dict[str, Any]:
    """列出知识库文档及其入库状态。"""
    return {"docs": list_docs()}


@app.delete("/api/docs/{filename}", dependencies=[Depends(_require_api_key)])
def delete_doc(filename: str) -> dict[str, Any]:
    """删除文档文件并清除其全部向量片段。"""
    try:
        removed = remove_file(filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="文档不存在") from None
    return {"filename": filename, "removed_chunks": removed}


@app.post("/api/docs/ingest", dependencies=[Depends(_require_api_key)])
def ingest_selected(req: IngestRequest) -> dict[str, Any]:
    """手动增量：只入库指定路径的文件（新文件或改动过的源路径，按稳定 id 覆盖）。"""
    try:
        return ingest_paths(req.paths)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


if __name__ == "__main__":
    import uvicorn
    from app.lifecycle import start_maintenance
    
    start_maintenance(interval_hours=24,days=30)
    uvicorn.run(app, host="0.0.0.0", port=8000, log_config=None)

