# 部署：本地 Compose 与生产反向代理

目标是用一条命令在本地干净环境启动应用与 MySQL，不依赖宿主机的 Python、
虚拟环境和便携 MySQL。W6-V1 又补了一套 Caddy 反向代理入口，用于把同一镜像
放到有域名和公网 IP 的云主机上。

## 架构

```text
浏览器
  │ http://127.0.0.1:8010
  ▼
app 容器（travel-agent-app）
  ├─ FastAPI + 前端静态资源
  ├─ /data 持久卷：Checkpoint、会话密钥、登录密码
  └─ 访问宿主机 Ollama：host.docker.internal:11434
  ▼
mysql 容器（mysql:8.4）
  └─ 仅容器内网 3306，不映射宿主端口
```

- 应用端口只绑定 `127.0.0.1:8010`，局域网无法直接访问。
- MySQL 不暴露宿主端口，只能被同一 Compose 网络内的应用访问。
- `mysql-data` 保存业务数据；`app-data` 保存 SQLite Checkpoint 与自动生成的凭据。
- 首次启动执行 `deploy/schema.sql`；已有数据卷不会重复初始化。

## 前置条件

- Docker Desktop 已安装并启动，使用 Linux 容器模式。
- 可选：宿主机运行 Ollama 且已拉取 `qwen3:8b`。
- 不需要本机 Python、`uv` 或便携 MySQL。

## 启动

在仓库根目录执行：

```powershell
docker compose -f deploy/docker-compose.yml up -d --build
```

首次构建需要下载基础镜像和 Python 依赖。等待两个服务都变为 `healthy`：

```powershell
docker compose -f deploy/docker-compose.yml ps
```

验证健康检查：

```powershell
Invoke-RestMethod http://127.0.0.1:8010/health
```

期望 `database`、`checkpoint`、`auth` 均为 `ok`；Ollama 可用时 `llm` 为 `ok`，
不可用时为 `degraded`，但应用仍应正常启动。

## 登录

首次启动会自动生成随机密码，写入 `app-data` 卷：

```powershell
docker compose -f deploy/docker-compose.yml exec app cat /data/docker-password.txt
```

默认用户名为 `traveler`，登录页为 <http://127.0.0.1:8010/login>。
重启容器不会更换密码；会话密钥同样持久化在 `/data/session-secret`。

也可以复制 `deploy/.env.docker.example` 为 `deploy/.env.docker`，显式设置
`MYSQL_PASSWORD`、`AUTH_PASSWORD_HASH`、`SESSION_SECRET`、云端模型 Key 等。
显式提供密码哈希时，容器不会再生成 `docker-password.txt`。

## 常用操作

```powershell
# 查看日志
docker compose -f deploy/docker-compose.yml logs -f app

# 重启应用（保留数据）
docker compose -f deploy/docker-compose.yml restart app

# 停止容器（保留数据卷）
docker compose -f deploy/docker-compose.yml down

# 停止并删除数据卷（会清空 MySQL、Checkpoint 与自动密码）
docker compose -f deploy/docker-compose.yml down -v
```

`down -v` 只用于确认可以彻底重建的本地演示环境；执行前确认不需要保留数据。

## 验收记录（2026-12-02）

```text
镜像构建：travel-agent-app:latest 成功
容器状态：app healthy，mysql healthy
健康检查：status=ok, database=ok, checkpoint=ok, auth=ok, llm=ok
模型标签：ollama:qwen3:8b
数据库表：messages / plans / runs / trips / users
登录：POST /auth/login 返回 200 与 {"ok":true,"next":"/"}
页面：GET / 返回 200（登录后），GET /login 返回 200
持久化：docker compose restart app 后密码不变，健康检查仍为 ok
```

## 排查：构建时继承了宿主机代理

如果宿主机设置了 `HTTP_PROXY=http://127.0.0.1:7897`，Docker 构建可能把该地址
带入构建容器。容器内的 `127.0.0.1` 指向容器自身，于是 `pip` 访问失败。

处理方式：

- `deploy/docker-compose.yml` 的 build args 默认传入空代理，并设置 `NO_PROXY=*`；
- `deploy/Dockerfile` 的健康检查只用 Python 标准库，不额外安装 `curl`；
- 如需在构建时使用代理，显式设置 `BUILD_HTTP_PROXY` / `BUILD_HTTPS_PROXY` 为容器可达地址，
  不要直接复用宿主机回环地址。

## 生产化入口：Caddy + HTTPS（W6-V1）

