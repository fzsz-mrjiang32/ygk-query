"""YGK OUT 查询服务：前端页面 + 查询接口 + 后台管理接口。"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import re
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from . import config, crypto, db, npm, upstream

VIEWS_DIR = config.BASE_DIR / "app" / "views"
COOKIE_NAME = "ygk_admin"

DEFAULT_PROFILE = {
    "manufacturer": "HONOR",
    "brand": "HONOR",
    "model": "NDL-W00",
    "version": "12",
    "system": "14",
    "screen": "2000x1200",
    "battery": "100",
    "deviceName": "荣耀平板Z5第二代",
    "totalSpace": "128000000000",
    "usableSpace": "10000000000",
}

BRANCH_LABEL = {"S": "序列号", "M": "MAC地址", "A": "AndroidID"}
MAC_RE = re.compile(r"^[0-9A-F]{12}$")

# 前端可见的用户字段（不含 userToken 等凭证）
USER_FIELDS = (
    "userId", "userName", "name", "organName", "groupName", "className",
    "periodName", "phone", "useStartTime", "useEndTime",
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    yield


app = FastAPI(title="YGK OUT 查询服务", docs_url=None, redoc_url=None, lifespan=lifespan)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real = request.headers.get("x-real-ip")
    if real:
        return real.strip()
    return request.client.host if request.client else "-"


@app.middleware("http")
async def access_log(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)

    # v0.11.2：HTTPS 部署下消除「连接不安全」提示。
    # 站点本身只请求同源资源，但历史页面里的 data: SVG favicon 曾带 http 命名空间，
    # 加上后台可填 http 的 NPM 地址，Chrome 会把它判成混合内容。
    # upgrade-insecure-requests 让浏览器自动升级任何遗漏的 http 子资源；HSTS 阻止后续降级。
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; connect-src 'self'; upgrade-insecure-requests",
    )
    response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer-when-downgrade")

    path = request.url.path
    # 只记录前端访问与查询接口，避免后台轮询把日志刷满
    if not path.startswith(("/api/admin", "/favicon")):
        try:
            db.insert_request({
                "created_at": db.now_str(),
                "ip": client_ip(request),
                "method": request.method,
                "path": path + (f"?{request.url.query}" if request.url.query else ""),
                "status": response.status_code,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "user_agent": request.headers.get("user-agent", "")[:400],
                "referer": request.headers.get("referer", "")[:400],
            })
        except Exception:  # 日志失败不影响主流程
            pass
    return response


# ---------------------------------------------------------------- 后台口令
def _session_token() -> str:
    """由口令派生会话票据：改口令即让旧 Cookie 全部失效。"""
    return hmac.new(
        config.ADMIN_PASSWORD.encode("utf-8"), b"ygk-admin-session-v1", hashlib.sha256
    ).hexdigest()


def _is_authed(request: Request) -> bool:
    if not config.ADMIN_PASSWORD:
        return True
    token = _session_token()
    cookie = request.cookies.get(COOKIE_NAME, "")
    header = request.headers.get("x-admin-key", "")
    if cookie and hmac.compare_digest(cookie.encode(), token.encode()):
        return True
    return bool(header) and hmac.compare_digest(
        header.encode(), config.ADMIN_PASSWORD.encode()
    )


def require_admin(request: Request) -> None:
    if not _is_authed(request):
        raise HTTPException(401, "需要后台口令")


# 简单的失败次数限制，防止在线爆破
_fails: dict[str, deque[float]] = defaultdict(deque)
_fails_lock = threading.Lock()
MAX_FAILS = 8
FAIL_WINDOW = 300


def _too_many_fails(ip: str) -> bool:
    now = time.time()
    with _fails_lock:
        bucket = _fails[ip]
        while bucket and now - bucket[0] > FAIL_WINDOW:
            bucket.popleft()
        return len(bucket) >= MAX_FAILS


def _record_fail(ip: str) -> None:
    with _fails_lock:
        _fails[ip].append(time.time())


@app.post("/api/admin/login")
def admin_login(payload: dict[str, Any], request: Request) -> Any:
    ip = client_ip(request)
    if _too_many_fails(ip):
        raise HTTPException(429, "尝试次数过多，请 5 分钟后再试")
    if not config.ADMIN_PASSWORD:
        return {"ok": True, "protected": False}

    password = str(payload.get("password", ""))
    if not hmac.compare_digest(password.encode(), config.ADMIN_PASSWORD.encode()):
        _record_fail(ip)
        raise HTTPException(401, "口令不正确")

    with _fails_lock:
        _fails.pop(ip, None)
    resp = JSONResponse({"ok": True, "protected": True})
    resp.set_cookie(
        COOKIE_NAME,
        _session_token(),
        max_age=config.SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return resp


@app.post("/api/admin/logout")
def admin_logout() -> Any:
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@app.get("/api/admin/session")
def admin_session(request: Request) -> dict[str, Any]:
    return {"authed": _is_authed(request), "protected": bool(config.ADMIN_PASSWORD)}


# ---------------------------------------------------------------- 页面
@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(VIEWS_DIR / "index.html", headers={"cache-control": "no-store"})


@app.get("/" + config.ADMIN_PATH, include_in_schema=False)
def admin_page() -> FileResponse:
    return FileResponse(VIEWS_DIR / "admin.html", headers={"cache-control": "no-store"})


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "upstream": config.UPSTREAM_BASE, "key_bits": crypto.KEY_BITS}


@app.post("/api/query")
def query(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    branch = str(payload.get("branch", "S")).upper()
    if branch not in BRANCH_LABEL:
        raise HTTPException(400, "标识来源不合法")

    value = str(payload.get("value", "")).strip()
    if not value:
        raise HTTPException(400, f"请填写{BRANCH_LABEL[branch]}")

    normalized = value.replace(":", "").replace("-", "").upper() if branch == "M" else value
    if branch == "M" and not MAC_RE.match(normalized):
        raise HTTPException(400, "MAC 地址需为 12 位十六进制，如 A0B1C2D3E4F5")
    if len(normalized) > 64:
        raise HTTPException(400, "标识长度不能超过 64 个字符")

    profile_in = payload.get("profile")
    profile = {**DEFAULT_PROFILE, **(profile_in if isinstance(profile_in, dict) else {})}
    try:
        built = crypto.build_payload(branch, normalized, profile)
    except ValueError as exc:
        raise HTTPException(400, f"加密失败：{exc}") from exc

    result = upstream.query_user(built["body"])
    body_json = result["json"] if isinstance(result["json"], dict) else None
    if result["ok"] and body_json is None:
        # HTTP 200 但不是 JSON：多为 WAF/网关拦截页
        result["error"] = "上游响应不是 JSON（可能被网关或 WAF 拦截）"
    api_status = body_json.get("status") if body_json else None
    api_msg = (body_json.get("msg") or "") if body_json else ""
    bound = api_status == 200
    data = (body_json.get("data") or {}) if bound else {}
    user = {k: data.get(k) for k in USER_FIELDS if data.get(k) not in (None, "")}

    record = {
        "created_at": db.now_str(),
        "branch": branch,
        "hardware_id": built["hardware"],
        "device_id": built["device_id"],
        "model": str(profile.get("model", "")),
        "brand": str(profile.get("brand", "")),
        "device_name": str(profile.get("deviceName", "")),
        "success": 1 if bound else 0,
        "http_status": result["http"],
        "api_status": api_status,
        "api_msg": api_msg,
        "latency_ms": result["latency_ms"],
        "user_id": str(data.get("userId") or "") or None,
        "user_name": data.get("userName"),
        "real_name": data.get("name"),
        "organ_name": data.get("organName"),
        "class_name": data.get("groupName") or data.get("className"),
        "period_name": data.get("periodName"),
        "phone": data.get("phone"),
        "ip": client_ip(request),
        "user_agent": request.headers.get("user-agent", "")[:400],
        "raw_response": upstream.dump_raw(body_json if body_json is not None else result["text"]),
        "error": result["error"],
    }
    record_id = db.insert_query(record)

    meta = {
        "endpoint": config.UPSTREAM_BASE + "user/queryUserByDeviceKey",
        "device_bytes": built["device_bytes"],
        "chunks": built["chunks"],
        "key_bits": crypto.KEY_BITS,
        "device_key_head": built["body"]["deviceKey"][:28],
        "device_key_len": len(built["body"]["deviceKey"]),
        "json_device_len": len(built["body"]["jsonDevice"]),
        "extra_info_len": len(built["body"]["extraInfo"]),
        "plain_device": built["raw_device"],
    }

    return {
        "ok": result["ok"] and body_json is not None,
        "record_id": record_id,
        "device": {
            "branch": branch,
            "branch_label": BRANCH_LABEL[branch],
            "hardware": built["hardware"],
            "device_id": built["device_id"],
            "model": record["model"],
            "brand": record["brand"],
            "device_name": record["device_name"],
        },
        "http": result["http"],
        "latency_ms": result["latency_ms"],
        "status": api_status,
        "msg": api_msg,
        "bound": bound,
        "data": user,
        "error": result["error"],
        "meta": meta,
    }


# ---------------------------------------------------------------- 后台管理
admin_api = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])


# ---------------------------------------------------------------- NPM 联动
@admin_api.get("/npm")
def npm_config() -> dict[str, Any]:
    """当前联动配置（密钥只回掩码）"""
    return npm.public_config()


@admin_api.get("/npm/status")
def npm_status() -> dict[str, Any]:
    """测试已保存的配置是否可用"""
    try:
        info = npm.verify()
    except npm.NpmError as exc:
        raise HTTPException(exc.status, exc.message) from exc
    return {"ok": True, "info": info}


@admin_api.put("/npm")
def npm_save(payload: dict[str, Any]) -> dict[str, Any]:
    """保存前先调一次 /me 验证，验证不过不落库（避免存进一把错密钥）"""
    api_base = str(payload.get("api_base", "")).strip()
    api_key = str(payload.get("api_key", "")).strip()
    if not api_base:
        raise HTTPException(400, "请填写 NPM API 地址")
    if not api_key:
        # 允许只改地址：沿用已保存的密钥
        api_key = npm.load_config()["api_key"]
    if not api_key:
        raise HTTPException(400, "请填写 API 密钥")

    try:
        info = npm.verify_with(api_base, api_key)
    except npm.NpmError as exc:
        raise HTTPException(exc.status, exc.message) from exc

    db.set_setting(npm.KEY_BASE, api_base)
    db.set_setting(npm.KEY_SECRET, api_key)
    return {"ok": True, "info": info, **npm.public_config()}


@admin_api.delete("/npm")
def npm_clear() -> dict[str, Any]:
    db.set_setting(npm.KEY_BASE, "")
    db.set_setting(npm.KEY_SECRET, "")
    return {"ok": True, **npm.public_config()}


@admin_api.get("/npm/policy")
def npm_policy(user: str = Query(..., min_length=1)) -> dict[str, Any]:
    try:
        data = npm.get_policy(user)
    except npm.NpmError as exc:
        raise HTTPException(exc.status, exc.message) from exc
    return {"ok": True, "user": user, "policy": data}


@admin_api.put("/npm/policy")
def npm_policy_save(payload: dict[str, Any]) -> dict[str, Any]:
    user = str(payload.get("user", "")).strip()
    if not user:
        raise HTTPException(400, "缺少用户名")
    raw = payload.get("policy")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except ValueError as exc:
            raise HTTPException(400, "策略不是合法 JSON") from exc
    if not isinstance(raw, dict):
        raise HTTPException(400, "策略必须是 JSON 对象")
    try:
        data = npm.put_policy(user, raw, payload.get("note"))
    except npm.NpmError as exc:
        raise HTTPException(exc.status, exc.message) from exc
    return {"ok": True, "user": user, "policy": data}


@admin_api.delete("/npm/policy")
def npm_policy_delete(user: str = Query(..., min_length=1)) -> dict[str, Any]:
    try:
        npm.delete_policy(user)
    except npm.NpmError as exc:
        raise HTTPException(exc.status, exc.message) from exc
    return {"ok": True, "user": user, "deleted": True}


@admin_api.get("/stats")
def admin_stats(days: int = Query(7, ge=1, le=30)) -> dict[str, Any]:
    return db.stats(days)


@admin_api.get("/queries")
def admin_queries(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=config.MAX_PAGE_SIZE),
    q: str = "",
    success: str = "",
    branch: str = "",
    date_from: str = "",
    date_to: str = "",
) -> dict[str, Any]:
    filters = {
        "q": q,
        "success": {"1": 1, "0": 0}.get(success, None),
        "branch": branch,
        "date_from": date_from,
        "date_to": date_to,
    }
    return db.list_queries(filters, page, size)


@admin_api.get("/queries/{query_id}")
def admin_query_detail(query_id: int) -> dict[str, Any]:
    row = db.get_query(query_id)
    if not row:
        raise HTTPException(404, "记录不存在")
    return row


@admin_api.get("/requests")
def admin_requests(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=config.MAX_PAGE_SIZE),
    q: str = "",
) -> dict[str, Any]:
    return db.list_requests(page, size, q)


@admin_api.get("/export.csv")
def admin_export(
    q: str = "",
    success: str = "",
    branch: str = "",
    date_from: str = "",
    date_to: str = "",
) -> Response:
    filters = {
        "q": q,
        "success": {"1": 1, "0": 0}.get(success, None),
        "branch": branch,
        "date_from": date_from,
        "date_to": date_to,
    }
    columns = [
        ("id", "ID"), ("created_at", "时间"), ("branch", "标识来源"), ("hardware_id", "硬件标识"),
        ("device_id", "设备ID"), ("model", "型号"), ("brand", "品牌"), ("success", "是否绑定"),
        ("api_status", "业务状态"), ("api_msg", "业务消息"), ("http_status", "HTTP"),
        ("latency_ms", "耗时ms"), ("user_name", "用户名"), ("real_name", "姓名"),
        ("organ_name", "学校"), ("class_name", "班级"), ("phone", "手机号"), ("ip", "IP"),
    ]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([label for _, label in columns])
    for row in db.export_rows(filters):
        values = []
        for key, _ in columns:
            value = row[key]
            values.append(BRANCH_LABEL.get(value, value) if key == "branch" else value)
        writer.writerow(values)
    filename = f"queries_{db.now().strftime('%Y%m%d_%H%M')}.csv"
    return Response(
        content=("\ufeff" + buffer.getvalue()).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"content-disposition": f'attachment; filename="{filename}"'},
    )


app.include_router(admin_api)
