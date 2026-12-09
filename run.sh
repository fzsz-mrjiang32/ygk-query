#!/usr/bin/env bash
# 启动服务：./run.sh（配置见 .env）
set -e
cd "$(dirname "$0")"

# 读取 .env 里的 PORT / HOST 等配置（不会覆盖已存在的环境变量）
if [ -f .env ]; then
  while IFS='=' read -r key value; do
    case "$key" in
      ''|\#*) continue ;;
    esac
    key="$(echo "$key" | tr -d '[:space:]')"
    [ -z "$key" ] && continue
    if [ -z "${!key+x}" ]; then
      export "$key=$value"
    fi
  done < .env
fi

exec uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}"
