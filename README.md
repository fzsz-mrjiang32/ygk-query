# YGK OUT 查询服务

把 `ygk-out-prod.mrjiang32.xyz` 的静态页面重做成一个简单的前后端应用：前端保留设备标识查询能力，后端负责 RSA 加密、请求上游接口，并把每一次查询写入 SQLite；另带一个后台管理页，用于查看前端请求与查询记录。

## 相对原页面的改动

| 项目 | 说明 |
| --- | --- |
| 登录（设备登录） | **已删除**。只保留「查询绑定用户」一步，不再调用 `user/userLoginByDeviceKey` |
| 绑定中间人服务器 | **已删除**。二维码、mainAddr/subAddr/fileAddr 配置及 QR 编码器全部移除 |
| Console 日志面板 | **已删除**。前端不再有滚动日志框 |
| RSA 加密 | 从前端 JS 迁到后端 Python（算法、公钥、分块格式与原实现完全一致） |
| 查询记录 | **新增**。每次查询（含失败、超时）写入 SQLite，可在后台查看 |
| 后台入口 | **新增**。路径与访问口令都在 `.env` 里配置 |

## 目录结构

```
ygk-out/
├── app/
│   ├── main.py          # FastAPI 路由：查询接口 + 后台接口 + 口令校验
│   ├── crypto.py        # deviceId 生成、RSA PKCS#1 v1.5 分块加密
│   ├── upstream.py      # 上游接口客户端
│   ├── db.py            # SQLite 建表与查询
│   ├── config.py        # .env / 环境变量配置
│   └── views/
│       ├── index.html   # 查询页
│       └── admin.html   # 后台管理页（含口令登录）
├── data/                # SQLite 数据文件（自动创建）
├── .env.example         # 配置模板
├── requirements.txt
├── run.sh
└── README.md
```

## 快速开始

```bash
cd ygk-out
cp .env.example .env        # 然后修改 ADMIN_PASSWORD 与 ADMIN_PATH
pip install -r requirements.txt
./run.sh                    # 读取 .env，默认 0.0.0.0:8000
```

- 查询页：<http://localhost:8000/>
- 后台管理：`http://localhost:8000/{ADMIN_PATH}`，默认 `.env.example` 里是 <http://localhost:8000/manage>

首次启动会自动创建 `data/ygk.db` 及两张表。

## 配置（.env）

启动时先读 `.env`，同名环境变量优先（适合 Docker / systemd 注入）。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `ADMIN_PASSWORD` | 空 | 后台访问口令。**留空则不校验**，仅建议内网使用 |
| `ADMIN_PATH` | `admin` | 后台入口路径，不要以 `/` 开头，如 `manage`、`panel/entry` |
| `ADMIN_SESSION_DAYS` | `7` | 登录状态保留天数 |
| `PORT` / `HOST` | `8000` / `0.0.0.0` | 仅 `run.sh` 使用 |
| `YGK_DATA_DIR` | `./data` | SQLite 存放目录 |
| `YGK_UPSTREAM` | `https://s.boeyu.com/` | 上游接口根地址 |
| `YGK_TIMEOUT` | `15` | 上游请求超时（秒） |
| `YGK_TZ` | `Asia/Shanghai` | 记录时间所用时区 |

改 `ADMIN_PATH` 后原来的 `/admin` 直接 404，页面里也不再暴露后台链接，只能靠你自己记住路径。

## 后台口令

- 打开后台入口会先看到口令输入框，口令正确后写入 `HttpOnly` Cookie（有效期 `ADMIN_SESSION_DAYS` 天），后续接口自动带上。
- Cookie 的值是 `HMAC-SHA256(口令)`，不保存明文；改口令会让所有旧 Cookie 立即失效。
- 同一 IP 连续输错 8 次会锁定 5 分钟（内存计数，重启清零）。
- 脚本调用可直接带请求头：`curl -H "X-Admin-Key: 你的口令" http://localhost:8000/api/admin/stats`。

## NPM 联动（用户策略）

