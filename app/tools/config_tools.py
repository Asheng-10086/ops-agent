"""配置 / Docker 检查工具。

读取 Docker Compose 配置，检查端口占用、环境变量、挂载卷、
服务依赖关系与健康状态。
"""
from __future__ import annotations

import os
import socket
from typing import Any
from urllib.parse import urlparse

import yaml

from app.config import get_settings
from langchain_core.tools import tool


def _read_compose(compose_file: str | None = None) -> dict[str, Any]:
    """read_compose 工具的实现：读取 Docker Compose 配置，供工具与 check_dependency_status 复用。"""
    settings = get_settings()
    path = compose_file or settings.docker_compose_file

    if not os.path.isfile(path):
        return {"compose_file": path, "services": {}, "error": "compose 文件不存在"}

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except yaml.YAMLError as exc:
        return {"compose_file": path, "services": {}, "error": f"YAML 解析失败: {exc}"}

    return {
        "compose_file": path,
        "services": data.get("services") or {},
    }


@tool
def read_compose(compose_file: str | None = None) -> dict[str, Any]:
    """读取 Docker Compose 配置，返回服务、端口、依赖、卷、环境变量。"""
    return _read_compose(compose_file=compose_file)


def _tcp_check(host: str, port: int, timeout: float = 0.5) -> dict[str, Any]:
    """TCP 连接探测：能连上即视为监听。返回 {listening, reason}。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"listening": True, "reason": None}
    except ConnectionRefusedError:
        return {"listening": False, "reason": "连接被拒绝（端口未监听）"}
    except (TimeoutError, socket.timeout):
        return {"listening": False, "reason": "连接超时（可能被防火墙过滤）"}
    except OSError as exc:
        return {"listening": False, "reason": str(exc)}


def _parse_host_port(url: str, default_port: int) -> tuple[str, int]:
    """从 URL 里拆出 host 与 port，缺省时用默认端口。"""
    parsed = urlparse(url if "://" in url else f"http://{url}")
    return parsed.hostname or "127.0.0.1", parsed.port or default_port


def _dependency_endpoint(settings: Any, image: str, name: str) -> tuple[str, str, int]:
    """根据镜像名推断依赖类型与探测地址，返回 (kind, host, port)。"""
    if "mysql" in image or "mariadb" in image:
        return "mysql", settings.mysql_host, settings.mysql_port
    if "redis" in image:
        return "redis", settings.redis_host, settings.redis_port
    if "elasticsearch" in image:
        host, port = _parse_host_port(settings.es_host, 9200)
        return "elasticsearch", host, port
    if "chroma" in image:
        return "chroma", "127.0.0.1", 8000
    return "unknown", name, 0


@tool
def check_port(host: str, port: int) -> dict[str, Any]:
    """检查端口是否被监听。"""
    if not (1 <= port <= 65535):
        return {"host": host, "port": port, "listening": False, "reason": "端口号非法"}
    result = _tcp_check(host, port)
    result["host"] = host
    result["port"] = port
    return result


@tool
def check_dependency_status(service: str) -> dict[str, Any]:
    """检查某服务依赖（DB/Redis/ES 等）是否可用。"""
    settings = get_settings()

    compose = _read_compose()
    services = compose.get("services", {})
    target = services.get(service)
    if target is None:
        return {"service": service, "error": f"compose 中不存在服务 {service}"}

    deps = target.get("depends_on") or []
    if not deps:
        return {"service": service, "all_ok": True, "dependencies": [],
                "message": "该服务未声明 depends_on"}

    results: list[dict[str, Any]] = []
    for dep in deps:
        if isinstance(dep, str):
            dep_name = dep
        elif isinstance(dep, dict):
            dep_name = dep.get("name") or dep.get("service") or ""
        else:
            dep_name = str(dep)

        dep_info = services.get(dep_name, {})
        image = (dep_info.get("image") or "").lower()
        kind, host, port = _dependency_endpoint(settings, image, dep_name)

        if port:
            check = _tcp_check(host, port)
        else:
            check = {"listening": False, "reason": "无法判断依赖类型/端口"}

        results.append({
            "dependency": dep_name,
            "kind": kind,
            "image": dep_info.get("image"),
            "host": host,
            "port": port,
            "listening": check["listening"],
            "reason": check.get("reason"),
        })

    return {
        "service": service,
        "all_ok": all(r["listening"] for r in results),
        "dependencies": results,
    }
