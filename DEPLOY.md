# ygk-query 部署指南

FastAPI + SQLite 单进程服务：前端查询页、查询接口、后台管理页、NPM（node-proxy-mitm）策略联动。

## 1. 环境

- Python **3.10+**（建议 3.11），`pip`
- 无需 Node、无需外部数据库；SQLite 文件自动建在 `data/`
- 默认端口 8000，后台入口默认 `/manage`

## 2. 源码部署

```bash
git clone https://github.com/fzsz-mrjiang32/ygk-query.git
cd ygk-query
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

编辑 `.env`：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `ADMIN_PASSWORD` | 空 | 后台口令。**留空则后台不校验**，生产必须设置；也用于 `x-admin-key` 请求头 |
| `ADMIN_PATH` | `manage` | 后台入口，不要以 `/` 开头，建议改成不易猜的名字 |
| `ADMIN_SESSION_DAYS` | 7 | 登录 Cookie 有效期 |
| `PORT` / `HOST` | 8000 / `0.0.0.0` | 监听地址与端口 |
| `YGK_DATA_DIR` | `./data` | SQLite 数据目录 |
| `YGK_UPSTREAM` | `https://s.boeyu.com/` | 真实上游，一般不用改 |
| `YGK_TIMEOUT` | 15 | 上游超时（秒） |
| `YGK_TZ` | `Asia/Shanghai` | 记录里的展示时区 |

启动：

```bash
bash run.sh                      # 前台
# 或
. .venv/bin/activate && uvicorn app.main:app --host 0.0.0.0 --port 8000
```

验证：

```bash
curl http://127.0.0.1:8000/api/health
```

- 查询页：`http://<host>:8000/`
- 后台页：`http://<host>:8000/<ADMIN_PATH>`
- 后台 API 需要 Cookie 或 `x-admin-key: <ADMIN_PASSWORD>`；连续 8 次口令失败会按 IP 限流 5 分钟。

## 3. systemd

```ini
[Unit]
Description=ygk-query
After=network.target

[Service]
Type=simple
User=www-data
WorkingDirectory=/opt/ygk-query
EnvironmentFile=/opt/ygk-query/.env
ExecStart=/opt/ygk-query/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

注意 `EnvironmentFile` 里的 `PORT` 不会自动改掉上面写死的 `--port`；要改端口就同步改 ExecStart。

反向代理（Nginx，把真实 IP 传进来）：

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

后台口令和入口路径是唯一鉴权层：生产环境务必改掉 `ADMIN_PATH`、设置强口令，并限制来源 IP 或放在内网/VPN 后。

## 4. NPM 联动（用户策略）

在 NPM 控制台「设置 → 安全 → API 密钥」创建一把带 `policy:read` 与 `policy:write` 的密钥（`npk_` 前缀，明文只显示一次）。然后在本服务后台顶栏点「NPM 联动」：

| 字段 | 值 |
| --- | --- |
| API 地址 | `http(s)://<NPM 主机>:<端口>/_console/api/v1` **（必须带 `/api/v1`）** |
| API 密钥 | 上面复制的 `npk_…` |

点「保存」时会先调 NPM 的 `/me` 验证，失败不落库。配置存在本服务 SQLite 的 `settings` 表里，密钥只回掩码给前端。之后在后台查询详情里可对已绑定用户加载/保存策略 JSON，走 NPM 的 `/users/:user/policy`。

命令行等价写法（`x-admin-key` 用 `ADMIN_PASSWORD`）：

```bash
K='你的后台口令'
curl -X PUT -H "x-admin-key: $K" -H 'Content-Type: application/json' \
  -d '{"api_base":"http://127.0.0.1:8080/_console/api/v1","api_key":"npk_…"}' \
  http://127.0.0.1:8000/api/admin/npm

curl -X PUT -H "x-admin-key: $K" -H 'Content-Type: application/json' \
  -d '{"user":"zhangsan","policy":{"switch_off":["wechat"]},"note":"from ygk"}' \
  http://127.0.0.1:8000/api/admin/npm/policy
```

详细权限与端点见 NPM 仓库的 [docs/api-keys.md](https://github.com/fzsz-mrjiang32/node-proxy-mitm/blob/main/docs/api-keys.md)。

## 5. 备份与恢复

需要备份 `.env` 和 `data/ygk.db`（含查询记录、请求日志、NPM 联动配置）：

```bash
cp .env backup/.env
cp data/ygk.db backup/ygk.db
```

恢复时停服务 → 覆盖文件 → 重启即可，表结构会自动补建。
