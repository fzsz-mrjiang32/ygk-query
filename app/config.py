"""运行配置：先读 .env，再用环境变量覆盖。"""
from __future__ import annotations

import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """极简 .env 解析：KEY=VALUE，支持 # 注释，不覆盖已有环境变量。"""
    path = BASE_DIR / ".env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()

# 数据目录与 SQLite 文件
DATA_DIR = Path(os.getenv("YGK_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "ygk.db"

# 上游接口
UPSTREAM_BASE = os.getenv("YGK_UPSTREAM", "https://s.boeyu.com/").rstrip("/") + "/"
QUERY_TIMEOUT = float(os.getenv("YGK_TIMEOUT", "15"))

# 展示时区
TIMEZONE = os.getenv("YGK_TZ", "Asia/Shanghai")

# 单页最大记录数
MAX_PAGE_SIZE = 200


def _normalize_path(raw: str) -> str:
    """管理入口路径：去掉首尾斜杠，只保留安全字符。"""
    cleaned = re.sub(r"[^A-Za-z0-9_\-/]", "", (raw or "").strip()).strip("/")
    cleaned = re.sub(r"/{2,}", "/", cleaned)
    return cleaned or "admin"


# 后台管理：口令为空则不校验（仅建议内网使用）
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "").strip()
ADMIN_PATH = _normalize_path(os.getenv("ADMIN_PATH", "admin"))
SESSION_DAYS = int(os.getenv("ADMIN_SESSION_DAYS", "7"))
