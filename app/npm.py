"""NPM（node-proxy-mitm）联动：用 API 密钥管理用户策略。

链路：本服务 → NPM 的机器接口 `/api/v1`（Authorization: Bearer npk_…）。
密钥只存在服务端 SQLite，浏览器永远拿不到原文，前端只看到掩码。

需要在 NPM 控制台「设置 → 安全 → API 密钥」创建一把带
`policy:read` / `policy:write` 权限的密钥，再填到本服务「NPM 联动」里。
"""

from __future__ import annotations

from urllib.parse import quote

import requests

from . import db

TIMEOUT = 10

KEY_BASE = "npm_api_base"
KEY_SECRET = "npm_api_key"


class NpmError(Exception):
    """NPM 调用失败：status 用于回传给前端做区分（400 配置问题 / 502 上游问题）"""

    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def load_config() -> dict[str, str]:
    cfg = db.get_settings(KEY_BASE, KEY_SECRET)
    return {"api_base": cfg.get(KEY_BASE, ""), "api_key": cfg.get(KEY_SECRET, "")}


def mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 12:
        return "***"
    return f"{key[:8]}…{key[-4:]}"


def public_config() -> dict[str, object]:
    """给前端看的配置：密钥只回掩码与是否已配置"""
    cfg = load_config()
    return {
        "api_base": cfg["api_base"],
        "has_key": bool(cfg["api_key"]),
        "key_masked": mask_key(cfg["api_key"]),
    }


def _request(
    method: str,
    path: str,
    payload: dict | None = None,
    cfg: dict[str, str] | None = None,
) -> object:
    conf = cfg or load_config()
    base = (conf.get("api_base") or "").rstrip("/")
    key = conf.get("api_key") or ""
    if not base or not key:
        raise NpmError("未配置 NPM 联动，请先填写 API 地址与密钥", 400)

    url = base + path
    try:
        resp = requests.request(
            method,
            url,
            json=payload,
            headers={
                "authorization": f"Bearer {key}",
                "accept": "application/json",
            },
            timeout=TIMEOUT,
        )
    except requests.Timeout as exc:
        raise NpmError(f"连接 NPM 超时（{TIMEOUT}s）：{url}", 504) from exc
    except requests.RequestException as exc:
        raise NpmError(f"连接 NPM 失败：{exc}", 502) from exc

    try:
        body = resp.json()
    except ValueError:
        body = None

    if resp.status_code >= 400:
        detail = ""
        if isinstance(body, dict):
            detail = str(body.get("msg") or body.get("message") or "")
        if not detail:
            detail = f"HTTP {resp.status_code}"
        hint = {
            401: "密钥无效或已停用",
            403: "密钥缺少所需权限（policy:read / policy:write）",
            404: "接口不存在，请确认 API 地址包含控制台前缀（如 /_console/api/v1）",
        }.get(resp.status_code, "")
        raise NpmError(f"{hint + '：' if hint else ''}{detail}", resp.status_code)

    if isinstance(body, dict) and "data" in body:
        return body["data"]
    return body


def verify() -> dict[str, object]:
    """校验当前已保存的地址 + 密钥"""
    data = _request("GET", "/me")
    return data if isinstance(data, dict) else {}


def verify_with(api_base: str, api_key: str) -> dict[str, object]:
    """保存前校验：用待保存的地址与密钥试一次 /me，失败就不落库"""
    data = _request("GET", "/me", cfg={"api_base": api_base, "api_key": api_key})
    return data if isinstance(data, dict) else {}


def get_policy(user: str) -> dict | None:
    data = _request("GET", f"/users/{quote(user, safe='')}/policy")
    return data if isinstance(data, dict) else None


def put_policy(user: str, policy: dict, note: str | None = None) -> dict | None:
    data = _request(
        "PUT",
        f"/users/{quote(user, safe='')}/policy",
        {"policy": policy, "note": note or None},
    )
    return data if isinstance(data, dict) else None


def delete_policy(user: str) -> None:
    _request("DELETE", f"/users/{quote(user, safe='')}/policy")