后台顶栏「NPM 联动」可配置 node-proxy-mitm 的 API 地址与密钥（地址需带 `/_console/api/v1`，密钥需 `policy:read` / `policy:write` 权限）。保存前会调用 NPM 的 `/me` 验证，配置存在 SQLite 的 `settings` 表，密钥只回掩码给前端。配置后可在查询详情里读写对应用户的策略 JSON。

完整部署步骤（systemd / 反向代理 / 备份）见 [DEPLOY.md](DEPLOY.md)。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/query` | 查询绑定用户，返回结果并入库 |
| `GET` | `/api/health` | 健康检查 |
| `POST` | `/api/admin/login` | 校验口令并下发 Cookie |
| `POST` | `/api/admin/logout` | 清除 Cookie |
| `GET` | `/api/admin/session` | 当前是否已登录、后台是否启用了口令 |
| `GET` | `/api/admin/stats?days=7` | 概览：总量、今日、成功率、耗时、趋势 |
| `GET` | `/api/admin/queries` | 查询记录分页（`q` / `success` / `branch` / `date_from` / `date_to`） |
| `GET` | `/api/admin/queries/{id}` | 单条详情（含原始响应） |
| `GET` | `/api/admin/requests` | 访问日志分页（`q`） |
| `GET` | `/api/admin/export.csv` | 按当前筛选条件导出 CSV |
| `GET` | `/api/admin/npm` | NPM 联动配置（密钥只回掩码） |
| `GET` | `/api/admin/npm/status` | 测试已保存的 NPM 配置 |
| `PUT` / `DELETE` | `/api/admin/npm` | 保存 / 清除 NPM 配置 |
| `GET` / `PUT` / `DELETE` | `/api/admin/npm/policy` | 读写 / 删除用户策略 |

除 `login` / `logout` / `session` 外，`/api/admin/*` 未登录一律返回 401。

`POST /api/query` 请求体：

```json
{
  "branch": "S",
  "value": "ACME9X6400G00000",
  "profile": {
    "manufacturer": "HONOR", "brand": "HONOR", "model": "NDL-W00",
    "version": "12", "system": "14", "screen": "2000x1200",
    "battery": "100", "deviceName": "荣耀平板Z5第二代",
    "totalSpace": "128000000000", "usableSpace": "10000000000"
  }
}
```

`branch` 取值：`S` 序列号、`M` MAC 地址（12 位十六进制，冒号可省略）、`A` AndroidID。

## 数据库

**queries**（每次查询一行）

`id`、`created_at`、`branch`、`hardware_id`、`device_id`、`model`、`brand`、`device_name`、`success`、`http_status`、`api_status`、`api_msg`、`latency_ms`、`user_id`、`user_name`、`real_name`、`organ_name`、`class_name`、`period_name`、`phone`、`ip`、`user_agent`、`raw_response`、`error`

**requests**（前端访问日志）

`id`、`created_at`、`ip`、`method`、`path`、`status`、`latency_ms`、`user_agent`、`referer`

**settings**（NPM 联动配置：`npm_api_base` / `npm_api_key`）

直接查库示例：

```bash
sqlite3 data/ygk.db "SELECT created_at, device_id, success, user_name FROM queries ORDER BY id DESC LIMIT 10;"
```

## 说明

- 查询接口按 `S_序列号` / `M_MAC` / `A_AndroidID` 计算 `deviceId = MD5(标识)[8:24]` 的大写形式，再组装设备档案并做 RSA PKCS#1 v1.5 分块加密，与原页面逻辑一致。
- `userToken` 属于登录凭证，登录功能已删除，因此不再返回给前端；入库的原始响应中该字段已做脱敏。
- `.env` 已在 `.gitignore` 中，不会被提交；仓库里只有 `.env.example`。
- 公网部署仍建议在前面加一层 Nginx + HTTPS，口令只防误入，不防大规模爆破。
- 上游接口存在偶发慢响应（数秒），后端默认 15 秒超时，超时同样会记一条失败记录。
