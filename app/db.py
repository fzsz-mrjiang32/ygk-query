"""SQLite 存储：查询记录 + 访问日志。"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS queries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at   TEXT    NOT NULL,          -- 本地时间 YYYY-MM-DD HH:MM:SS
    branch       TEXT,                      -- S 序列号 / M MAC / A AndroidID
    hardware_id  TEXT,
    device_id    TEXT,
    model        TEXT,
    brand        TEXT,
    device_name  TEXT,
    success      INTEGER DEFAULT 0,
    http_status  INTEGER,
    api_status   INTEGER,
    api_msg      TEXT,
    latency_ms   INTEGER,
    user_id      TEXT,
    user_name    TEXT,
    real_name    TEXT,
    organ_name   TEXT,
    class_name   TEXT,
    period_name  TEXT,
    phone        TEXT,
    ip           TEXT,
    user_agent   TEXT,
    raw_response TEXT,
    error        TEXT
);
CREATE INDEX IF NOT EXISTS idx_queries_created ON queries (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_queries_device  ON queries (device_id);
CREATE INDEX IF NOT EXISTS idx_queries_success ON queries (success);

CREATE TABLE IF NOT EXISTS requests (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT    NOT NULL,
    ip         TEXT,
    method     TEXT,
    path       TEXT,
    status     INTEGER,
    latency_ms INTEGER,
    user_agent TEXT,
    referer    TEXT
);
CREATE INDEX IF NOT EXISTS idx_requests_created ON requests (created_at DESC);

-- 键值配置（NPM 联动等运行期设置，改完立即生效，不需要改 .env 重启）
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""

_QUERY_COLUMNS = (
    "created_at", "branch", "hardware_id", "device_id", "model", "brand", "device_name",
    "success", "http_status", "api_status", "api_msg", "latency_ms", "user_id", "user_name",
    "real_name", "organ_name", "class_name", "period_name", "phone", "ip", "user_agent",
    "raw_response", "error",
)


def now() -> datetime:
    return datetime.now(ZoneInfo(config.TIMEZONE))


def now_str() -> str:
    return now().strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def connect():
    conn = sqlite3.connect(str(config.DB_PATH), timeout=20)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)


def get_setting(key: str, default: str = "") -> str:
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def get_settings(*keys: str) -> dict[str, str]:
    if not keys:
        return {}
    marks = ", ".join("?" for _ in keys)
    with connect() as conn:
        rows = conn.execute(f"SELECT key, value FROM settings WHERE key IN ({marks})", keys).fetchall()
    found = {r["key"]: r["value"] for r in rows}
    return {k: found.get(k, "") for k in keys}


def insert_query(record: dict[str, Any]) -> int:
    cols = ", ".join(_QUERY_COLUMNS)
    marks = ", ".join("?" for _ in _QUERY_COLUMNS)
    values = [record.get(c) for c in _QUERY_COLUMNS]
    with connect() as conn:
        cur = conn.execute(f"INSERT INTO queries ({cols}) VALUES ({marks})", values)
        return int(cur.lastrowid)


def insert_request(record: dict[str, Any]) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO requests (created_at, ip, method, path, status, latency_ms, user_agent, referer)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.get("created_at"), record.get("ip"), record.get("method"), record.get("path"),
                record.get("status"), record.get("latency_ms"), record.get("user_agent"), record.get("referer"),
            ),
        )


def _where(filters: dict[str, Any]) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    keyword = (filters.get("q") or "").strip()
    if keyword:
        like = f"%{keyword}%"
        clauses.append(
            "(device_id LIKE ? OR hardware_id LIKE ? OR user_name LIKE ? OR real_name LIKE ?"
            " OR organ_name LIKE ? OR phone LIKE ? OR ip LIKE ?)"
        )
        params.extend([like] * 7)

    if filters.get("success") in (0, 1):
        clauses.append("success = ?")
        params.append(filters["success"])

    branch = filters.get("branch")
    if branch in ("S", "M", "A"):
        clauses.append("branch = ?")
        params.append(branch)

    if filters.get("date_from"):
        clauses.append("created_at >= ?")
        params.append(f"{filters['date_from']} 00:00:00")
    if filters.get("date_to"):
        clauses.append("created_at <= ?")
        params.append(f"{filters['date_to']} 23:59:59")

    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return where, params


def list_queries(filters: dict[str, Any], page: int, size: int) -> dict[str, Any]:
    where, params = _where(filters)
    offset = (page - 1) * size
    with connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM queries{where}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT id, created_at, branch, hardware_id, device_id, model, brand, device_name,"
            f" success, http_status, api_status, api_msg, latency_ms, user_id, user_name, real_name,"
            f" organ_name, class_name, period_name, phone, ip"
            f" FROM queries{where} ORDER BY id DESC LIMIT ? OFFSET ?",
            [*params, size, offset],
        ).fetchall()
    return {"total": total, "items": [dict(r) for r in rows]}


def get_query(query_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM queries WHERE id = ?", (query_id,)).fetchone()
    return dict(row) if row else None


def list_requests(page: int, size: int, keyword: str = "") -> dict[str, Any]:
    where, params = "", []
    if keyword.strip():
        like = f"%{keyword.strip()}%"
        where = " WHERE path LIKE ? OR ip LIKE ? OR user_agent LIKE ?"
        params = [like, like, like]
    with connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM requests{where}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM requests{where} ORDER BY id DESC LIMIT ? OFFSET ?",
            [*params, size, (page - 1) * size],
        ).fetchall()
    return {"total": total, "items": [dict(r) for r in rows]}


def stats(days: int = 7) -> dict[str, Any]:
    today = now_str()[:10]
    since = (now() - timedelta(days=days - 1)).strftime("%Y-%m-%d 00:00:00")
    with connect() as conn:
        overall = conn.execute(
            "SELECT COUNT(*) AS total, COALESCE(SUM(success), 0) AS success,"
            " COALESCE(AVG(latency_ms), 0) AS avg_ms, COUNT(DISTINCT device_id) AS devices FROM queries"
        ).fetchone()
        today_row = conn.execute(
            "SELECT COUNT(*) AS total, COALESCE(SUM(success), 0) AS success FROM queries WHERE created_at >= ?",
            (f"{today} 00:00:00",),
        ).fetchone()
        visits = conn.execute(
            "SELECT COUNT(*) AS total FROM requests WHERE created_at >= ?", (f"{today} 00:00:00",)
        ).fetchone()
        trend_rows = conn.execute(
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS total,"
            " COALESCE(SUM(success), 0) AS success FROM queries WHERE created_at >= ?"
            " GROUP BY day ORDER BY day",
            (since,),
        ).fetchall()
        top_rows = conn.execute(
            "SELECT device_id, hardware_id, branch, COUNT(*) AS total, MAX(created_at) AS last_at"
            " FROM queries GROUP BY device_id ORDER BY total DESC LIMIT 8"
        ).fetchall()

    trend_map = {r["day"]: r for r in trend_rows}
    trend = []
    for i in range(days):
        day = (now() - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        row = trend_map.get(day)
        trend.append({
            "day": day,
            "label": day[5:],
            "total": row["total"] if row else 0,
            "success": row["success"] if row else 0,
        })

    total = overall["total"] or 0
    return {
        "total": total,
        "success": overall["success"] or 0,
        "fail": total - (overall["success"] or 0),
        "rate": round((overall["success"] or 0) * 100 / total, 1) if total else 0.0,
        "avg_ms": round(overall["avg_ms"] or 0),
        "devices": overall["devices"] or 0,
        "today": today_row["total"] or 0,
        "today_success": today_row["success"] or 0,
        "visits_today": visits["total"] or 0,
        "trend": trend,
        "top": [dict(r) for r in top_rows],
    }


def export_rows(filters: dict[str, Any], limit: int = 5000) -> Iterable[sqlite3.Row]:
    where, params = _where(filters)
    with connect() as conn:
        cur = conn.execute(
            f"SELECT * FROM queries{where} ORDER BY id DESC LIMIT ?", [*params, limit]
        )
        for row in cur.fetchall():
            yield row
