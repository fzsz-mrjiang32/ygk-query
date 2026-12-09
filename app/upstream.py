"""上游查询接口客户端。"""
from __future__ import annotations

import json
import time
from typing import Any

import requests

from . import config

HEADERS = {
    "content-type": "application/x-www-form-urlencoded",
    "accept-language": "zh-CN,zh;q=0.8",
    "user-agent": (
        "Mozilla/5.0 (Linux; Android 14; NDL-W00) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
    ),
}


def query_user(body: dict[str, str], timeout: float | None = None) -> dict[str, Any]:
    """POST user/queryUserByDeviceKey，返回统一结构（不抛异常）。"""
    url = config.UPSTREAM_BASE + "user/queryUserByDeviceKey"
    started = time.perf_counter()
    try:
        resp = requests.post(
            url, data=body, headers=HEADERS, timeout=timeout or config.QUERY_TIMEOUT
        )
        latency = int((time.perf_counter() - started) * 1000)
        text = resp.text
        try:
            payload = resp.json()
        except ValueError:
            payload = None
        return {
            "ok": True,
            "http": resp.status_code,
            "latency_ms": latency,
            "text": text,
            "json": payload,
            "error": None,
        }
    except requests.Timeout:
        return {
            "ok": False,
            "http": None,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "text": "",
            "json": None,
            "error": f"请求超时（{int(timeout or config.QUERY_TIMEOUT)}s）",
        }
    except requests.RequestException as exc:
        return {
            "ok": False,
            "http": None,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "text": "",
            "json": None,
            "error": f"{type(exc).__name__}: {exc}",
        }


def mask_token(payload: Any) -> Any:
    """入库前对 userToken 做脱敏，避免凭证长期留存。"""
    if isinstance(payload, dict):
        out = {}
        for key, value in payload.items():
            if key == "userToken" and isinstance(value, str) and value:
                out[key] = value[:6] + "…" + value[-4:] if len(value) > 12 else "***"
            else:
                out[key] = mask_token(value)
        return out
    if isinstance(payload, list):
        return [mask_token(v) for v in payload]
    return payload


def dump_raw(payload: Any, limit: int = 20000) -> str:
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload[:limit]
    try:
        text = json.dumps(mask_token(payload), ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        text = str(payload)
    return text[:limit]