```text
浏览器
  │ https://你的域名
  ▼
caddy 容器（80/443，自动申请证书）
  │ 容器内网 http://app:8010
  ▼
app 容器（不映射宿主端口）
  ├─ FastAPI + 前端 + PWA
  └─ /data 持久卷
  ▼
mysql 容器（不暴露端口）
```

与本地 Compose 的差别：

- app 不再发布宿主端口，只允许 Caddy 访问；
- Caddy 终止 TLS，并给 SSE 路径 `/trips/*/events` 关闭响应缓冲；
- 应用通过 `SESSION_COOKIE_SECURE=true` 给会话 Cookie 加 `Secure`；
- Caddy 数据卷保存自动签发的证书与内部 CA；
- 生产栈使用独立的 Compose 项目名 `travel-agent-prod`，不会覆盖本地容器。

### 首次部署

1. 把域名 A 记录指向服务器，放行 TCP `80` 与 `443`。
2. 生成部署配置与随机凭据：

    ```powershell
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_prod_env.ps1 `
      -SiteAddress travel.example.com
    ```

脚本会写入两个文件：

- `deploy/.env.prod`：compose 插值变量（域名、端口、MySQL 密码）；
- `deploy/.env.app`：应用密钥（密码哈希、会话密钥、模型配置）。

密码只在生成时输出一次；文件已被 gitignore。生产环境建议再手工修改
`deploy/.env.app` 中的 `LLM_PROVIDER` / `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY`。

3. 启动：

    ```powershell
    docker compose --env-file deploy/.env.prod `
      -f deploy/docker-compose.prod.yml up -d --build
    ```

4. 验证：

    ```powershell
    Invoke-RestMethod https://travel.example.com/health
    ```

期望 `database/checkpoint/auth/llm` 均为 `ok`；首次签发证书可能需要几十秒，
失败时查看 `docker compose ... logs caddy`。

### 本机验收（不占用 80/443）

用内部 CA 和备用端口验证完整链路：

```powershell
$env:CADDYFILE = "./Caddyfile.local"
$env:HTTP_PORT = "18080"
$env:HTTPS_PORT = "18443"
docker compose --env-file deploy/.env.prod `
  -f deploy/docker-compose.prod.yml up -d --build
curl.exe -k https://localhost:18443/health
```

2026-12-02 实测结果：

```text
/health：status=ok, database=ok, checkpoint=ok, auth=ok, llm=ok
HSTS：max-age=31536000; includeSubDomains
/manifest.webmanifest：200，application/manifest+json
/sw.js：200，Service-Worker-Allowed: /
登录：200，Set-Cookie 含 secure / httponly / samesite=lax
登录后首页：200；离线页：200；HTTP 入口：308 跳转 HTTPS

浏览器实测（Headless Chrome + CDP）：
Service Worker：scope=/，state=activated，controller=/sw.js
断网后：静态资源仍返回 200；未缓存的 /health 失败；
顶层导航回退到“暂时离线”页
```

### 为什么拆成两个 env 文件

Compose 会对 `.env` 与 `env_file` 中的 `$` 做变量插值。scrypt 哈希形如
`scrypt$16384$...`，直接写入会被截断。`setup_prod_env.ps1` 自动把哈希中的
`$` 写成 `$$`，并把不参与插值的应用密钥放到 `.env.app`，避免“本机登录正常、
容器里永远 401”这类隐蔽错误。

## PWA 安装与离线壳（W6-V1）

- `/manifest.webmanifest` 与 `/sw.js` 由 FastAPI 在根路径公开提供，
  Service Worker 作用域为 `/`；
- 图标由 `web/assets/lake.jpg` 生成，包含 192、512、maskable 与 Apple Touch；
- 静态资源采用 cache-first，导航请求 network-first，断网时回退到
  `/static/offline.html`；
- `/trips`、`/auth`、`/health` 不进入缓存，避免把登录态或行程数据写进
  Service Worker 缓存；
- 只有在 HTTPS 或 localhost 下浏览器才会注册 Service Worker，本地 HTTP
  访问 `127.0.0.1` 仍符合安全上下文要求。

## 已知边界

- 本地 Compose 仍只绑定 `127.0.0.1:8010`；公网入口请使用生产 Compose。
- 生产 Compose 已在本机用 Caddy 内部 CA 验收，但尚未在真实云主机和域名上跑过；
  首次上线仍需配置 DNS、放行 80/443，并观察证书签发日志。
- 仍是单用户登录，不做注册、找回密码与多租户隔离。
- 默认连接宿主机 Ollama；没有 Ollama 时健康检查会显示 `llm=degraded`。
- 高德 Key 可选；不配置时使用内置景点快照并标注来源。
- 该方案用于本地可复现演示，不等于生产级高可用、备份与监控方案。
